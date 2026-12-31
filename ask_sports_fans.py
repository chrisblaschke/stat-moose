"""Fan-question coverage frozen before the independent-test follow-up.
Run with ASK_SPORTS=1. Checks query intent and answer tables, not just routing.
"""

import collections
import concurrent.futures as cf
import json
from pathlib import Path
import sys

import ask
import ask_route
from ask_sports_clauses import FIXTURES


def grid():
    for s, league, name, pid, year, ty, key, metric, _ in FIXTURES:
        subject = f'{name} {league} {metric}'
        for split in ('by year', 'by season', 'season by season', 'each season', 'by month', 'month by month'):
            period = 'month' if 'month' in split else 'season'
            yield (
                'groups',
                f'{subject} {split} in {year}' if period == 'month' else f'{subject} {split}',
                None,
                dict(split=period, kind='stat', column=period.title(), sport=s),
            )
        prev = f'{subject} in {year}'
        for phrase in ('just the home ones', 'what about on the road', 'and at home', 'only away games'):
            yield 'follow', phrase, prev, dict(home=int('home' in phrase), sport=s, year=year, players=[pid])
        for phrase in (
            'by quarter',
            'by week',
            'by stadium',
            'by opponent',
            'by age',
            'every other game',
            'in games started',
            'after halftime',
            'against top teams',
            'by year by month',
            'on winning teams',
            'in close games',
            'in the red zone',
            'without overtime',
            'against rookies',
            'by series',
            'in the second round',
        ):
            yield 'guard', f'{subject} {phrase} in {year}', None, False
    for text, expected in [
        ('Patrick Mahomes career playoff record', dict(kind='qb_record', ty=3, contains='17 wins and 4 losses')),
        ('Tom Brady playoff win loss record', dict(kind='qb_record', ty=3, contains='35 wins and 13 losses')),
        ('TJ Watt sacks by season', dict(split='season', column='Season')),
        ('Cale Makar goals by year', dict(split='season', column='Season')),
        ('Bobby Witt Jr stolen bases by year', dict(split='season', column='Season')),
        ('Cal Raleigh homers by month 2025', dict(split='month', column='Month')),
        ('Mahomes games with 2+ total touchdowns 2024', dict(contains='9 games')),
        ('How many games did Derrick Henry score multiple touchdowns in 2024?', dict(contains='5 games')),
        ('How many games did Aaron Judge hit multiple home runs in 2024?', dict(contains='5 games')),
        ('Mahomes most touchdowns in a game in 2024', dict(kind='best', contains='touchdown')),
        ('Mahomes scrimmage touchdowns in 2024', dict(contains='2 rushing and receiving touchdowns')),
        ('Top 1 NFL career total touchdowns', dict(contains='208 total touchdowns')),
        ('MLB single season home run leaderboard since 1990', dict(rows=12)),
        ('Bo Nix passing yards in his last playoff game at Oregon in 2023', False),
        ('How many games did Josh Allen run for a TD and 50 yards in 2024?', dict(contains='4 games')),
        ('How often did Josh Allen score a touchdown in 2024?', dict(contains='touchdown', condition='scoredTD')),
        ('How many home runs per game did Aaron Judge hit at home in 2024?', dict(m=['homeRuns'], home=1)),
        ('Who led the AL in batting average in 2025', dict(circuit='AL', contains='Judge')),
        ('who won AL MVP 2024', dict(circuit='AL', contains='Judge')),
        ('who won NL MVP 2024', dict(circuit='NL', contains='Ohtani')),
        ('How many MVPs does Aaron Rodgers have', dict(kind='awards', rows=4)),
        ('Most receiving yards in a season ever', dict(contains='Johnson')),
        ('Top scorers in La Liga right now', dict(kind='leaders', league='esp.1')),
        ('Who leads the league in goals NHL', dict(kind='leaders', sport='nhl')),
        ('Juan Soto stats vs lefties 2025', dict(hand='L', sport='mlb')),
        ('Judge home runs off right handers 2024', dict(hand='R', sport='mlb')),
        ('Yankees record vs Red Sox 2025', dict(kind='record', sport='mlb', contains='Red Sox')),
        ('Cowboys record at home this year', dict(kind='record', sport='nfl', home=1)),
        ('Eagles longest win streak 2024', dict(kind='team_streak', contains='10 games')),
        ('Atlantic division standings', dict(kind='standings', sport='nhl', rows=8)),
        ('AP Top 25 college football', dict(kind='poll', rows=25)),
        ('Who won March Madness 2025', dict(contains='Florida')),
        ('Zach Edey most points in a game Purdue', dict(kind='best', club='PUR')),
        ('Ashton Jeanty rushing yards 2024', dict(sport='cfb', contains='2,601')),
        ('Alabama vs Georgia football last 5 meetings', dict(rows=5)),
        ('Arsenal vs Tottenham last result', dict(rows=1, contains='Tottenham')),
        ('Who won the Champions League 2025', dict(contains='Paris')),
        ('Who won the 2026 World Cup', dict(kind='awards', league='fifa.world')),
        ('2022 World Cup standings', dict(kind='standings', league='fifa.world')),
        ('Champions League table 2024-25', dict(kind='standings', league='uefa.champions')),
        ('Cole Palmer penalties scored 2024-25', dict(m=['penaltyKickGoals'])),
        ('Who will win March Madness next year', False),
        ('Joe Burrow career playoff record by venue', False),
        ('Caitlin Clark stats by season and team', False),
        ('Chiefs record against winning teams 2024', False),
        ('Shohei Ohtani playoff record by inning', False),
        ('Who led the AL in slugging versus lefties 2023', False),
        ('How many touchdowns did Josh Allen throw in the fourth quarter in 2024', False),
    ]:
        yield 'review', text, None, expected
    for prompt, prev, expected in [
        ('just the home ones', 'Jamarr Chase stats last 5 games', dict(last=5, home=1)),
        ('how many of those on the power play', 'Connor McDavid points this season', dict(m=['powerPlayPoints'])),
        ('how many tds', 'Ashton Jeanty rushing yards 2024', dict(sport='cfb', m=['rushingTouchdowns'])),
        ('what about on the road', 'Aaron Judge home runs at home 2024', dict(home=0, year=2024)),
        ('how about in the playoffs', 'Jared Goff stats in December 2024', dict(ty=3, year=2024)),
    ]:
        yield 'follow', prompt, prev, expected


def test(case):
    group, t, context, expected = case
    try:
        prev = ask.answer(context).get('query') if context else None
        r = ask.answer(t, prev=prev)
        q = r.get('query', {})
        table = (r.get('tables') or [{}])[0]
        checks = dict(
            q,
            column=(table.get('cols') or [None])[0],
            rows=len(table.get('rows', [])),
            condition=(q.get('c') or [[None]])[0][0],
        )
        ok = (
            not r['ok']
            if not expected
            else r['ok']
            and all(
                (v.lower() in r['sentence'].lower() if k == 'contains' else checks.get(k) == v) for k, v in expected.items()
            )
        )
        return dict(
            group=group,
            text=t,
            context=context,
            expected=expected,
            ok=ok,
            answered=r['ok'],
            q=q,
            sentence=r['sentence'],
            rows=checks['rows'],
        )
    except Exception as e:
        return dict(group=group, text=t, context=context, expected=expected, ok=False, answered=False, sentence=repr(e))


if __name__ == '__main__':
    assert ask_route.OPEN and ask_route.nba_ready()
    counts = collections.Counter()
    with Path(sys.argv[1]).open('x') as out, cf.ThreadPoolExecutor(4) as pool:
        for result in pool.map(test, grid()):
            counts[result['group'], 'pass' if result['ok'] else 'wrong' if result['answered'] else 'refusal'] += 1
            print(json.dumps(result, ensure_ascii=False), file=out, flush=True)
    print(sum(counts.values()), dict(counts))
