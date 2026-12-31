"""Cross-league parser regression grid. No game downloads or model calls.

uv run python ask_sports_grid.py /tmp/before.jsonl
uv run python ask_sports_grid.py /tmp/after.jsonl /tmp/before.jsonl

Expected queries are constructed from independently specified league fixtures.
Each follow-up starts with a known query, not the parser's guess at its parent.
All fields are compared, including unexpected leftover conditions and filters.

83ab66b baseline: 449/740 matched. All 291 changes were corrections:
* 16 home/away counts were refused because the venue broke 'how many games'.
* 100 refusals (25 each: article, games-with, count-verb, venue-article)
  came from testing the stat's literal spelling rather than its countability.
* 105 answers (35 each: played-with, opponent-article, dated-article) lost
  the condition and returned ordinary statistics. The previous parser needed
  adjacent 'games with' even when an opponent, date or 'played' intervened.
* 35 player changes lost the metric and rate (30 default stat lines, five
  misrouted to the NBA). Named continuations now use the same merge table.
* 35 denominator changes returned a stat divided by itself: 23 minutes,
  eight passing attempts and four plate appearances. Clear the inherited rate.
"""

import collections
import json
import sys
from pathlib import Path

import ask_sports as a
import ask_route
import datetime as dt
from unittest.mock import patch
from contextlib import nullcontext


# Each metric is (key, plural, article + singular). Include aliases and
# compounds, not just the spelling implied by an internal name.
PASS = [
    ('passingTouchdowns', 'passing touchdowns', 'a passing touchdown'),
    ('passingYards', 'passing yards', 'a passing yard'),
    ('interceptions', 'interceptions', 'an interception'),
    ('completions', 'completions', 'a completion'),
]
BALL = [
    ('points', 'points', 'a point'),
    ('assists', 'assists', 'an assist'),
    ('steals', 'steals', 'a steal'),
    ('turnovers', 'turnovers', 'a turnover'),
    ('rebounds', 'rebounds', 'a rebound'),
]
BAT = [
    ('hits', 'hits', 'a hit'),
    ('homeRuns', 'homers', 'a homer'),
    ('stolenBases', 'stolen bases', 'a stolen base'),
    ('rbi', 'RBI', 'an RBI'),
]
ICE = [
    ('goals', 'goals', 'a goal'),
    ('powerPlayGoals', 'power play goals', 'a power play goal'),
    ('assists', 'assists', 'an assist'),
    ('shots', 'shots', 'a shot'),
]
PITCH = [
    ('totalGoals', 'goals', 'a goal'),
    ('goalAssists', 'assists', 'an assist'),
    ('totalShots', 'shots', 'a shot'),
    ('yellowCards', 'yellow cards', 'a yellow card'),
]
# sport, literal league, year, season type, primary and alternate player,
# supported rate, denominator phrase/key, countable metrics.
LEAGUES = [
    (
        'nfl',
        'NFL',
        2024,
        2,
        'Patrick Mahomes',
        '3139477',
        'Josh Allen',
        '3918298',
        'per 100 passes',
        'passing attempts',
        'passingAttempts',
        PASS,
    ),
    (
        'cfb',
        'CFB',
        2023,
        0,
        'Cam Ward',
        '4688380',
        'Bo Nix',
        '4426338',
        'per 100 passes',
        'passing attempts',
        'passingAttempts',
        PASS,
    ),
    (
        'mlb',
        'MLB',
        2024,
        2,
        'Aaron Judge',
        '592450',
        'Mookie Betts',
        '605141',
        'per 600 plate appearances',
        'plate appearances',
        'plateAppearances',
        BAT,
    ),
    (
        'nhl',
        'NHL',
        2024,
        2,
        'Connor McDavid',
        '8478402',
        'Sidney Crosby',
        '8471675',
        'per 60 minutes',
        'minutes',
        'minutes',
        ICE,
    ),
    (
        'wnba',
        'WNBA',
        2024,
        2,
        'Caitlin Clark',
        '4433403',
        'Angel Reese',
        '4433402',
        'per 36 minutes',
        'minutes',
        'minutes',
        BALL,
    ),
    (
        'ncaam',
        'NCAAM',
        2025,
        0,
        'Cooper Flagg',
        '5041939',
        'Braden Smith',
        '5105854',
        'per 36 minutes',
        'minutes',
        'minutes',
        BALL,
    ),
    (
        'ncaaw',
        'NCAAW',
        2025,
        0,
        'Paige Bueckers',
        '4433730',
        'JuJu Watkins',
        '5175946',
        'per 36 minutes',
        'minutes',
        'minutes',
        BALL,
    ),
    (
        'soccer',
        'Premier League',
        2024,
        2,
        'Mohamed Salah',
        '173896',
        'Erling Haaland',
        '253989',
        'per 90 minutes',
        'minutes',
        'minutes',
        PITCH,
    ),
]


OPPONENT = {
    'nfl': ('Bills', 'Buffalo Bills', 'BUF'),
    'cfb': ('Oregon', 'Oregon Ducks', 'ORE'),
    'mlb': ('Red Sox', 'Boston Red Sox', 'BOS'),
    'nhl': ('Canucks', 'Vancouver Canucks', 'VAN'),
    'wnba': ('Aces', 'Las Vegas Aces', 'LV'),
    'ncaam': ('Kentucky', 'Kentucky Wildcats', 'UK'),
    'ncaaw': ('Iowa', 'Iowa Hawkeyes', 'IOWA'),
    'soccer': ('Arsenal', 'Arsenal', 'ARS'),
}


def grid():
    # Exercise springtime relative seasons independent of the real run date.
    mls = dict(sport='soccer', kind='stat', league='usa.1', players=['45843'], year=2024, ty=2, m=['totalGoals'], c=[])
    yield 'spring-mls', 'Same this season', dict(mls, year=2026, followed=1), mls
    clark = dict(sport='wnba', kind='stat', players=['4433403'], year=2024, ty=2, m=['points'], c=[], basis='total')
    # Full subject + stat: this is a new question. It must not inherit
    # either the previous league or its basis, even with a lead-in.
    college = dict(sport='ncaaw', kind='stat', players=['4433403'], year=2024, ty=0, m=['points'], c=[])
    yield 'college-switch', 'What about Caitlin Clark college points in 2024?', college, clark
    for prev in (clark, mls, dict(clark, sport='nfl', players=['3139477'], m=['passingYards'])):
        for intro in ('', 'And ', 'What about '):
            yield (
                'standalone',
                intro + 'Josh Allen passing yards',
                dict(sport='nfl', kind='stat', players=['3918298'], ty=2, m=['passingYards'], c=[]),
                prev,
            )
        yield (
            'standalone',
            'How many TDs did Josh Allen throw?',
            dict(sport='nfl', kind='stat', players=['3918298'], ty=2, m=['passingTouchdowns'], c=[], basis='total'),
            prev,
        )
    smith = dict(sport='ncaam', kind='stat', players=['5105854'], year=2025, ty=0, m=['assists'], c=[])
    yield 'college-name', 'Same for Cooper Flagg', dict(smith, players=['5041939'], followed=1), smith
    yield (
        'name-ending-in',
        'Alex Ovechkin games played in 2024',
        dict(sport='nhl', kind='stat', players=['8471214'], m=['games'], c=[], year=2024, ty=2, basis='total'),
        None,
    )
    for sport, league, year, ty, name, pid, other, pid2, unit, denom, denom_key, metrics in LEAGUES:
        base = dict(kind='stat', sport=sport, players=[pid], year=year, ty=ty, c=[])
        if sport == 'soccer':
            base['league'] = 'eng.1'
        if sport == 'mlb':
            base['role'] = 'hitting'
        games = dict(base, m=['games'], basis='total')
        if sport in ('cfb', 'nfl'):
            verbs = 'threw for 300 and ran for 50'
            thresholds = [['passingYards', '>=', 300], ['rushingYards', '>=', 50]]
        elif sport == 'mlb':
            verbs = 'homered and drove in 2'
            thresholds = [['homeRuns', '>=', 1], ['rbi', '>=', 2]]
        else:
            verbs = 'scored and assisted'
            thresholds = [[metrics[0][0], '>=', 1], [('goalAssists' if sport == 'soccer' else 'assists'), '>=', 1]]
        yield (
            'coordinated-verbs',
            f'{name} {league} games where {verbs} in {year}',
            dict(base, m=[], kind='count', c=thresholds),
            None,
        )
        no_year = {k: v for k, v in base.items() if k != 'year'}
        yield (
            'league-ordinal',
            f'{name} {metrics[0][1]} in the second {league} season',
            dict(no_year, m=[metrics[0][0]], nth=2),
            None,
        )
        if sport == 'cfb':
            yield (
                'plus-bowls',
                f'{name} {league} regular season plus bowls passing yards {year}',
                dict(base, m=['passingYards'], phase='bowl'),
                None,
            )
            yield (
                'since-bowls',
                f'{name} bowl game passing touchdowns since {year}',
                dict(no_year, ty=3, phase='bowl', from_year=year, m=['passingTouchdowns']),
                None,
            )
        if sport == 'mlb':
            yield (
                'verb-home',
                f'How many runs did {name} drive in during home games in {year}?',
                dict(base, m=['rbi'], basis='total', home=1),
                None,
            )
        against, oppname, opp = OPPONENT[sport]
        yield (
            'opponent-count',
            f'How many games did {name} play vs {against} in {league} in {year}?',
            dict(games, oppname=oppname, opp=opp),
            None,
        )
        yield 'venue-count', f'How many home games did {name} play in {league} in {year}?', dict(games, home=1), None
        yield 'away-count', f'How many away {league} games did {name} play in {year}?', dict(games, home=0), None
        yield 'played-count', f'{name} {league} games played in {year}', games, None
        yield 'date-count', f'Number of games {name} played in {league} in {year}', games, None
        for i, (key, plural, singular) in enumerate(metrics):
            count = dict(base, kind='count', m=[], c=[[key, '>=', 1]])
            stat = dict(base, m=[key])
            rate = dict(stat, basis='rate', unit=unit)
            total = dict(stat, basis='total')
            nxt = metrics[(i + 1) % len(metrics)]
            who = f'{name} {league}'
            yield 'home-context', f'How many {plural} did {who} have during home games in {year}?', dict(total, home=1), None
            # Freeze December 2026 so split-season leagues use 2026, others 2025.
            previous = 2026 if sport in ('nhl', 'ncaam', 'ncaaw') else 2025
            yield (
                'relative-threshold',
                f'{who} last season 20+ {plural} games',
                dict(count, c=[[key, '>=', 20]], year=previous),
                None,
            )
            yield 'article', f'How many games with {singular} did {who} have in {year}?', count, None
            yield 'played-with', f'{who} games played with {singular} in {year}', count, None
            yield 'games-with', f'{who} games with {singular} in {year}', count, None
            yield 'count-verb', f'How many games did {who} play with {singular} in {year}?', count, None
            yield 'explicit', f'{who} games with 1+ {plural} in {year}', count, None
            yield (
                'opponent-article',
                f'{who} games played against {against} with {singular} in {year}',
                dict(count, oppname=oppname, opp=opp),
                None,
            )
            yield (
                'dated-article',
                f'{who} games in June {year} with {singular}',
                dict({k: v for k, v in count.items() if k != 'year'}, month=6, calendar_year=year),
                None,
            )
            yield 'venue-article', f'How many home games with {singular} for {who} in {year}?', dict(count, home=1), None
            yield 'total', f'{who} total {plural} in {year}', total, None
            yield (
                'context',
                f'How many {plural} did {who} have in games played at home in {year}?',
                dict(total, home=1),
                None,
            )
            yield 'per-game', f'{who} {plural} per game in {year}', dict(stat, basis='game'), None
            yield 'rate', f'{who} {plural} {unit} in {year}', rate, None
            yield 'same-player', f'Same for {other} in {year}', dict(rate, players=[pid2], followed=1), rate
            yield 'same-season', f'Same in {year + 1}', dict(rate, year=year + 1, followed=1), rate
            yield 'change-stat', f'{nxt[1]} instead', dict(rate, m=[nxt[0]], followed=1), rate
            yield 'change-rate', 'What about per game?', dict(stat, basis='game', followed=1), rate
            yield 'denominator', f'What about {denom}?', dict(base, m=[denom_key], followed=1), rate
            yield 'replace-both', f'{nxt[1]} per game instead', dict(stat, m=[nxt[0]], basis='game', followed=1), rate
            yield 'new-question', f'{who} total {plural} in {year}', total, dict(rate, home=1, year=year - 1)
            yield 'no-leak', f'Who had 1+ {plural} in {league} in {year}?', None, rate
            yield (
                'follow-games',
                f'What about games played in {year + 1}?',
                dict(games, year=year + 1, followed=1),
                dict(stat, basis='game'),
            )
            yield 'follow-home', 'What about at home?', dict(total, home=1, followed=1), total
            yield (
                'coordinated',
                f'{who} total {plural} in games with {nxt[2]} and {metrics[(i + 2) % len(metrics)][2]} in {year}',
                dict(total, c=[[nxt[0], '>=', 1], [metrics[(i + 2) % len(metrics)][0], '>=', 1]]),
                None,
            )
            yield 'ambiguous-filter', f'{who} total {plural} in games with {nxt[1]} in {year}', None, None
            yield 'number-of', f'Number of {plural} for {who} in {year}', total, None
            yield (
                'fronted-context',
                f'In games played at home in {year}, how many {plural} did {who} have?',
                dict(total, home=1),
                None,
            )
            yield 'list-first', f'{who} games played and {plural} in {year}', dict(stat, m=['games', key]), None
            yield 'list-last', f'{who} {plural} and games played in {year}', dict(stat, m=[key, 'games']), None
            third = metrics[(i + 2) % len(metrics)]
            composite = [[x[0], '>=', 1] for x in (metrics[i], nxt, third)]
            yield (
                'comma-conditions',
                f'{who} games played with {singular}, {nxt[2]} and {third[2]} in {year}',
                dict(count, c=composite),
                None,
            )
            yield (
                'comma-stat',
                f'{who} total {plural} in games with {nxt[2]}, {third[2]} in {year}',
                dict(total, c=composite[1:]),
                None,
            )
            yield 'follow-total', f'What about the number of {plural}?', dict(total, followed=1), dict(rate, m=[nxt[0]])
            yield (
                'mixed-count-rate',
                f'{who} games played and {plural} per game in {year}',
                dict(stat, m=['games', key], basis='game'),
                None,
            )
            unscoped = {k: v for k, v in total.items() if k != 'year'}
            yield (
                'follow-month',
                f'What about in June {year + 1}?',
                dict(unscoped, month=6, calendar_year=year + 1, followed=1),
                total,
            )
            yield (
                'follow-date',
                f'What about on {year + 1}-06-01?',
                dict(unscoped, date=f'{year + 1}-06-01', followed=1),
                total,
            )
            yield (
                'streak-games',
                f'{who} longest streak of games played with 1+ {plural} in {year}',
                dict(count, kind='streak'),
                None,
            )
            yield (
                'follow-opponent',
                f'What about against the {against}?',
                dict(total, opp=opp, oppname=oppname, followed=1),
                total,
            )
            yield (
                'follow-player-opponent',
                f'What about {name} against the {against}?',
                dict(total, opp=opp, oppname=oppname, followed=1),
                total,
            )


def parse(text, prev):
    if not ask_route.wants(text, None, prev):
        return 'other parser'
    try:
        q = a.check(a.parse(text, prev)[0])
    except a.Cannot:
        return None
    # The player endpoint supplies this implicit role at evaluation time for
    # these two single-role MLB hitters. Never replace a conflicting role.
    if q['sport'] == 'mlb' and q.get('players') in (['592450'], ['605141']):
        q.setdefault('role', 'hitting')
    return q


def run(filename, previous=None):
    before = [json.loads(line) for line in Path(previous).read_text().splitlines()] if previous else []
    counts = collections.Counter()
    failures = collections.Counter()
    changes = collections.Counter()
    with open(filename, 'x') as out:
        for i, (group, text, want, prev) in enumerate(grid()):
            row = dict(group=group, text=text, prev=prev, want=want)
            try:
                with (
                    patch.object(a.feeds, 'today', return_value=dt.date(2026, 3, 1))
                    if group == 'spring-mls'
                    else patch.object(a.feeds, 'today', return_value=dt.date(2026, 12, 1))
                    if group == 'relative-threshold'
                    else nullcontext()
                ):
                    got = parse(text, prev)
            except Exception as e:
                got = repr(e)
            ok = got == want
            counts[group] += 1
            if not ok:
                failures[group] += 1
            if previous:
                old = before[i]
                assert all(old[k] == v for k, v in row.items()), 'Grid or expectations changed'
                if old['got'] != got:
                    changes[group, 'fixed' if ok else 'regression' if old['ok'] else 'changed miss'] += 1
            print(json.dumps(dict(row, ok=ok, got=got), ensure_ascii=False), file=out)
    n = sum(counts.values())
    assert not previous or n == len(before)
    print(f'{n - sum(failures.values())}/{n} correct; misses: {dict(failures)}')
    if previous:
        print('Every difference:', dict(changes))
    return bool(failures)


if __name__ == '__main__':
    sys.exit(run(*sys.argv[1:]))
