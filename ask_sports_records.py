"""Narrow lookups for historical records missing from ESPN’s career feed.

Validate the heading, year span and identity, and cite the published table.
Never treat the best partial season log as an all-time record.
"""

import re
import urllib.request
import bs4
import espn
import ask_sports_feeds as feeds
from ask_sports_feeds import Cannot, table
import ask_sports_words as words

YARDS = {'passingYards': 'passing', 'rushingYards': 'rushing', 'receivingYards': 'receiving'}
SCORERS = 'UEFA_Champions_League_top_scorers'


def longest_kick():
    # The league publishes this historical list separately from its season
    # leaderboards. Date the claim; later seasons may change the ranking.
    url = 'https://media.nfl.com/football-information/2025/seven-from-sunday/seven-from-sunday---week-9-'

    def load():
        with urllib.request.urlopen(url, timeout=8) as response:
            soup = bs4.BeautifulSoup(response.read(2000000), 'lxml')
        for html in soup.select('table'):
            rows = [[cell.get_text(' ', strip=True) for cell in tr.select('td,th')] for tr in html.select('tr')]
            if rows and rows[0] == ['PLAYER', 'TEAM', 'DATE', 'YARDS'] and len(rows) > 2:
                return rows[1:]
        raise Cannot('The NFL record table is unavailable.')

    rows = espn.cached('sports/questions/nfl-longest-kicks-2025.gz', 86400, load)
    player, team, date, yards = rows[0]
    if not yards.isdigit() or any(not r[-1].isdigit() or int(r[-1]) > int(yards) for r in rows):
        raise Cannot('I could not verify the NFL field goal record.')
    return (
        f'{player} set the NFL record with a {yards}-yard field goal for {team} on {date}.',
        [table(['Kicker', 'Team', 'Date', 'Yards'], rows, 'Longest NFL field goals through Week 9 of 2025')],
        [url],
    )


def archive(slug):
    url = 'https://en.wikipedia.org/wiki/List_of_' + slug

    def load():
        request = urllib.request.Request(url, headers={'User-Agent': 'SideBySideSports/1.0 (statistics tables)'})
        with urllib.request.urlopen(request, timeout=10) as response:
            soup = bs4.BeautifulSoup(response.read(4000000), 'lxml')
        for t in soup.select('table.wikitable'):
            trs = t.select('tr')
            headers = [c.get_text(' ', strip=True) for c in trs[0].select('th,td')]
            if slug == SCORERS:
                if headers[:4] != ['Rank', 'Player', 'Goals', 'Apps']:
                    continue
            elif len(trs) < 90 or headers[0] != 'Season' or not {'Yds', 'Yards'} & set(headers):
                continue
            for node in t.select('sup'):
                node.decompose()
            rows = []
            spans = {}
            for tr in trs[1:]:
                cells = tr.select('th,td')
                if not cells:
                    continue
                # Tied leaders can share both a season and a stat cell.
                row = []
                remaining = iter(cells)
                for col in range(len(headers)):
                    if col in spans:
                        value, n = spans.pop(col)
                    else:
                        cell = next(remaining, None)
                        if cell is None:
                            break
                        value, n = cell.get_text(' ', strip=True), int(cell.get('rowspan', 1))
                    row.append(value)
                    if n > 1:
                        spans[col] = value, n - 1
                if next(remaining, None) is not None:
                    raise Cannot('Unexpected columns in the record table.')
                if len(row) != len(headers):
                    raise Cannot('The record table has an unsupported layout.')
                rows.append(row)
            return [headers, rows]
        raise Cannot('I couldn’t verify that historical record table.')

    return espn.cached(f'sports/questions/archive-{slug}.gz', 21600, load), url


def career(q, person):
    (_, rows), url = archive(SCORERS)
    target = feeds.fold(person['name'])
    exact = [r for r in rows if feeds.fold(r[1]) == target]
    if len(exact) != 1 or not exact[0][2].isdigit():
        raise Cannot('That player is not on the published all-time scoring list.')
    _, name, goals, games, _, years, _ = exact[0]
    if not games.isdigit() or int(goals) < 1:
        raise Cannot('I couldn’t verify the career total.')
    line = (
        f'{name} scored {goals} goals in {games} games over their Champions League career ({years}), excluding qualifying.'
    )
    return line, [table(['Player', 'Games', 'Goals'], [[name, games, goals]])], [url]


def nfl(q):
    k = q['m'][0]
    if k not in YARDS or q.keys() & {'limit', 'rank', 'position', 'career'} or q.get('basis') != 'total' or q.get('ty') != 2:
        raise Cannot('Ask for a single NFL passing, rushing or receiving yards record.')
    category = YARDS[k]
    (columns, rows), url = archive('NFL_annual_' + category + '_yards_leaders')
    field = columns.index('Yds' if 'Yds' in columns else 'Yards')
    records = []
    for row in rows:
        if not row[0].isdigit():
            raise Cannot('The season list has a missing year.')
        winner = re.split(r'\s*[(*†‡^\[]', row[1])[0].strip()
        value = int(re.match(r'[\d,]+', row[field])[0].replace(',', ''))
        records.append((value, winner, int(row[0])))
    years = {r[2] for r in records}
    if min(years) != 1932 or years != set(range(1932, max(years) + 1)):
        raise Cannot('The annual leaders list is incomplete.')
    year = feeds.current('nfl')
    if max(years) < year - 1:
        raise Cannot('The annual leaders list is not up to date.')
    if year > max(years):
        live = feeds.get(feeds.core('nfl') + f'/seasons/{year}/types/2/leaders?limit=10', 300)
        current = next(c['leaders'] for c in live['categories'] if c['name'] == k)
        for leader in current:
            if leader['value'] < max(records)[0]:
                break
            records.append((int(leader['value']), feeds.athlete(leader), year))
    best = max(records)[0]
    tied = [[name, y, f'{v:,}'] for v, name, y in records if v == best]
    names = words.listed(f'{r[0]} ({r[1]})' for r in tied)
    return (
        f'{names} set the NFL single-season record for {category} yards with {best:,}.',
        [table(['Player', 'Season', category.title() + ' yards'], tied)],
        [url, 'NFL annual regular-season leaders since 1932, plus ESPN’s current season.'],
    )


def active_mlb(q, label):
    k = q['m'][0]
    if k not in ('hits', 'homeRuns', 'rbi', 'stolenBases') or q.get('role') == 'pitching' or q.get('ty') != 2:
        raise Cannot('Try an active MLB hitter leaderboard in hits, home runs, RBI, or steals.')
    year = feeds.today().year
    clubs = {e['id'] for e in feeds.get(feeds.MLB + f'teams?sportId=1&season={year}')['teams']}
    url = (
        feeds.MLB
        + f'stats/leaders?leaderCategories={feeds.MLB_METRICS[k]}&sportId=1&statType=career&statGroup=hitting&limit=1000&hydrate=person(currentTeam)'
    )
    data = feeds.get(url)['leagueLeaders'][0]['leaders']
    n = q.get('rank') or q.get('limit', 1)
    rows = []
    for row in data:
        person = row['person']
        if len(rows) >= n and row['value'] != rows[-1][-1]:
            break
        if person['active'] and person.get('currentTeam', {}).get('id') in clubs:
            rank = rows[-1][0] if rows and rows[-1][-1] == row['value'] else len(rows) + 1
            rows.append([rank, person['fullName'], row['value']])
    else:
        raise Cannot('The all-time list is too short to verify this active-player rank.')
    if q.get('rank'):
        rows = [r for r in rows if r[0] == n]
    if not rows:
        raise Cannot('That rank is skipped because of a tie.')
    names = words.listed(r[1] for r in rows if r[0] == rows[0][0])
    return (
        f'{names} ranked {words.ordinal(rows[0][0])} among active MLB players with {int(rows[0][-1]):,} career {label}.',
        [table(['Rank', 'Player', label], rows)],
        ['Active players listed by MLB with a current major-league club.'],
    )
