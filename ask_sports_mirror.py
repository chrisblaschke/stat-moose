"""Complete requests must give the same sentence and rows regardless of prior sport.

ASK_SPORTS=1 uv run python ask_sports_mirror.py results.jsonl
Keep repeats across frozen files. Explicit follow-ups and refused requests are
not standalone answers. Reuse evaluated answers only for identical inputs:
ask.answer discards non-NBA prev on NBA dispatch, and the sports evaluator
receives only the checked query (not the conversational context).
"""

import collections
import concurrent.futures as cf
import json
from pathlib import Path
import sys

import ask
import ask_route as route
import ask_sports as a


CONTEXTS = [
    'LeBron James assists 2024',
    'Patrick Mahomes passing yards 2024',
    'Patrick Mahomes CFB passing yards 2016',
    'Reggie Jackson MLB hits 1977',
    'Connor McDavid NHL goals 2024',
    'Zach Edey ppg 2023-24',
    'Caitlin Clark WNBA points 2024',
    'Caitlin Clark NCAAW points 2024',
    'Saka Premier League goals 2024',
]


def frozen():
    for path in sorted([*Path('.').glob('ask_questions*.txt'), Path('ask_reviewed.txt'), Path('ask_abilities.txt')]):
        for line in path.read_text().splitlines():
            if ' => ' in line and not line.startswith(('#', '>')):
                yield path.name, line.split(' => ', 1)[0]
    for text in Path('ask_everyday.txt').read_text().splitlines():
        if text.strip() and not text.startswith('#'):
            yield 'ask_everyday.txt', text
    for source, column in [('ask_sports_cases.txt', 1), ('ask_sports_abilities.txt', 2)]:
        for line in Path(source).read_text().splitlines():
            if not line.strip() or line.startswith('#'):
                continue
            text = line.split('|')[column].strip()
            if not text.startswith('>'):
                yield source, text
    for t in [
        'Aja Wilson points against Dallas 2024',
        'Connor McDavid points against Dallas 2024',
        'Caitlin Clark WNBA points 2024',
        'San Antonio Spurs record 2024',
        'Tottenham Hotspur record 2024',
        'Leafs record',
        'Habs record',
        'Pats record',
        'Niners record',
        'Bucs record',
        'Yanks record',
        'Zach Edey ppg 2025-26',
        'Stephen Curry career points',
        'Patrick Mahomes passing yards in 2024',
        'Reggie Jackson points 2024',
        'Where does Jokic rank in assists?',
        'Most points against OKC',
    ]:
        yield 'review', t


# A surname with a compatible stat is deliberately context-dependent. Test
# these against an independently named full question instead of treating a
# correct switch as a leaked NBA result. All other frozen pairs stay literal.
AMBIGUOUS = {
    ('snow assists', 'nhl'): 'Sandy Snow NHL assists',
    ('snow assists', 'ncaam'): 'John Snow NCAAM assists',
    ('snow assists', 'ncaaw'): 'Jada Snow NCAAW assists',
}


def run(path):
    assert route.OPEN and route.nba_ready()
    prevs = [ask.answer(t)['query'] for t in CONTEXTS]
    assert len({p.get('sport', 'nba') for p in prevs}) == 9
    counts = collections.Counter()

    def standalone(item):
        src, t = item
        first = ask.answer(t)
        if first.get('ok'):
            sport = first['query'].get('sport', 'nba')
            routes = [(p, route.wants(t, None, p)) for p in prevs if p.get('sport', 'nba') != sport]
        else:
            routes = []
        return src, t, first, routes

    with open(path, 'x') as out, cf.ThreadPoolExecutor(6) as pool:
        for src, t, first, routes in pool.map(standalone, frozen()):
            if not first.get('ok'):
                counts['refused'] += 1
                continue
            q = first['query']
            sport = q.get('sport', 'nba')
            counts['answered'] += 1
            bad = []
            for prev, other in routes:
                prior = prev.get('sport', 'nba')
                counts['pairs'] += 1
                reference = first
                if full := AMBIGUOUS.get((t.lower(), prior)):
                    reference = ask.answer(full)
                    assert reference['ok'] and reference['query']['sport'] == prior
                    counts['surname pairs'] += 1
                elif not other and sport == 'nba':
                    continue
                if other and sport != 'nba':
                    try:
                        if a.check(a.parse(t, prev)[0]) == q:
                            continue
                    except a.Cannot:
                        pass
                actual = ask.answer(t, prev=prev)
                if any(reference.get(k) != actual.get(k) for k in ('sentence', 'tables', 'ok')):
                    bad.append((prior, actual['sentence'][:120]))
                    counts['different'] += 1
            print(json.dumps(dict(source=src, text=t, sport=sport, answer=first['sentence'], bad=bad)), file=out, flush=True)
            if bad:
                print(src, t, first['sentence'][:70], len(bad), bad[0], flush=True)
    print(counts)
    return bool(counts['different'])


if __name__ == '__main__':
    sys.exit(run(sys.argv[1]))
