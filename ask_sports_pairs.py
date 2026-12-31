"""Two-turn cross-reader tests. ASK_SPORTS=1 uv run python ask_sports_pairs.py.

Compare identities, then sentences and tables for real follow-ups versus
written-out requests. Pass --routing-only to skip the answer checks.
"""

import collections
import functools
import sys

import ask
import ask_route as route
import ask_sports as a
from ask_sports_grid import LEAGUES


# Surnames also in the NBA index. An ID always belongs to its league.
SHARED = {
    'nfl': ('Tom Brady', '2330'),
    'cfb': ('Patrick Mahomes', '3139477'),
    'mlb': ('Reggie Jackson', '116439'),
    'nhl': ('Jack Hughes', '8481559'),
    'wnba': ('Caitlin Clark', '4433403'),
    'ncaam': ('Cooper Flagg', '5041939'),
    'ncaaw': ('Caitlin Clark', '4433403'),
    'soccer': ('Cole Palmer', '296395'),
}
UNIQUE = {
    'wnba': ('Sabrina Ionescu', '4066533'),
    'ncaam': ('Braden Smith', '5105854'),
}
NBA = 'nba'
SWITCH = [
    ('What about Jokic playoff assists?', '3112335'),
    ('GSW record without Stephen Curry', '3975'),
    ('What about Victor Wembanyama?', '5104157'),
    ('LeBron James career points', '1966'),
    ('What about the Celtics?', None),
]


TEAMS = {
    'nfl': ('Kansas City Chiefs', 'Buffalo Bills'),
    'cfb': ('Oregon Ducks', 'Georgia Bulldogs'),
    'wnba': ('Indiana Fever', 'Chicago Sky'),
    'ncaam': ('Duke Blue Devils', 'Kentucky Wildcats'),
    'ncaaw': ('Iowa Hawkeyes', 'UConn Huskies'),
    'mlb': ('New York Yankees', 'Los Angeles Dodgers'),
    'nhl': ('New York Rangers', 'Colorado Avalanche'),
    'soccer': ('Everton', 'Arsenal'),
}


def initial(s, pid, year, ty, m):
    stat = dict(sport=s, kind='stat', players=[pid], year=year, ty=ty, m=[m], c=[])
    yield stat
    yield dict(stat, kind='best')
    yield dict(stat, split='season')
    for kind in ['count', 'streak', 'find']:
        yield dict(stat, kind=kind, m=[], c=[[m, '>=', 1]], **({'order': 'last'} if kind != 'count' else {}))
    yield dict(sport=s, kind='leaders', year=year, ty=ty, m=[m], c=[], basis='total')
    if s == 'nfl':
        yield dict(stat, kind='qb_record', m=[])
    team, rival = TEAMS[s]
    base = dict(sport=s, year=year)
    if s == 'soccer':
        base['league'] = 'eng.1'
    for kind in ['record', 'standings', 'schedule', 'last_game', 'scores', 'next', 'game', 'meetings', 'team_streak']:
        q = dict(base, kind=kind)
        if kind not in ('standings', 'scores'):
            q['team'] = team
        if kind in ('scores', 'game'):
            q['date'] = f'{year}-02-01'
        if kind == 'meetings':
            q.update(rival=rival, last=1)
        if kind == 'team_streak':
            q.update(order='longest', win=1)
        yield q
    if s != 'soccer':
        yield dict(stat, kind='awards', players=[], m=[], award='title')
    if s in a.COLLEGE:
        yield dict(sport=s, kind='poll', year=a.current(s))


@functools.lru_cache(maxsize=2048)
def nba_result(text):
    q = ask.check(ask.Parser(ask.S.names).parse(text, None))
    return str(q['players'][0]) if q.get('players') else str(q['wo']) if q.get('wo') else None


def reading(t, prev, route_only=False):
    try:
        if not route.wants(t, None, prev):
            return NBA, None if route_only else nba_result(t)
        if route_only:
            return 'other', None  # only reader choice; unknown stats must refuse there
        q = a.check(a.parse(t, prev)[0])
        return q['sport'], next(iter(q.get('players', [])), None)
    except Exception as e:
        return 'error', str(e)[:90]


def grid():
    nba_first = [
        ask.check(ask.Parser(ask.S.names).parse(t, None))
        for t in (
            'LeBron James assists 2024',
            'Luka vs LeBron points 2024',
            'most assists in 2024',
            'LeBron games with 30+ points',
            'LeBron most points in a game',
            'Who won the title in 2024?',
            'Lakers next game',
            'NBA standings',
            'Who won MVP 2024?',
            'Golden State record without Stephen Curry',
            'LeBron assists by season',
            'LeBron 20 point game streak',
            'Lakers schedule',
            'Lakers last game',
            'NBA scores yesterday',
            'Celtics vs Lakers last meeting',
            'Reggie Jackson points',
        )
    ]
    for prev in nba_first:
        for wording in ('blocks?', 'assists', 'what about at home?', 'and 2022', 'in the playoffs'):
            yield 'stay-nba', prev, wording, (NBA, None), True
    for s, lg, y, ty, p, pid, other, other_id, *_, stats in LEAGUES:
        key, metric, _ = stats[0]
        for group, (person, ident) in [('common', SHARED[s]), ('regular', UNIQUE.get(s, (p, pid)))]:
            surname = person.split()[-1]
            # The opposite direction always names the target sport when the
            # name belongs to players in both leagues.
            for phrasing in [f'{person} {lg} {metric} in {y}', f'What about {person} {lg} {metric}?']:
                for prev in nba_first:
                    yield 'from-nba', prev, phrasing, (s, ident), False
            starts = list(initial(s, ident, y, ty, key))
            starts.append(dict(starts[0], kind='compare', players=[ident, other_id if ident != other_id else pid]))
            for prev in starts:
                prev = a.check(prev)
                for text, target in SWITCH:
                    yield 'to-nba', prev, text, (NBA, target), False
                for t in (
                    'and 2022',
                    'last season',
                    'at home',
                    'assists',
                    'blocks?',
                    'in the playoffs',
                    'by year',
                    'what about per game?',
                    'unknown statistic',
                ):
                    yield 'no-subject', prev, t, ('other', None), True
                if prev['kind'] in (
                    'stat',
                    'count',
                    'best',
                    'find',
                    'streak',
                    'leaders',
                    'compare',
                    'standings',
                    'record',
                    'awards',
                ):
                    expected = next(iter(prev.get('players', [])), None)
                    yield 'season', prev, 'and 2022', (s, expected), False
                if prev.get('players'):
                    yield group, prev, f'{surname} {metric}', (s, ident), False
                    yield group, prev, f'What about {surname} {metric}?', (s, ident), False
                if prev['kind'] == 'stat':
                    for t in (stats[1][1], 'and 2022', 'What about at home?'):
                        yield 'continue', prev, t, (s, ident), False
    for first in ['Aja Wilson points 2024', 'Connor McDavid points 2024']:
        prior = a.check(a.parse(first)[0])
        yield 'other-opponent', prior, 'What about points against Dallas?', (prior['sport'], prior['players'][0]), False
        yield 'nba-opponent', prior, 'What about points against the Mavericks?', (NBA, None), True
    for text in ('Sox record', 'Cards record'):
        response = ask.answer(text)
        assert not response['ok'] and response['sentence'].startswith('Which '), response['sentence']
    for text, expected in [
        ('Zach Edey ppg 2023-24', ('ncaam', '4600663')),
        ('Zach Edey ppg 2025-26', (NBA, '4600663')),
        ('most saves in a season all time', ('mlb', None)),
        ('Al Horford average points per game in 2020', (NBA, '3213')),
        ('Clark points', (NBA, '1676154733')),
        ('Reggie Jackson points', (NBA, '6443')),
        ('Who won the Champions League 2025?', ('soccer', None)),
    ]:
        yield 'standalone', None, text, expected, False


if __name__ == '__main__':
    assert route.OPEN and route.nba_ready()
    misses = collections.Counter()
    counts = collections.Counter()
    for group, prev, t, want, route_only in grid():
        counts[group] += 1
        got = reading(t, prev, route_only)
        if got != want:
            misses[group, (prev or {}).get('sport'), t, want, got] += 1
    print(counts)
    print('pairs', sum(counts.values()), 'misses', sum(misses.values()))
    for key, n in misses.most_common(40):
        print(n, key)
    failed = bool(misses)
    if '--routing-only' not in sys.argv:
        import ask_sports_equivalence

        failed |= ask_sports_equivalence.run(None)
    sys.exit(failed)
