"""Published counting stats. Keep season lines separate from the actual boxes.

A line is never an extra game. Exclusions, conditions, first-N, head-to-head
and random samples must still use the real appearances. A career count is
available only when that field was published for every included season.
"""

import collections
import functools
import gzip
import json
from pathlib import Path

import espn


@functools.lru_cache(maxsize=1)
def wnba_archive():
    # Football and basketball ESPN career tables are independent of the
    # box log, but even ESPN's WNBA season rows sometimes omit corrections.
    path = Path(__file__).with_name('sports_wnba.json.gz')
    if not path.exists():
        return {}  # Use available ESPN lines only, without archival corrections.
    with gzip.open(path) as file:
        return json.load(file)


def pooled(rows):
    if not rows:
        return {}
    return {k: sum(v[k] for v in rows) for k in set.intersection(*(set(v) for v in rows))}


BASEBALL = 'runs hits doubles triples homeRuns strikeOuts baseOnBalls hitByPitch atBats stolenBases caughtStealing plateAppearances totalBases rbi sacFlies outs earnedRuns wins losses saves blownSaves holds battersFaced gamesStarted'.split()
HOCKEY = 'goals assists points plusMinus powerPlayGoals powerPlayPoints gameWinningGoals shots shorthandedPoints pim gamesStarted shotsAgainst goalsAgainst shutouts wins losses'.split()
FOOTBALL = {
    'passing': {
        'CMP': 'completions',
        'ATT': 'passingAttempts',
        'YDS': 'passingYards',
        'TD': 'passingTouchdowns',
        'INT': 'interceptions',
        'SACK': 'sacks',
    },
    'receiving': {'REC': 'receptions', 'TGTS': 'receivingTargets', 'YDS': 'receivingYards', 'TD': 'receivingTouchdowns'},
    'rushing': {'CAR': 'rushingAttempts', 'YDS': 'rushingYards', 'TD': 'rushingTouchdowns', 'LST': 'fumblesLost'},
    'defensive': {
        'TOT': 'totalTackles',
        'SOLO': 'soloTackles',
        'FF': 'fumblesForced',
        'FR': 'fumblesRecovered',
        'PD': 'passesDefended',
        'INT': 'interceptions',
        'SACK': 'sacks',
    },
}


def baseball(pid, ty):
    data = espn.get(
        f'https://statsapi.mlb.com/api/v1/people/{pid}/stats?stats=yearByYear&group=hitting,pitching&gameType={"R" if ty == 2 else "P"}'
    )
    for group in data['stats']:
        role = group['group']['displayName']
        by_year = collections.defaultdict(list)
        for entry in group['splits']:
            by_year[int(entry['season'])].append(entry)
        for y, parts in by_year.items():
            # A traded player's team lines and the combined line are both returned.
            selected = [r for r in parts if 'team' not in r] or parts
            lines = []
            for r in selected:
                row = r['stat']
                games = row.get('gamesPitched', row['gamesPlayed']) if role == 'pitching' else row['gamesPlayed']
                if games:
                    lines.append(
                        {'games': games, **{k: row[k] for k in BASEBALL if isinstance(row.get(k), (float, int))}}
                    )
            if lines:
                yield role, y, pooled(lines)


def hockey(pid, ty):
    rows = espn.get(f'https://api-web.nhle.com/v1/player/{pid}/landing')['seasonTotals']
    for row in rows:
        if row['leagueAbbrev'] != 'NHL' or row['gameTypeId'] != ty or not row.get('gamesPlayed'):
            continue
        v = {'games': row['gamesPlayed'], **{k: row[k] for k in HOCKEY if isinstance(row.get(k), (float, int))}}
        if row.get('timeOnIce'):
            m, sec = map(int, row['timeOnIce'].split(':'))
            v['minutes'] = m + sec / 60
        if 'shotsAgainst' in v and row.get('savePctg') is not None:
            v['saves'] = round(row['savePctg'] * v['shotsAgainst'])
        yield '*', row['season'] % 10000, v


def espn_lines(s, pid, ty, bio):
    import sports

    url = f'{espn.WEB}/sports/{sports.PATH[s]}/athletes/{pid}/stats'
    if ty == 3:
        url += '?seasontype=3'
    d = espn.get(url)
    if ty == 3 and not any(f['name'] == 'seasontype' and str(f['value']) == '3' for f in d.get('filters', [])):
        return
    stats = collections.defaultdict(dict)
    for category in d['categories']:
        name = category['name']
        if name not in FOOTBALL and name not in ('averages', 'totals'):
            continue
        for entry in category['statistics']:
            y = entry['season']['year']
            fields = category['labels']
            values = [v.replace(',', '') for v in entry['stats']]
            line = stats[y, entry.get('teamId')]
            if 'GP' in fields and values[fields.index('GP')].isdigit():
                line['games'] = max(line.get('games', 0), int(values[fields.index('GP')]))
            if name == 'totals':
                line.update(sports.counts(fields, values, True))
            if name in FOOTBALL:
                if (bio['pos'] in ('QB', 'WR', 'RB', 'FB', 'TE', 'HB')) == (name == 'defensive'):
                    continue
                for key, raw in zip(fields, values):
                    if key in FOOTBALL[name] and raw.replace('.', '', 1).isdigit():
                        line[FOOTBALL[name][key]] = float(raw)
    years = collections.defaultdict(list)
    for (y, team), line in stats.items():
        if line.get('games'):
            years[y].append((team, line))
    for y, entries in years.items():
        combined = [v for team, v in entries if team in ('0', '-1', None)]
        yield '*', y, pooled(combined or [v for _, v in entries])


def international(pid, ty, league, years):
    import sports
    import re

    def index():
        d = sports.fetch(f'{sports.SOCCER}/athletes/{pid}/statisticslog')
        seen = set()
        for entry in d['entries']:
            for line in entry.get('statistics', []):
                if line.get('type') != 'total':
                    continue
                ref = line['statistics']['$ref']
                match = re.search(
                    r'/leagues/([a-z]{3}\.\d+|usa\.nwsl|eng\.w\.1)/seasons/(\d{4})/types/(\d+)/athletes/\d+/statistics/(\d+)',
                    ref,
                )
                if match:
                    seen.add(match.groups())
        return sorted(seen)

    def line(lg, y, kind, i):
        url = f'{sports.SOCCER}/leagues/{lg}/seasons/{y}/types/{kind}/athletes/{pid}/statistics/{i}'
        d = sports.fetch(url)
        v = {item['name']: item['value'] for c in d['splits']['categories'] for item in c['stats']}
        keys = 'totalGoals goalAssists totalShots shotsOnTarget minutes foulsCommitted foulsSuffered yellowCards redCards saves goalsConceded cleanSheet penaltyKickGoals'.split()
        # Unlike the event rows, the MLS season assist field already includes secondary assists.
        return {'games': int(v['appearances']), **{k: v[k] for k in keys if k in v}}

    def one(lg, y, kind, i):
        return sports.cache(f'published/soccer/{pid}/{lg}/{y}-{kind}-{i}', lambda: line(lg, y, kind, i), 7200)

    refs = []
    for lg, y, kind, i in sports.cache(f'published/soccer/{pid}/index', index, 21600):
        phase = 3 if lg in ('usa.1', 'usa.nwsl') and kind != '1' else 2
        if (not league or lg == league) and int(y) in years and ty in (0, phase):
            refs.append((lg, y, kind, i))
    groups = collections.defaultdict(list)
    for (_, y, _, _), v in zip(refs, espn.many(one, refs, workers=4)):
        if v['games']:
            groups[int(y)].append(v)
    return {'*': {y: pooled(parts) for y, parts in groups.items()}}


def published(s, pid, ty, bio, league='', years=()):
    """Return role → year → additive counts. Source failures are not zeros."""
    import sports

    if s == 'soccer':
        return international(pid, ty, league, years)
    if s in ('ncaam', 'ncaaw'):
        if ty != 0:
            return {}
        types = (0,)
    elif s in ('mlb', 'nhl', 'wnba', 'nfl'):
        types = (2, 3) if ty == 0 else (ty,)
    else:
        return {}
    if s == 'wnba' and pid == '244':
        return {}  # two different people share this feed ID

    def fetch(kind):
        if s == 'mlb':
            return list(baseball(pid, kind))
        if s == 'nhl':
            return list(hockey(pid, kind))
        return list(espn_lines(s, pid, kind, bio))

    groups = collections.defaultdict(list)
    for kind in types:
        archive = wnba_archive().get(pid, {}) if s == 'wnba' and kind == 2 else {}
        try:
            rows = sports.cache(f'published/{s}/{pid}/{kind}', lambda: fetch(kind), 1800)
        except Exception:
            if not archive:
                raise
            rows = []
        for role, year, v in rows:
            if str(year) not in archive:
                groups[role, int(year)].append(v)
        for y, v in archive.items():
            groups['*', int(y)].append(v)
    out = {}
    for (role, y), parts in groups.items():
        out.setdefault(role, {})[y] = pooled(parts)
    return out


def coverage(rows, games, years):
    # `years` is the selected scope, not the set of dates in the log.
    # A completely absent season still belongs in the career denominator.
    out = {}
    for role, source in rows.items():
        log = collections.Counter(g['s'] for g in games if g.get('role', '*') == role)
        lines = {y: source[y] for y in years if y in source}
        if not lines:
            continue
        missing = {y: v['games'] - log[y] for y, v in lines.items() if log[y] < v['games']}
        if role == 'hitting':  # a game he only pitched, ran or fielded in has no batting line; with every plate appearance there, nothing is missing
            bats = collections.Counter()
            for g in games:
                if g.get('role', '*') == role:
                    bats[g['s']] += g['v'].get('plateAppearances') or 0
            missing = {y: n for y, n in missing.items() if not bats[y] or bats[y] != lines[y].get('plateAppearances')}
        matched = log.keys() <= lines.keys()
        out[role] = {
            'years': lines,
            'short': missing,
            'total': pooled(list(lines.values())) if matched else {},
            'logged': dict(log),
        }
    return out
