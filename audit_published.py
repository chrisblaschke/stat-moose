"""Bulk audit of regular-season boxes against the league's published totals.

Run each league separately, e.g. uv run python audit_published.py wnba /tmp/coverage.
Keeps input checkpoints under the supplied path for retries, never modifies fixtures.
"""

import collections
import concurrent.futures as cf
import csv
import re
import unicodedata
import gzip
import json
import sys
from pathlib import Path
import datetime as dt
import time
import urllib.request
import urllib.parse
import bs4

import espn
import sports

NOW = dt.date.today().year


def saved(path, make):
    if path.exists():
        return json.loads(gzip.decompress(path.read_bytes()))
    data = make()
    path.parent.mkdir(exist_ok=True, parents=True)
    path.with_suffix('.tmp').write_bytes(gzip.compress(json.dumps(data).encode(), compresslevel=2))
    path.with_suffix('.tmp').replace(path)
    return data


def bref(y):
    url = f'https://www.basketball-reference.com/wnba/years/{y}_totals.html'
    request = urllib.request.Request(url, headers={'User-Agent': 'SideBySideSports/1.0'})
    with urllib.request.urlopen(request, timeout=25) as response:
        html = response.read()
    soup = bs4.BeautifulSoup(html, 'lxml')
    rows = []
    for tr in soup.select('table#totals tbody tr'):
        cells = {c.get('data-stat'): c.get_text(strip=True) for c in tr.select('th,td')}
        a = tr.select_one('[data-stat=player] a')
        if not a or not cells.get('g', '').isdigit():
            continue
        rows.append(
            [
                a['href'].split('/')[-1].split('.')[0],
                a.get_text(strip=True),
                cells['team'],
                {k: int(cells[v]) for k, v in WB.items() if cells.get(v, '').isdigit()},
            ]
        )
    if not rows:
        raise ValueError(url)
    return rows


WB = dict(
    games='g',
    minutes='mp',
    points='pts',
    assists='ast',
    rebounds='trb',
    steals='stl',
    blocks='blk',
    fouls='pf',
    turnovers='tov',
    fg='fg',
    fga='fga',
    three='fg3',
    threea='fg3a',
    ft='ft',
    fta='fta',
)


def wnba_index(y):
    url = f'{espn.WEB}/sports/basketball/wnba/statistics/byathlete?season={y}&seasontype=2&limit=500&isqualified=false'
    data = espn.get(url)
    assert data['requestedSeason']['year'] == y and data['pagination']['pages'] == 1
    labels = {c['name']: c['names'] for c in data['categories']}
    rows = {}
    for row in data['athletes']:
        v = {k: b for c in row['categories'] for k, b in zip(labels[c['name']], c['values']) if b is not None}
        if not v.get('gamesPlayed'):
            continue
        rows[row['athlete']['id']] = [
            row['athlete']['displayName'],
            int(v['gamesPlayed']),
            v.get('points'),
            round(v['avgAssists'] * v['gamesPlayed']) if 'avgAssists' in v else None,
        ]
    return rows


def wnba_game(pair):
    pid, y = pair
    if y < sports.START['wnba']:
        return []
    return sports.season_rows('wnba', pid, y, 2, {}, None)


def wnba(path):
    def get_index(y):
        return saved(path / f'index/{y}.gz', lambda: wnba_index(y))

    def get_boxes(pair):
        pid, y = pair
        try:
            games = wnba_game(pair)
            return {k: sum(g['v'].get(k, 0) for g in games) for k in WB} | {'games': len(games)}
        except Exception as e:
            print('error', pair, repr(e))
            return None

    def year(y):
        try:
            pub = get_index(y)
            file = path / f'log/{y}.gz'
            games = saved(
                file, lambda: {pid: v for pid, v in zip(pub, pool.map(get_boxes, [(p, y) for p in pub])) if v is not None}
            )
            print(y, len(pub), len(games), sum(games[k]['games'] < pub[k][1] for k in games), flush=True)
        except Exception as e:
            print(y, repr(e), flush=True)

    with cf.ThreadPoolExecutor(6) as pool:
        for y in range(1997, NOW + 1):
            year(y)


def archive(path):
    for y in range(1997, NOW + 1):
        out = path / f'bref/{y}.gz'
        if out.exists():
            continue
        try:
            lines = saved(out, lambda: bref(y))
            print(y, len(lines), flush=True)
        except Exception as e:
            print(y, repr(e), flush=True)
        time.sleep(4)


MLB = 'https://statsapi.mlb.com/api/v1/'
BAT = ('hits', 'homeRuns', 'runs', 'doubles', 'triples', 'atBats', 'stolenBases', 'baseOnBalls', 'rbi', 'strikeOuts')
PITCH = ('hits', 'outs', 'earnedRuns', 'strikeOuts', 'wins', 'losses', 'baseOnBalls', 'homeRuns', 'saves')


def mlb_year(year):
    pub = {}
    for role in ('hitting', 'pitching'):
        stats = espn.get(MLB + f'stats?stats=season&season={year}&sportIds=1&group={role}&playerPool=ALL&limit=3000')[
            'stats'
        ][0]
        assert len(stats['splits']) == stats['totalSplits']
        for entry in stats['splits']:
            values = entry['stat']
            if not values.get('gamesPlayed'):
                continue
            pid = str(entry['player']['id'])
            fields = BAT if role == 'hitting' else PITCH
            pub.setdefault(pid, {})[role] = {
                'games': values.get('gamesPitched', values['gamesPlayed']),
                **{k: values[k] for k in fields if k in values},
            }
    return pub


def mlb_boxes(y, ids):
    fields = 'people,id,stats,splits,group,displayName,game,gamePk,stat,gamesPitched,gamesPlayed,' + ','.join(
        sorted(set(PITCH + BAT))
    )
    url = (
        MLB
        + 'people?personIds='
        + ','.join(ids)
        + f'&hydrate=stats(group=[hitting,pitching],type=[gameLog],season={y},gameType=R)&fields='
        + fields
    )
    out = {}
    for p in espn.get(url)['people']:
        pid = str(p['id'])
        out[pid] = {}
        for group in p.get('stats', []):
            role = group['group']['displayName']
            stats = [
                row['stat']
                for row in group['splits']
                if role != 'pitching' or row['stat'].get('gamesPitched', row['stat'].get('gamesPlayed'))
            ]
            out[pid][role] = {
                'games': len(stats),
                **{k: sum(v.get(k, 0) for v in stats) for k in (BAT if role == 'hitting' else PITCH)},
            }
    if not out:
        raise ValueError('no MLB response')
    if set(ids) - set(out):
        print('Unresolved', y, sorted(set(ids) - set(out)))
    return out


def mlb(path):
    def year(y):
        try:
            pub = saved(path / f'index/{y}.gz', lambda: mlb_year(y))
            ids = sorted(pub)
            boxes = {}
            for i in range(0, len(ids), 150):
                batch = ids[i : i + 150]
                boxes.update(saved(path / f'log/{y}-{i}.gz', lambda: mlb_boxes(y, batch)))
            print(
                y,
                len(pub),
                sum(
                    any(boxes[p].get(role, {}).get('games', 0) < v['games'] for role, v in pub[p].items())
                    for p in pub
                    if p in boxes
                ),
                flush=True,
            )
        except Exception as e:
            print(y, repr(e)[:205], flush=True)

    with cf.ThreadPoolExecutor(4) as pool:
        list(pool.map(year, range(NOW, 1900, -1)))


def nhl_rows(y, role, boxes):
    # With isGame + isAggregate the service groups individual performances
    # by player. Without them it serves the season table (including trades).
    mode = str(boxes).lower()
    sort = urllib.parse.quote('[{"property":"playerId","direction":"ASC"}]')
    url = (
        f'https://api.nhle.com/stats/rest/en/{role}/summary?isAggregate={mode}&isGame={mode}&sort={sort}'
        f'&limit=100&factCayenneExp=gamesPlayed%3E=1&cayenneExp=gameTypeId=2%20and%20seasonId%3C={y - 1}{y}%20and%20seasonId%3E={y - 1}{y}'
    )
    rows = {}
    fields = (
        (
            'gamesPlayed',
            'goals',
            'assists',
            'points',
            'penaltyMinutes',
            'plusMinus',
            'ppGoals',
            'ppPoints',
            'gameWinningGoals',
            'shPoints',
            'shots',
        )
        if role == 'skater'
        else ('gamesPlayed', 'wins', 'saves', 'shotsAgainst', 'goalsAgainst', 'shutouts')
    )
    while True:
        d = espn.get(url + f'&start={len(rows)}')
        n = len(rows)
        for entry in d['data']:
            rows[str(entry['playerId'])] = {
                (k if k != 'gamesPlayed' else 'games'): entry[k] for k in fields if entry.get(k) is not None
            }
        if len(rows) == d['total']:
            return rows
        if len(rows) == n:
            raise ValueError('incomplete page')


def nhl(path):
    def year(item):
        y, role = item
        try:
            pub = saved(path / f'index/{y}-{role}.gz', lambda: nhl_rows(y, role, False))
            games = saved(path / f'log/{y}-{role}.gz', lambda: nhl_rows(y, role, True))
            print(
                y,
                role,
                len(pub),
                len(games),
                sum(games.get(k, {}).get('games', 0) < pub[k]['games'] for k in pub),
                flush=True,
            )
        except Exception as e:
            print(y, role, str(e)[:140], flush=True)

    with cf.ThreadPoolExecutor(4) as pool:
        list(pool.map(year, [(y, role) for y in range(NOW + 1, 1917, -1) if y != 2005 for role in ('skater', 'goalie')]))


def load(file):
    return json.loads(gzip.decompress(file.read_bytes()))


def norm(name):
    return re.sub('[^a-z]', '', unicodedata.normalize('NFD', name.lower()))


def linked(path):
    # Resolve stable IDs across years. Verify name changes using a unique
    # line within the year, never a surname alone.
    seasons = {}
    links = collections.defaultdict(set)
    for file in sorted((path / 'bref').glob('*.gz')):
        y = file.stem
        ref = {}
        for rid, name, team, stats in load(file):
            if rid not in ref or team == 'TOT':
                ref[rid] = (name, stats)
        people = load(path / 'index' / file.name)
        seasons[y] = ref, people
        for rid, (name, v) in ref.items():
            ids = [pid for pid, (n, *_) in people.items() if norm(name) == norm(n)]
            if len(ids) != 1:
                ids = [
                    pid
                    for pid, (n, g, p, a) in people.items()
                    if v['games'] == g and v['points'] == p and v['assists'] == a and p >= 10
                ]
            if len(ids) == 1:
                links[rid].add(ids[0])
    chosen = {rid: next(iter(ids)) for rid, ids in links.items() if len(ids) == 1}
    # ESPN has reused an ID for two athletes (Kostic/Staley) and split
    # some traded players and married names across IDs. Drop conflicts.
    chosen.pop('staleda01w', None)
    chosen.update(
        clarkma01w='5212123',
        hamblan01w='2127052',
        sobrale01w='5212065',
        burgehe02w='5212117',
        howarje01w='217',
        langeme01w='253',
        klimezu01w='5212083',
        kingbsu01w='649',
        vodopna01w='647',
        vilipda01w='410',
        berezva01w='824',
        wojtaju01w='1099',
        onyiaug01w='4433744',
        willita02w='44',
        teilaza01w='676',
    )
    roster = {}
    for y, (ref, people) in seasons.items():
        for rid, (name, v) in ref.items():
            pid = chosen.get(rid)
            if not pid:
                print('unresolved', rid, name, y, v['games'], v['points'], links[rid])
                continue
            if y in roster.get(pid, {}):
                raise ValueError(f'Duplicate player {pid} in {y}')
            roster.setdefault(pid, {})[y] = v
    return roster


def build(path):
    data = linked(path.parent / 'wnba')
    print(len(data), sum(len(v) for v in data.values()))
    out = Path(__file__).with_name('sports_wnba.json.gz')
    out.write_bytes(gzip.compress(json.dumps(data, sort_keys=True, separators=(',', ':')).encode(), mtime=0))


def report(path):
    root = path.parent
    report = collections.Counter()

    def check(s, y, pid, v, b):
        fields = set(v) - {'games', 'minutes'}
        diff = ','.join(sorted(k for k in fields if b.get(k) != v[k]))
        status = (
            'short'
            if b.get('games', 0) < v['games']
            else 'extra'
            if b['games'] > v['games']
            else 'different'
            if diff
            else 'match'
        )
        report[s, status] += 1
        writer.writerow([s, y, pid, v['games'], b.get('games', 0), status, diff])
        return status

    with (root / 'audit.csv').open('w') as f:
        writer = csv.writer(f)
        writer.writerow(('sport', 'season', 'id', 'published', 'logged', 'status', 'differentFields'))
        wb = load(Path(__file__).with_name('sports_wnba.json.gz'))
        for file in sorted((root / 'wnba/log').glob('*.gz')):
            games = load(file)
            for pid, years in wb.items():
                if file.stem in years:
                    if pid not in games and int(file.stem) >= sports.START['wnba']:
                        rows = wnba_game((pid, int(file.stem)))
                        games[pid] = {k: sum(g['v'].get(k, 0) for g in rows) for k in WB} | {'games': len(rows)}
                    check('wnba', file.stem, pid, years[file.stem], games.get(pid, {}))
        for file in sorted((root / 'nhl/index').glob('*.gz')):
            games = load(root / 'nhl/log' / file.name)
            for pid, row in load(file).items():
                check('nhl', file.stem[:4], pid, row, games.get(pid, {}))
        for file in sorted((root / 'mlb/index').glob('*.gz')):
            y = file.stem
            games = {pid: v for part in (root / 'mlb/log').glob(y + '-*.gz') for pid, v in load(part).items()}
            for pid, roles in load(file).items():
                if pid not in games:
                    report['mlb', 'unresolved'] += 1
                    continue
                states = [check('mlb-' + r, y, pid, v, games[pid].get(r, {})) for r, v in roles.items()]
                report['mlb', min(states, key=['short', 'extra', 'different', 'match'].index)] += 1
    for s in sorted(set(s for s, _ in report)):
        counts = {k: report[s, k] for k in ('match', 'short', 'extra', 'different', 'unresolved')}
        print(s, sum(counts.values()), counts)


if __name__ == '__main__':
    task, folder = sys.argv[1:]
    {'wnba': wnba, 'archive': archive, 'mlb': mlb, 'nhl': nhl, 'build': build, 'report': report}[task](
        Path(folder) / ('wnba' if task == 'archive' else task)
    )
