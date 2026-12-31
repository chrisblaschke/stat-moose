"""Routed end-to-end checks against individual game logs, not parser output.
uv run python ask_sports_clauses.py /tmp/unique-run.jsonl
"""

import concurrent.futures as cf
import itertools
import json
from collections import Counter
import operator
import sys

import ask
import ask_route
import sports

# Main measurement and two predicates for each sport. Vary both the verb and
# whether its object supplies the unit. Game-log field names are independent
# of the natural-language parser's alias table.
PASS = [
    ('passingTouchdowns', 'threw', 'throw', 'a passing touchdown', 'passing touchdowns'),
    ('rushingYards', 'ran for', 'run for', 'a rushing yard', 'rushing yards'),
]
BALL = [('points', 'scored', 'score', '', 'points'), ('assists', 'recorded', 'record', 'an assist', 'assists')]
ICE = [('goals', 'scored', 'score', '', 'goals'), ('assists', 'assisted', 'assist', '', 'assists')]
BAT = [('homeRuns', 'homered', 'homer', '', 'home runs'), ('rbi', 'drove in', 'drive in', 'a run', 'runs')]
FIXTURES = [
    ('nfl', 'NFL', 'Josh Allen', '3918298', 2024, 2, 'passingYards', 'passing yards', PASS),
    ('cfb', 'CFB', 'Will Howard', '4429955', 2024, 0, 'passingYards', 'passing yards', PASS),
    ('mlb', 'MLB', 'Aaron Judge', '592450', 2024, 2, 'hits', 'hits', BAT),
    ('nhl', 'NHL', 'Alex Ovechkin', '8471214', 2024, 2, 'shots', 'shots', ICE),
    ('wnba', 'WNBA', 'Caitlin Clark', '4433403', 2024, 2, 'rebounds', 'rebounds', BALL),
    ('ncaam', 'NCAAM', 'Cooper Flagg', '5041939', 2025, 0, 'rebounds', 'rebounds', BALL),
    ('ncaaw', 'NCAAW', 'Paige Bueckers', '4433730', 2025, 0, 'rebounds', 'rebounds', BALL),
    (
        'soccer',
        'Premier League',
        'Mohamed Salah',
        '173896',
        2024,
        2,
        'totalShots',
        'shots',
        [('totalGoals', 'scored', 'score', '', 'goals'), ('goalAssists', 'assisted', 'assist', '', 'assists')],
    ),
]
AMOUNTS = [('', '>=', 1), ('no', '=', 0), ('fewer than 2', '<', 2), ('exactly 1', '=', 1), ('2+', '>=', 2)]
COMPARE = {'>=': operator.ge, '<': operator.lt, '=': operator.eq}


def grid():
    for s, league, player, pid, y, ty, output, metric, verbs in FIXTURES:
        data = sports.player(s, pid, 'season', season=y, ty=ty, box=True, league='eng.1' if s == 'soccer' else '')
        rows = [g for g in data['games'] if g.get('role', 'hitting') == 'hitting']
        assert rows and all(g['s'] == y for g in rows)
        who = f'{player} {league}'
        for (key, past, verb, implicit, plural), (amount, op, n) in itertools.product(verbs, AMOUNTS):
            singular = {'goals': 'a goal', 'home runs': 'a home run', 'points': 'a point', 'assists': 'an assist'}.get(
                plural, implicit
            )
            unit = singular.split(' ', 1)[1] if amount == 'exactly 1' else plural
            obj = f'{amount} {unit}' if amount else implicit
            if amount and key in ('homeRuns', 'goalAssists', 'assists'):
                past, verb = ('hit', 'hit') if key == 'homeRuns' else ('recorded', 'record')
            played = [COMPARE[op](g['v'][key], n) for g in rows]
            matching = [g for g, ok in zip(rows, played) if ok]
            longest = max((len(list(group)) for value, group in itertools.groupby(played) if value), default=0)
            total = sum(g['v'][output] for g in matching)

            def case(kind, wording, form):
                return dict(
                    sport=s,
                    pid=pid,
                    year=y,
                    stat=output,
                    kind=kind,
                    text=' '.join((wording + f' in {y}').split()),
                    form=form,
                    test=[key, op, n],
                    n=len(matching),
                    dates=[g['d'] for g in matching],
                    longest=longest,
                    total=total,
                )

            pronoun = 'she' if s in ('wnba', 'ncaaw') else 'he'
            nominal = f'{amount} {unit}' if amount else singular
            if key == 'rbi':
                nominal = f'{amount} RBI' if amount else 'an RBI'
            for connector in ('where', 'in which', 'when', 'with'):
                clause = f'games with {nominal}' if connector == 'with' else f'games {connector} {pronoun} {past} {obj}'
                yield case('count', f'{who} {clause}', connector)
                yield case('stat', f'How many {metric} did {who} have in {clause}', connector)
                yield case('stat', f'{who} total {metric} in {clause}', connector)
            yield case('count', f'How many games did {who} {verb} {obj}', 'did')
            yield case('streak', f'How many consecutive games did {who} {verb} {obj}', 'consecutive')


def run(x):
    try:
        r = ask.answer(x['text'])
        q = r.get('query', {})
        kind = x['kind']
        ok = (
            q.get('sport') == x['sport']
            and q.get('players') == [x['pid']]
            and q.get('year') == x['year']
            and q.get('kind') == kind
            and q.get('c') == [x['test']]
        )
        if not r['ok']:
            ok = kind == 'stat' and x['n'] == 0 and 'No games matched' in r['sentence']
        elif ok:
            table = r['tables'][0]['rows'] if r['tables'] else []
            if kind == 'stat':
                ok = q['m'] == [x['stat']] and table[0][1] == x['n'] and float(table[0][3].replace(',', '')) == x['total']
            elif kind == 'streak':
                ok = len(table) == x['longest']
            else:
                ok = [row[0] for row in table] == x['dates']
        return dict(x, ok=ok, got=q, sentence=r['sentence'])
    except Exception as e:
        return dict(x, ok=False, sentence=repr(e))


if __name__ == '__main__':
    assert ask_route.nba_ready()
    cases = list(grid())
    print(len(cases), 'cases', flush=True)
    misses = Counter()
    with open(sys.argv[1], 'x') as file, cf.ThreadPoolExecutor(6) as pool:
        for row in pool.map(run, cases):
            print(json.dumps(row, ensure_ascii=False), file=file, flush=True)
            if not row['ok']:
                misses[row['sport'], row['form']] += 1
    print('Matched', len(cases) - sum(misses.values()), '/', len(cases), dict(misses))
    sys.exit(bool(misses))
