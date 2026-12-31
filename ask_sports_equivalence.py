"""Check real two-turn answers against the same requests written out.

ASK_SPORTS=1 uv run python ask_sports_equivalence.py /tmp/pairs.jsonl
No expected stat values. A refusal is never counted as an answer match.
"""

import collections
import datetime as dt
from unittest.mock import patch
import ask_sports_feeds as feeds
import concurrent.futures as cf
import functools
import os
import json
import sys

import ask
import ask_route
from ask_sports_grid import LEAGUES


def examples():
    for player in ('Aja Wilson', 'Connor McDavid'):
        for follow in ('What about points against Dallas?', 'points against Dallas', 'against Dallas', 'vs Dallas'):
            yield 'opponent', player + ' points 2024', follow, player + ' points against Dallas 2024'
    for first, short, full in [
        (
            'How many touchdowns did Josh Allen score in 2024',
            'rushing yards too',
            'Josh Allen touchdowns scored and rushing yards total in 2024',
        ),
        (
            'Patrick Mahomes passing yards regular season and playoffs 2024',
            'touchdowns too',
            'Patrick Mahomes passing yards and touchdowns regular season and playoffs 2024',
        ),
        (
            'Patrick Mahomes passing yards regular season and playoffs 2024',
            'how many did Josh Allen have',
            'Josh Allen passing yards regular season and playoffs 2024',
        ),
        (
            'Kyle Schwarber hits with the Phillies in 2024',
            'home runs too',
            'Kyle Schwarber hits and home runs with the Phillies in 2024',
        ),
        ('Zach Edey points at Purdue 2024', 'rebounds too', 'Zach Edey points and rebounds at Purdue 2024'),
        (
            'Caitlin Clark games with fewer than 20 points and fewer than 5 turnovers in 2024',
            'how many did Angel Reese have',
            'Angel Reese games with fewer than 20 points and fewer than 5 turnovers in 2024',
        ),
        (
            'Connor McDavid goals 2023-24',
            'Stephen Curry points without Draymond Green that season',
            'Stephen Curry points without Draymond Green 2023-24',
        ),
        (
            'Connor McDavid goals 2023-24',
            'LeBron James points by opponent that season',
            'LeBron James points by opponent 2023-24',
        ),
        (
            'Connor McDavid goals 2023-24',
            'NBA Stephen Curry points without Draymond Green that season',
            'NBA Stephen Curry points without Draymond Green 2023-24',
        ),
        ('Braden Smith NCAAM points 2024', 'Zach Edey assists that season', 'Zach Edey NCAAM assists 2023-24'),
        ('Angel Reese NCAAW points 2024', 'Caitlin Clark assists that year', 'Caitlin Clark NCAAW assists 2023-24'),
        ('Coyotes record 2023-24', 'what about the Kings', 'Los Angeles Kings record 2023-24'),
        ('Coyotes record 2023-24', 'what about Boston', 'Boston Bruins record 2023-24'),
        ('Yankees record 2024', 'what about Toronto', 'Blue Jays record 2024'),
        (
            'Champions League 2023-24 standings',
            'who won the Champions League that year',
            'Who won the Champions League 2023-24',
        ),
        ('Arsenal record 2023-24', 'Champions League final score that season', 'Champions League final score 2023-24'),
        (
            'last time Caitlin Clark had 20+ points in 2024',
            'how many did Angel Reese have',
            'Angel Reese games with 20+ points 2024',
        ),
        ('Kyle Schwarber hits with the Phillies by season', 'how many did Aaron Judge have', 'Aaron Judge hits by season'),
        ('Patrick Mahomes passing yards 2024', 'touchdowns too', 'Patrick Mahomes passing yards and touchdowns 2024'),
        ('Ashton Jeanty CFB rushing yards 2024', 'touchdowns too', 'Ashton Jeanty CFB rushing yards and touchdowns 2024'),
        ('Shohei Ohtani hits 2024', 'steals too', 'Shohei Ohtani hits and stolen bases 2024'),
        ('Messi La Liga goals 2011-12', 'assists too', 'Messi La Liga goals and assists 2011-12'),
        ('Messi La Liga goals 2011-12', 'shots too', 'Messi La Liga goals and shots 2011-12'),
        ('Lions record 2023', 'and the year before', 'Lions record 2022'),
        ('NFC North standings 2022', 'who won the Super Bowl that year', 'Who won the Super Bowl 2022'),
        (
            'Darren Waller receiving yards per game 2020',
            'just in wins',
            'Darren Waller receiving yards per game 2020 in wins',
        ),
        ('Adam Dunn home runs by year', 'strikeouts too', 'Adam Dunn home runs and strikeouts by year'),
        ('AL Cy Young 2015', 'who won it in the NL', 'NL Cy Young 2015'),
        ('Elly De La Cruz stolen bases 2024', 'and caught stealing', 'Elly De La Cruz caught stealing 2024'),
        ('Mariano Rivera career saves', 'vs Trevor Hoffman', 'Mariano Rivera vs Trevor Hoffman career saves'),
        ('Hart trophy 2018', 'how about the Norris', 'NHL Norris trophy 2018'),
        ('Coyotes record 2023-24', 'what about the Sharks', 'Sharks record 2023-24'),
        ('Artemi Panarin multi point games 2023-24', 'Connor McDavid assists that season', 'Connor McDavid assists 2023-24'),
        ('WNBA MVP 2021', 'what about defensive player of the year', 'WNBA defensive player of the year 2021'),
        ('Angel Reese double doubles 2024', 'how many did Aliyah Boston have', 'Aliyah Boston double doubles 2024'),
        ('Who won March Madness 2014', 'who did they beat', 'Who won March Madness 2014'),
        ('Inter Miami record 2024', 'now Aaron Judge home runs 2022', 'Aaron Judge home runs 2022'),
        ('Who had the most points in the WNBA in 2024?', 'rebounds?', 'Who had the most rebounds in the WNBA in 2024?'),
        ('Cole Palmer goals 2024 Premier League', 'Palmer assists in 2024', 'Cole Palmer assists in 2024'),
        ('Reggie Jackson MLB home runs 1977', 'Reggie Jackson stats?', 'Reggie Jackson stats?'),
        ('Braden Smith NCAAM points 2024', 'What about Stephen Curry last 10 games?', 'Stephen Curry last 10 games'),
        ('Zach Edey ppg 2023-24', 'Edey points since 2025', 'Zach Edey points since 2025'),
    ]:
        yield 'continuation', first, short, full
    yield 'surname', 'Aja Wilson points 2024', 'Clark points', 'Caitlin Clark WNBA points'
    yield 'surname', 'Aja Wilson points 2024', 'Clark points 2024', 'Caitlin Clark WNBA points 2024'
    yield 'nickname', 'Arsenal record 2024', 'What about the Spurs?', 'Tottenham Hotspur record 2024'
    for nickname, team in [
        ('Leafs', 'Toronto Maple Leafs'),
        ('Habs', 'Montreal Canadiens'),
        ('Pats', 'New England Patriots'),
        ('Niners', 'San Francisco 49ers'),
        ('Bucs', 'Tampa Bay Buccaneers'),
        ('Yanks', 'New York Yankees'),
    ]:
        yield 'nickname', 'LeBron career points', nickname + ' record', team + ' record'
    for sport, lg, y, ty, person, pid, other, _, *rest in LEAGUES:
        stats = rest[-1]
        metric = stats[0][1]
        second = stats[1][1]
        base = f'{person} {lg} {metric}'
        prev = f'{base} in {y}'
        replacement = {'wnba': 2025, 'ncaam': 2025}.get(sport, y - 1)
        for follow, full in [
            (second, f'{person} {lg} {second} in {y}'),
            ('and ' + str(replacement), f'{base} in {replacement}'),
            ('What about at home?', prev + ' at home'),
            ('What about on the road?', prev + ' on the road'),
            ('what about per game?', prev + ' per game'),
            ('by year', prev + ' by year'),
            ('Same for ' + other, f'{other} {lg} {metric} in {y}'),
            ('Same stats for ' + other, f'{other} {lg} {metric} in {y}'),
        ]:
            yield 'player', prev, follow, full
        if sport not in ('ncaam', 'ncaaw', 'soccer', 'cfb'):
            yield 'split', prev, 'in the playoffs', prev + ' in the playoffs'
        for follow in ['last season', 'this season']:
            if sport in ('wnba', 'nhl', 'mlb', 'nfl', 'soccer'):
                # Salah has no 2026 Premier League line. Use a player with logs for both seasons.
                subject = base if sport != 'soccer' else 'Erling Haaland Premier League goals'
                yield 'relative', subject + f' in {y}', follow, subject + ' ' + follow
        for first in [
            f'{person} {lg} {metric} by year',
            f'{person} {lg} {metric} at home',
            f'{person} {lg} {metric} per game',
        ]:
            yield 'season', first, 'and ' + str(y), first + ' in ' + str(y)
        # Exercise the rest of the pair grid's season and subject changes
        # using actual first questions rather than synthetic route contexts.
        for template in [
            f'{person} vs {other} {lg} {metric}',
            f'{person} {lg} most {metric} in a game',
            f'{person} {lg} games with 1+ {metric}',
            f'{person} {lg} longest streak with 1+ {metric}',
            f'last time {person} {lg} had 1+ {metric}',
        ]:
            yield 'kinds', template + f' in {y}', f'and {replacement}', template + f' in {replacement}'
        for prefix in ('', 'What about '):
            yield (
                'identity',
                prev,
                prefix + person.split()[-1] + ' ' + metric,
                base if sport != 'soccer' else f'{person} {metric}',
            )
        for split in ('at home', 'on the road'):
            yield 'split', prev + ' by season', split, prev + ' by season ' + split
    for metric in ('ERA', 'home run', 'wins', 'batting average', 'WHIP', 'saves', 'strikeouts'):
        for new in ('strikeouts', 'ERA', 'home runs', 'saves', 'hits'):
            if metric.rstrip('s') != new.rstrip('s'):
                yield 'leaders', f'MLB {metric} leaders 2024', new + '?', f'MLB {new} leaders 2024'
    for first, follow, full in [
        ('MLB batting home run leaders 2024', 'strikeouts?', 'MLB batting strikeouts leaders 2024'),
        ('MLB pitching ERA leaders 2024', 'strikeouts?', 'MLB pitching strikeouts leaders 2024'),
        ('MLB pitchers ERA leaders 2024', 'strikeouts?', 'MLB pitchers strikeouts leaders 2024'),
        ('home run leaders', 'strikeouts?', 'MLB strikeouts leaders'),
        (
            'Kyle Schwarber home runs by season',
            'only with the Phillies',
            'Kyle Schwarber home runs with the Phillies by season',
        ),
        ('MLB standings 2024', 'and 2023', 'MLB standings 2023'),
        ('Who won the Super Bowl in 2024', 'and 2023', 'Who won the Super Bowl in 2023'),
        ('Who won the World Series in 2024', 'and 2023', 'Who won the World Series in 2023'),
        ('Who won the Stanley Cup in 2024', 'and 2023', 'Who won the Stanley Cup in 2023'),
        ('Yankees record 2024', 'and 2023', 'Yankees record 2023'),
        ('Arsenal record 2024', 'and 2023', 'Arsenal record 2023'),
        ('who led the WNBA in steals 2022', 'blocks?', 'who led the WNBA in blocks 2022'),
        ('who led the AL in steals 2014', 'what about the NL', 'who led the NL in steals 2014'),
        ('who led the NFL in sacks 2018', 'and 2019', 'who led the NFL in sacks 2019'),
        ('La Liga top scorer 2019-20', 'and the season after', 'La Liga top scorer 2020-21'),
        ('Caitlin Clark 20 point games 2024', 'and 2025', 'Caitlin Clark 20 point games 2025'),
        ('Aja Wilson 30 point games 2024', 'how about 2023', 'Aja Wilson 30 point games 2023'),
        ('Zach Edey ppg 2023-24', 'rebounds?', 'Zach Edey rebounds per game 2023-24'),
        ('Bukayo Saka goals by season', 'assists', 'Bukayo Saka assists by season'),
        ('Derrick Henry rushing yards each year', 'same thing for Nick Chubb', 'Nick Chubb rushing yards each year'),
        ('Phil Kessel goals by season', 'assists instead', 'Phil Kessel assists by season'),
        (
            'Josh Allen passing yards in 2024',
            'How many TDs at home?',
            'How many passing TDs did Josh Allen throw at home in 2024?',
        ),
        (
            'Josh Allen passing yards in 2024',
            'How many touchdowns scored?',
            'How many touchdowns did Josh Allen score in 2024?',
        ),
        ('Josh Allen passing yards in 2024', 'touchdowns rushing?', 'Josh Allen rushing touchdowns 2024'),
        (
            'Josh Allen passing yards in 2024',
            'How many touchdowns rushing?',
            'How many rushing touchdowns did Josh Allen have in 2024?',
        ),
        ('Georgia football record 2021', 'and 2022', 'Georgia football record 2022'),
        ('Premier League table 2003-04', 'what about 2015-16', 'Premier League table 2015-16'),
        ('Frank Gore career rushing yards', 'what about in the playoffs', 'Frank Gore career rushing yards in the playoffs'),
    ]:
        yield 'context', first, follow, full
    for player in ('Aaron Judge', 'Mookie Betts', 'Bryce Harper'):
        for stat in ('home runs', 'hits'):
            base = f'{player} {stat}'
            prev = base + ' in 2024'
            for follow, full in [
                ('for 2023', base + ' in 2023'),
                ('for the playoffs', base + ' in the playoffs in 2024'),
                ('for Juan Soto', f'Juan Soto {stat} in 2024'),
                ('with 2+ hits', prev + ' with 2+ hits'),
            ]:
                yield 'mlb', prev, follow, full
    for league in ('MLS', 'NWSL', 'Premier League'):
        for when in ('last season', 'this season', '2023'):
            yield 'calendar', league + ' standings 2024', when, league + ' standings ' + when
    for league in ('MLS', 'NWSL'):
        for when in ('last season', 'this season'):
            yield 'spring', league + ' standings 2024', when, league + ' standings ' + when
    for cup in ('Champions League', 'Europa League'):
        for when in ('2022', '2023', '2024', '2024-25', 'last year', 'last season'):
            yield 'final', 'Who won the ' + cup + ' 2025?', when, 'Who won the ' + cup + ' ' + when + '?'


@functools.lru_cache(maxsize=1024)
def answer(text):
    return ask.answer(text)


def compare(case):
    group, first, follow, full = case
    before = answer(first)
    actual = ask.answer(follow, prev=before.get('query')) if before['ok'] else before
    expected = answer(full)
    if not before['ok']:
        state = 'first refused'
    elif not expected['ok']:
        state = 'full refused'
    elif not actual['ok']:
        state = 'follow refused'
    elif any(actual.get(k) != expected.get(k) for k in ('sentence', 'tables')):
        state = 'different'
    else:
        state = 'match'
    return dict(
        group=group,
        first=first,
        follow=follow,
        full=full,
        state=state,
        got=actual['sentence'],
        want=expected['sentence'],
        query=actual.get('query'),
        comparison=expected.get('query'),
    )


def run(filename):
    assert ask_route.OPEN and ask_route.nba_ready()
    counts = collections.Counter()
    with open(filename or os.devnull, 'x' if filename else 'w') as f, cf.ThreadPoolExecutor(5) as pool:
        jobs = list(examples())
        results = list(pool.map(compare, [job for job in jobs if job[0] != 'spring']))
        answer.cache_clear()
        with patch.object(feeds, 'today', return_value=dt.date(2026, 4, 12)):
            results += list(pool.map(compare, [job for job in jobs if job[0] == 'spring']))
        for r in results:
            counts[r['state']] += 1
            print(json.dumps(r, ensure_ascii=False), file=f, flush=True)
            if r['state'] != 'match':
                print(r['state'], r['first'], '→', r['follow'], r['got'][:80], r['want'][:80], flush=True)
    print(sum(counts.values()), dict(counts))
    return counts['match'] != sum(counts.values())


if __name__ == '__main__':
    sys.exit(run(sys.argv[1]))
