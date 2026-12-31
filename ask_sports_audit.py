"""Audit the final-query guard, scope wording and comparison symmetry.
Run after the frozen checks. Does not rewrite fixtures or expected answers.
"""

import calendar
import collections
import concurrent.futures as cf
import json
import re
import sys
from pathlib import Path
from unittest.mock import patch

import ask
import ask_route
import ask_sports as a
import ask_sports_grid as g
import ask_sports_clauses as clauses
import ask_sports_review as review
import check_ask_sports as frozen
from ask_sports_words import day, season, ordinal

PAIRS = [
    ('Mahomes', 'Josh Allen', 'passer rating 2024'),
    ('Judge', 'Ohtani', '2024 hits'),
    ('Caitlin Clark', 'Aja Wilson', 'assists in the 2024 WNBA season'),
    ('Messi', 'Suarez', '2024 MLS goals'),
    ('josh allen', 'lamar jackson', 'this season'),
    ('myles garrett', 'micah parsons', ''),
    ('judge', 'ohtani', '2024'),
    ('crosby', 'ovechkin', 'career points'),
    ('caitlin clark', 'angel reese', 'rookie season'),
    ('haaland', 'mbappe', ''),
    ('mahomes', 'judge', ''),
    ('Caitlin Clark', 'Angel Reese', 'first 5 games of rookie season'),
    ('Shohei Ohtani', 'Aaron Judge', 'strikeouts in 2024'),
]


def prompts():
    for job in frozen.cases():
        yield job[0], job[2], None
    for row in Path('ask_sports_abilities.txt').read_text().splitlines():
        if row and row[0] != '#':
            yield 'abilities', row.split('|')[2], None
    for t, expected, *context in review.cases():
        if expected in (review.keeper, review.retry, review.nba_switch):
            continue
        yield 'review', t, ask.answer(context[0]).get('query') if context and context[0] else None
    for group, t, _, prev in g.grid():
        yield 'grid', t, prev
    for x in clauses.grid():
        yield 'clauses', x['text'], None
    for left, right, tail in PAIRS:
        yield 'swap', f'{right} vs {left} {tail}'.strip(), None
    for t in (
        'Caitlin Clark points excluding garbage time in 2024',
        'Caitlin Clark points per 100 possessions 2024',
        'Judge home runs in wins in 2024',
        'Judge home runs in losses in 2024',
        'McDavid points in the 2024 playoffs',
        'Caitlin Clark points from June 1 2024 to July 1 2024',
        'Ovi goals from 2022 to 2024',
        'Aaron Judge first 3 games in 2024 home runs',
    ):
        yield 'filters', t, None


def check_words(q, line):
    missing = []

    def require(*xs):
        if not any(str(x).lower() in line.lower() for x in xs):
            missing.append(xs)

    if re.search(r'·|[<>]=?|in this window', line) or not line.endswith('.'):
        missing.append('punctuation')
    k = q['kind']
    if q.get('league'):
        require(a.league_name(q))
    if q.get('career'):
        require('career', 'all-time')
    if q.get('per') == 'season':
        require('single-season')
    if k in ('next', 'last_game', 'scores', 'game', 'awards'):
        if not re.search(r'\b(?:18|19|20)\d{2}\b', line):
            missing.append('date')
    if k not in ('next', 'last_game', 'scores', 'game') and not q.keys() & {'per', 'career', 'date'} and q.get('year'):
        if not (k == 'record' and q.get('last') and not q.get('explicit') and ' through ' in line):
            require(season(q, q['year']))
    for field in ('from_year', 'to_year'):
        if field in q:
            require(season(q, q[field]))
    for field in ('date', 'since', 'until'):
        if field in q:
            require(day(q[field]))
    if q.get('month'):
        require(calendar.month_name[q['month']])
    if q.get('calendar_year'):
        require(q['calendar_year'])
    for field in ('oppname', 'club', 'group', 'team'):
        if field in q:
            require(q[field])
    if 'home' in q:
        require('at home' if q['home'] else 'on the road')
    if 'win' in q:
        require('in wins' if q['win'] else 'in losses')
    if 'cut' in q:
        require('garbage time')
    for f in ('first', 'last'):
        if f in q:
            if k == 'meetings' and q[f] == 1:
                require('last meeting')
            else:
                require(f + ' ' + str(q[f]) + ' game')
    if 'rookie' in q:
        require('rookie')
    if 'nth' in q:
        require(ordinal(q['nth']) + ' season')
    if 'stage' in q:
        require(q['stage'].replace('-', ' '))
    if 'phase' in q:
        require('bowl' if q['phase'] == 'bowl' else 'playoff')
    elif q.get('ty') in (0, 3) and k != 'awards':
        require('playoff', 'postseason')
    if q.get('rank'):
        require(ordinal(q['rank']))
    if q.get('limit'):
        require(str(q['limit']))
    if q.get('basis') == 'poss':
        require('per 100 possessions')
    if q.get('basis') == 'rate':
        require(q['unit'].split()[1])
    if q.get('role'):
        require('pitcher' if q['role'] == 'pitching' else 'hitter')
    if q.get('position') == 'goalie':
        require('goalie')
    if k in ('stat', 'count', 'best', 'streak', 'find', 'compare'):
        if not q.keys() & {
            'date',
            'year',
            'first',
            'last',
            'from_year',
            'to_year',
            'since',
            'until',
            'calendar_year',
            'nth',
            'rookie',
        }:
            require('career')
        for key, op, n in q['c']:
            if key == 'dbl':
                require('double-double', 'triple-double')
                continue
            require({'>=': 'at least', '<=': 'at most', '>': 'more than', '<': 'fewer than', '=': 'exactly'}[op])
            require(f'{n:g}')
            require(a.label(key).split()[0].rstrip('s'))
    return missing


def swapped(pair):
    left, right, tail = pair
    ab, ba = [ask.answer(f'{l} vs {r} {tail}'.strip()) for l, r in ((left, right), (right, left))]
    if not ab['ok'] or not ba['ok']:
        return ab['ok'] == ba['ok'] and left == 'mahomes'
    q = ba['query']
    return ab['query'] == dict(q, players=q['players'][::-1]) and sorted(ab['tables'][0]['rows']) == sorted(
        ba['tables'][0]['rows']
    )


def run(path):
    assert ask_route.nba_ready()
    entries = list(prompts())
    blocked = []
    guard = a.check_intent

    def inspect(t, q, evidence):
        try:
            guard(t, q, evidence)
        except a.Cannot as error:
            # Only count otherwise-valid answers. Do not evaluate the
            # blocked query as if it were an accepted sentence.
            a.check(q)
            blocked.append((source, t, q['kind'], str(error)))
            raise

    queries = {}
    with patch.object(a, 'check_intent', inspect):
        for source, text, prev in entries:
            if not ask_route.wants(text, None, prev):
                continue
            try:
                q = a.check(a.parse(text, prev)[0])
            except a.Cannot:
                continue
            queries[json.dumps(q, sort_keys=True)] = (source, text, q)
    print('Coverage', collections.Counter(x[0] for x in entries), 'guard refusals', blocked, flush=True)
    errors = []

    def test(item):
        source, text, q = item
        result = ask.answer(query=q)
        if result['ok']:
            missing = check_words(result['query'], result['sentence'])
            if missing:
                errors.append((text, missing, result['sentence']))
        return dict(source=source, text=text, query=q, ok=result['ok'], sentence=result['sentence'])

    with open(path, 'x') as file, cf.ThreadPoolExecutor(5) as pool:
        seen = collections.Counter()
        for r in pool.map(test, queries.values()):
            print(json.dumps(r, ensure_ascii=False), file=file, flush=True)
            if r['ok']:
                seen[r['query']['kind']] += 1
        failed = [pair for pair, ok in zip(PAIRS, pool.map(swapped, PAIRS)) if not ok]
    print(
        'Kinds',
        seen,
        'total',
        sum(seen.values()),
        '/',
        len(queries),
        'errors',
        len(errors),
        'swapped',
        len(PAIRS),
        'misses',
        failed,
    )
    for row in errors[:22]:
        print(row)
    expected = collections.Counter({('review', 'stat'): 1, ('review', 'best'): 1})
    return bool(errors or failed or collections.Counter((source, k) for source, _, k, _ in blocked) != expected)


if __name__ == '__main__':
    sys.exit(run(sys.argv[1]))
