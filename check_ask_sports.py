"""Exercise the real cross-sport question hook against frozen cases. No model.

uv run python check_ask_sports.py /tmp/sports-attempt.jsonl
An attempt file is append-only within a run and must not already exist.
"""

import collections
import concurrent.futures as cf
import datetime as dt
import json
from pathlib import Path
import re
import sys
import threading

import ask
import ask_route
import sports


def cases():
    for file in ('ask_sports_cases.txt', 'ask_questions6.txt', 'ask_questions7.txt'):
        for num, line in enumerate(Path(__file__).with_name(file).read_text().splitlines(), 1):
            if line.startswith('#') or not line.strip():
                continue
            if '|' in line:
                sport, text, query, answer = line.split('|')
                kind, *filters = query.split()
                expected = {'sport': sport, 'kind': kind}
                for f in filters:
                    key, v = f.split('=', 1)
                    expected[key] = int(v) if v.isdigit() else v
                facts = answer.split(';') if answer != '-' else []
            else:
                text, query = line.split(' => ')
                expected = {'kind': '!'} if query == 'NO' else json.loads('{' + query + '}')
                if expected.get('sport') == 'nba':
                    continue
                facts = []
            yield (file, num, text, expected, facts)


def grade(expected, facts, r):
    if r.get('route_miss'):
        return ['route']
    if expected.get('kind') == '!':
        return [] if not r['ok'] else ['expected refusal']
    if not r['ok']:
        return [r['sentence']]
    q = dict(r['query'])
    q['what'] = {'last_game': 'last'}.get(q['kind'], q['kind'])
    if q.get('year'):
        q['seasons'] = [q['year']] * 2
    if q.get('rookie'):
        q['nth'] = [1, 1]
    q['agg'] = q.get('basis')
    q['metric'] = ','.join(q.get('m', []))
    q['cond'] = ','.join(c[0] for c in q.get('c', []))
    q['p'] = [sports.bio(q['sport'], pid)['name'] for pid in q.get('players', [])]
    misses = []
    for key, want in expected.items():
        got = q.get(key)
        if key == 'oppname' and got and got.endswith(want):
            continue
        if got != want:
            misses.append(f'{key}={got} vs {want}')
    words = ' '.join([r['sentence'], *r['notes'], *(str(x) for t in r['tables'] for row in t['rows'] for x in row)]).replace(
        ',', ''
    )
    for fact in facts:
        if fact == 'OPEN':
            if not r.get('open') or [r['open'][k] for k in 'ab'] != [q['sport'] + ':' + pid for pid in q['players']]:
                misses.append('open')
        elif not re.search(r'(?<![\d.])' + re.escape(fact) + r'(?!\d)', words, re.I):
            misses.append(fact)
    return misses


def run(job):
    file, num, text, expected, facts = job
    meta = dict(id=file + ':' + str(num), text=text, sport=expected.get('sport', 'unspecified'), file=file)
    log(meta, event='start')
    try:
        if not ask_route.wants(text):
            r = {'route_miss': True, 'ok': False, 'sentence': 'Not handled'}
        else:
            r = ask.answer(text=text)
        misses = grade(expected, facts, r)
    except Exception as e:
        r = {'sentence': repr(e)}
        misses = [repr(e)]
    log(
        meta,
        event='result',
        misses=misses,
        query=r.get('query'),
        sentence=r['sentence'],
        rows=[t['rows'][:3] for t in r.get('tables', [])],
    )
    if misses:
        print(meta['id'], text, misses, flush=True)
    return file, meta['sport'], not misses


if __name__ == '__main__':
    lock = threading.Lock()
    jobs = list(cases())
    with open(sys.argv[1], 'x') as output:

        def log(meta, **extra):
            with lock:
                print(
                    json.dumps({**meta, 'time': dt.datetime.now().isoformat(), **extra}, ensure_ascii=False),
                    file=output,
                    flush=True,
                )

        print('Planned', len(jobs), flush=True)
        with cf.ThreadPoolExecutor(4) as ex:
            result = list(ex.map(run, jobs))
        for file in dict.fromkeys(r[0] for r in result):
            totals = collections.Counter(s for f, s, _ in result if f == file)
            ok = collections.Counter(s for f, s, done in result if f == file and done)
            print(file, sum(ok.values()), '/', sum(totals.values()), {s: f'{ok[s]}/{n}' for s, n in totals.items()})
