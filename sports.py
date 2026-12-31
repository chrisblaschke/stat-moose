"""Non-NBA game logs. Keep counting stats, not the source's running averages."""
import datetime as dt
import hashlib
import logging
import re
import unicodedata
import urllib.parse
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

import engine
import espn
import fast
import sports_totals

router = APIRouter(prefix='/api/sports')
log = logging.getLogger(__name__)
PATH = {'nfl': 'football/nfl', 'cfb': 'football/college-football', 'nba': 'basketball/nba',
        'wnba': 'basketball/wnba', 'ncaam': 'basketball/mens-college-basketball',
        'ncaaw': 'basketball/womens-college-basketball', 'soccer': 'soccer/all'}
START = {'nfl': 1993, 'cfb': 2004, 'ncaam': 2005, 'ncaaw': 2010, 'wnba': 2003,
         'nhl': 1918, 'mlb': 1901, 'soccer': 2001}
MLB = 'https://statsapi.mlb.com/api/v1/people'
NHL = 'https://api-web.nhle.com/v1/player'
SOCCER = 'https://sports.core.api.espn.com/v2/sports/soccer'
WNBA = 'https://site.api.espn.com/apis/site/v2/sports/basketball/wnba'


def cache(key, make, ttl=1800):
    return espn.cached('sports/' + key + '.gz', ttl, make, stale=3600 if ttl else 0)


def fetch(url):
    return espn.get(url, tries=2)


def bio(sport, pid):
    def make():
        if sport == 'mlb':
            p = fetch(f'{MLB}/{pid}?hydrate=currentTeam,stats(group=[hitting,pitching],type=[yearByYear])')['people'][0]
            years, roles = set(), []
            pos = p['primaryPosition']['abbreviation']
            for group in p.get('stats', []):
                splits = group['splits']
                years.update(int(x['season']) for x in splits)
                # Don't match position players who pitched in a blowout, or starters
                # with a handful of pre-DH at-bats, against two-way players by accident.
                if group['group']['displayName'] == 'hitting':
                    if pos != 'P' or any(x['stat'].get('plateAppearances', 0) >= 100 for x in splits):
                        roles.append('hitting')
                elif pos in ('P', 'TWP') or any(x['stat'].get('gamesStarted', 0) for x in splits):
                    roles.append('pitching')
            return dict(name=p['fullName'], last=p['lastName'], pos=pos, team=p.get('currentTeam', {}).get('name'),
                        years=sorted(years), roles=roles, img=f'https://img.mlbstatic.com/mlb-photos/image/upload/w_120,q_auto/v1/people/{pid}/headshot/67/current')
        if sport == 'nhl':
            p = fetch(f'{NHL}/{pid}/landing')
            rows = [r for r in p['seasonTotals'] if r['leagueAbbrev'] == 'NHL' and r['gameTypeId'] in (2, 3)]
            last = p['lastName']['default']
            return dict(name=p['firstName']['default']+' '+last, last=last, pos=p['position'], img=p.get('headshot'),
                        team=rows[-1]['teamName']['default'] if rows else '', years=sorted({r['season'] % 10000 for r in rows}),
                        played=[[r['season'] % 10000, r['gameTypeId']] for r in rows])
        p = fetch(f'{espn.WEB}/sports/{PATH[sport]}/athletes/{pid}')['athlete']
        return dict(name=p['displayName'], last=p.get('lastName') or p['displayName'], pos=(p.get('position') or {}).get('abbreviation'),
                    team=(p.get('team') or {}).get('displayName'), img=(p.get('headshot') or {}).get('href'),
                    college=(p.get('collegeAthlete') or {}).get('id'), school=(p.get('collegeTeam') or {}).get('displayName'), debut=p.get('debutYear'))
    return cache(f'profile/{sport}/{pid}', make, 21600)


def search_source(source, q):
    term = urllib.parse.quote(q, safe='')
    def make():
        if source in ('mlb', 'mlb_retired'):
            filters = '&active=false&limit=100' if source == 'mlb_retired' else ''
            hits = espn.get(f'{MLB}/search?names={term}&hydrate=currentTeam{filters}', tries=1)['people']
            return [dict(sport='mlb', id=str(p['id']), name=p['fullName'], team=p.get('currentTeam', {}).get('name'))
                    for p in hits if p.get('mlbDebutDate')][:10]
        if source == 'nhl':
            hits = espn.get(f'https://search.d3.nhle.com/api/v1/search/player?culture=en-us&limit=10&q={term}', tries=1)
            def plain(s):
                return unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode().casefold()
            return [dict(sport=source, id=p['playerId'], name=p['name'], team=p.get('lastTeamAbbrev'))
                    for p in hits if p.get('lastSeasonId') and all(t in plain(p['name']) for t in plain(q).split())]
        d = espn.get(f'https://site.web.api.espn.com/apis/search/v2?query={term}&type=player&limit=50', tries=1)
        out = []
        for group in d.get('results', []):
            for p in group.get('contents', []):
                uid, _, pid = p.get('uid', '').partition('~a:')
                sport = {'s:20~l:28': 'nfl', 's:20~l:23': 'cfb', 's:40~l:46': 'nba', 's:40~l:59': 'wnba',
                         's:40~l:41': 'ncaam', 's:40~l:54': 'ncaaw', 's:600': 'soccer'}.get(uid)
                if sport and pid.isdigit():
                    out.append(dict(sport=sport, id=pid, name=p['displayName'], team=p.get('subtitle')))
        return out[:25]
    try:
        return cache(f'search/{source}/{hashlib.sha256(q.encode()).hexdigest()}', make, 43200)
    except Exception:
        log.warning('Player search unavailable: %s', source)
        return []


def college(p):
    # ESPN search folds a college career into the pro result. Older IDs differ.
    try:
        b = bio(p['sport'], p['id'])
        if b['college']:
            sport = {'nba': 'ncaam', 'wnba': 'ncaaw', 'nfl': 'cfb'}[p['sport']]
            return dict(sport=sport, id=b['college'], name=p['name'], team=b['school'])
    except Exception:
        return None


@router.get('/search')
def search(q: str = Query(min_length=2, max_length=60)):
    q = q.strip()
    if len(q) < 2:
        return []
    groups = espn.many(search_source, [(src, q) for src in ('espn', 'mlb', 'nhl')])
    hits = sum(groups, [])
    pros = [p for p in hits if p['sport'] in ('nba', 'wnba', 'nfl')][:4]
    hits.extend(filter(None, espn.many(college, [(p,) for p in pros])))
    def rank(p):
        name = p['name'].casefold()
        return (q.casefold() != name, q.casefold() not in name.split(), q.casefold() not in name)
    return sorted({(p['sport'], p['id']): p for p in hits}.values(), key=rank)


def seasons(sport, pid, b):
    if 'years' in b:
        return b['years']
    if sport == 'soccer':
        # /gamelog?season=... can silently return a different competition or
        # only the current club. Index domestic leagues across all clubs instead.
        leagues = {}
        for e in fetch(f'{SOCCER}/athletes/{pid}/statisticslog')['entries']:
            m = re.search(r'/leagues/([a-z]{3}\.\d+|usa\.nwsl|eng\.w\.1)/seasons/(\d{4})\?', e['season']['$ref'])
            if m:
                leagues.setdefault(m[2], []).append(m[1])
        return leagues
    x = fetch(f'{espn.WEB}/sports/{PATH[sport]}/athletes/{pid}/gamelog')
    return sorted({int(o['value']) for f in x.get('filters', []) if f['name'] == 'season' for o in f.get('options', [])})


def mlb(pid, year, ty):
    kinds = 'R' if ty == 2 else 'F,D,L,W'
    x = fetch(f'{MLB}/{pid}/stats?stats=gameLog&group=hitting,pitching&season={year}&gameType={kinds}')
    games = []
    for group in x['stats']:
        role = group['group']['displayName']
        for e in group['splits']:
            stat = e['stat']
            if role == 'pitching' and not stat.get('gamesPitched', stat.get('gamesPlayed')):
                continue
            v = {k: stat[k] for k in ('runs','hits','doubles','triples','homeRuns','strikeOuts','baseOnBalls','hitByPitch',
                 'atBats','stolenBases','caughtStealing','plateAppearances','totalBases','rbi','sacFlies','outs','earnedRuns',
                 'wins','losses','saves','blownSaves','holds','battersFaced','gamesStarted') if k in stat}
            games.append(dict(id=str(e['game']['gamePk']), d=e['date'], order=e['game'].get('gameNumber', 1), tm=e['team']['name'],
                              opp=e['opponent']['name'], h=e['isHome'], result=('W' if e['isWin'] else 'L') if 'isWin' in e else None, role=role, v=v))
    return games


def nhl(pid, year, ty):
    x = fetch(f'{NHL}/{pid}/game-log/{year-1}{year}/{ty}')
    games = []
    for e in x['gameLog']:
        v = {k: e[k] for k in ('goals','assists','points','plusMinus','powerPlayGoals','powerPlayPoints','gameWinningGoals',
             'shots','shorthandedPoints','pim','gamesStarted','shotsAgainst','goalsAgainst','shutouts') if k in e}
        if e.get('toi'):
            m, s = map(int, e['toi'].split(':'))
            v['minutes'] = m+s/60
        if 'goalsAgainst' in v:
            v['wins'] = int(e.get('decision') == 'W')
            # Not every goal against is a shot on goal (e.g. an own goal).
            # Recover the integer save count, never average the percentages.
            if 'shotsAgainst' in v and e.get('savePctg') is not None:
                v['saves'] = round(v['shotsAgainst'] * e['savePctg'])
            elif v.get('shotsAgainst') == 0:
                v['saves'] = 0
        games.append(dict(id=str(e['gameId']), d=e['gameDate'], tm=e['teamAbbrev'], opp=e['opponentAbbrev'], h=e['homeRoadFlag']=='H', v=v))
    return games


def local_date(date, zone='America/New_York'):
    return dt.datetime.fromisoformat(date).astimezone(ZoneInfo(zone)).date().isoformat()


def soccer_match(pid, league, eid, tid):
    root = f'{SOCCER}/leagues/{league}/events/{eid}'
    def make():
        x = fetch(f'{root}/competitions/{eid}/competitors/{tid}/roster/{pid}/statistics/0')
        stats = {s['name']: s['value'] for c in x['splits']['categories'] for s in c['stats']}
        if not (stats.get('appearances') or stats.get('totalGoals') or stats.get('goalAssists')):
            return None
        e = fetch(root)
        h = next(t['homeAway'] == 'home' for t in e['competitions'][0]['competitors'] if t['id'] == tid)
        teams = re.split(' @ | v | vs. ', e['shortName'])
        v = {k: stats[k] for k in ('totalGoals','goalAssists','totalShots','shotsOnTarget','minutes','foulsCommitted',
             'foulsSuffered','yellowCards','redCards','saves','goalsConceded','cleanSheet','penaltyKickGoals') if k in stats}
        if league == 'usa.1' and 'goalAssists' in v:
            v['goalAssists'] += stats.get('secondAssists', 0)  # MLS credits secondary assists
        if v.get('minutes', 0) <= 0:
            v.pop('minutes', None)
        # MLS uses type 1 for league play and separate types for the knockout rounds.
        playoff = league in ('usa.1','usa.nwsl') and '/types/1?' not in e['seasonType']['$ref']
        return dict(id=eid, d=local_date(e['date'], 'America/New_York' if league.startswith('usa.') else 'UTC'),
                    tm=teams[h], opp=teams[not h], h=h, ty=3 if playoff else 2, v=v, league=league,
                    result=next((r for k, r in [('wins','W'),('losses','L'),('draws','D')] if stats.get(k)), None))
    return cache(f'match2/{pid}/{eid}', make, 86400*30)


def soccer(pid, year, leagues):
    games = []
    for league in set(leagues):
        x = fetch(f'{SOCCER}/leagues/{league}/seasons/{year}/athletes/{pid}/eventlog?limit=100')
        for e in x.get('events', {}).get('items', []):
            if e.get('played') and 'statistics' in e:
                eid = re.search(r'/events/(\d+)', e['event']['$ref'])[1]
                games.append((pid, league, eid, e['teamId']))
    rows = list(filter(None, espn.many(soccer_match, games, workers=8)))
    # Early feeds sometimes report goals but no shots or time played at all.
    if rows and any(g['v'].get('totalGoals', 0) > g['v'].get('totalShots', 0) for g in rows):
        for g in rows:
            g['v'] = {k: v for k, v in g['v'].items() if k == 'totalGoals' or v and k != 'minutes'}
    return rows


BALL = {'MIN':'minutes', 'PTS':'points', 'REB':'rebounds', 'AST':'assists', 'STL':'steals',
        'BLK':'blocks', 'TO':'turnovers', 'PF':'fouls', 'FG':'fg', '3PT':'three', 'FT':'ft'}


def counts(names, values, basket=False):
    v = {}
    for k, val in zip(names, values):
        key = BALL.get(k) if basket else k
        if not key or not val or val == '-':
            continue
        if basket and key in ('fg','three','ft') and '-' in val:
            v[key], v[key+'a'] = map(int, val.split('-'))
        elif key in ('fieldGoalsMade-fieldGoalAttempts', 'extraPointsMade-extraPointAttempts') and '-' in val:
            v.update(zip(key.split('-'), map(int, val.split('-'))))
        elif re.fullmatch(r'[+-]?\d+(\.\d+)?', val):
            v[key] = float(val)
    if basket and not v.get('minutes'):
        v.pop('minutes', None)  # older NCAA sheets print zero even for starters
    return v


def college_box(pid, eid):
    # Some older college rosters have no position. ESPN lists the events, but
    # doesn't choose which columns to return. Recover them from the box score.
    def make():
        x = fetch(f'https://site.api.espn.com/apis/site/v2/sports/football/college-football/summary?event={eid}')
        v = {}
        for team in x['boxscore'].get('players', []):
            for group in team['statistics']:
                for player in group.get('athletes', []):
                    if player['athlete']['id'] == pid:
                        for key, val in zip(group['keys'], player['stats']):
                            v.update(counts(key.split('/'), val.split('/')))
        return x['header']['season']['type'], v
    return cache(f'collegebox/{pid}/{eid}', make, None)


def fill_cfb(pid, year, out):
    """Transfers can have just one or two games in their former school's
    log. Check season totals and recover missing games from its schedule."""
    data = cache(f'cfb-stats/{pid}', lambda: fetch(f'{espn.WEB}/sports/{PATH["cfb"]}/athletes/{pid}/stats'), 21600)
    totals = {}
    for c in data.get('categories', []):
        for line in c.get('statistics', []):
            if line['season']['year'] != year or not line.get('teamId'):
                continue
            for key, val in zip(c['names'], line['stats']):
                if key in ('passingAttempts','rushingAttempts','receptions') and val.replace(',', '').isdigit():
                    totals.setdefault(line['teamId'], {})[key] = int(val.replace(',', ''))
    for team_id, expected in totals.items():
        def missing():
            return any(n > sum(g['v'].get(k,0) for g in out if g['teamId']==team_id) for k,n in expected.items())
        if not missing():
            continue
        have = {g['id'] for g in out}
        pending = {}
        for ty in (2,3):
            x = fetch(f'https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams/{team_id}/schedule?season={year}&seasontype={ty}')
            for e in x.get('events', []):
                c = e['competitions'][0]
                if e['id'] not in have and c['status']['type']['completed'] and e.get('season',{}).get('year',year)==year:
                    pending[e['id']] = e
        for eid, (ty, v) in zip(pending, espn.many(college_box, [(pid,e)for e in pending], workers=4)):
            if not v:
                continue
            e = pending[eid]
            me, opp = sorted(e['competitions'][0]['competitors'], key=lambda t:t['team']['id']!=team_id)
            out.append(dict(id=eid, d=local_date(e['date']), tm=me['team']['abbreviation'], opp=opp['team']['abbreviation'],
                            h=me['homeAway']=='home', ty=ty, v=v, result='W' if me.get('winner') else 'L',
                            teamId=team_id, oppId=opp['team']['id']))
        if missing():
            for g in out:
                g['partial']=True


def espn_games(sport, pid, year):
    x = fetch(f'{espn.WEB}/sports/{PATH[sport]}/athletes/{pid}/gamelog?season={year}')
    basket = sport not in ('cfb', 'nfl')
    rows = {}
    for s in x.get('seasonTypes', []):
        name = s['displayName'].lower()
        if 'preseason' in name or 'season' not in name:
            continue
        ty = 3 if 'postseason' in name else 2
        for c in s['categories']:
            for e in c.get('events', []):
                rows[e['eventId']] = ty, counts(x['labels' if basket else 'names'], e['stats'], basket)
    if sport == 'cfb' and not rows:
        ids = list(x.get('events', {}))
        rows.update(zip(ids, espn.many(college_box, [(pid, eid) for eid in ids], workers=4)))
        # The box lists only players with a pass, carry or catch. A QB who
        # only ran is absent from the passing table, not missing from the game.
        if any('passingAttempts' in v for _, v in rows.values()):
            for _, v in rows.values():
                if 'rushingAttempts' in v and 'passingAttempts' not in v:
                    v.update(completions=0, passingAttempts=0, passingYards=0, passingTouchdowns=0, interceptions=0)
    out = []
    for eid, (ty, v) in rows.items():
        e = x['events'][eid]
        team, opp = e['team'], e['opponent']
        if not v or team.get('isAllStar') or opp.get('isAllStar') or re.search(r'all.star|pro bowl|cup (championship|final)', e.get('eventNote',''), re.I):
            continue
        if sport == 'nfl' and v.get('receivingTargets', 0) < v.get('receptions', 0):
            v.pop('receivingTargets', None)
        out.append(dict(id=eid, d=local_date(e['gameDate']), tm=team.get('abbreviation') or team['id'],
                        opp=opp.get('abbreviation') or opp.get('displayName'), h=e['atVs'] != '@', ty=ty, v=v,
                        result=e.get('gameResult'), event=e.get('eventNote'), teamId=team['id'], oppId=opp['id']))
    if sport == 'cfb':
        # Never save a failed reconciliation as a completed season (including
        # empty logs, where no row could carry a warning). The caller retries.
        fill_cfb(pid, year, out)
    return out


def wnba_ts(year):
    """Season-wide true shooting, weighted by attempts, from WNBA team totals."""
    def make():
        x = fetch(f'https://site.api.espn.com/apis/v2/sports/basketball/wnba/standings?season={year}')
        teams = {e['team']['id'] for c in x['children'] for e in c['standings']['entries']}
        def totals(t):
            x = fetch(f'{WNBA}/teams/{t}/statistics?season={year}')
            return {s['name']:s['value'] for c in x['results']['stats']['categories'] for s in c['stats']}
        data = espn.many(totals, [(t,) for t in teams], workers=5)
        total = lambda k: sum(t[k] for t in data)
        return total('points') / (2 * (total('fieldGoalsAttempted') + .44 * total('freeThrowsAttempted')))
    return cache(f'wnba/ts/{year}', make, 21600)


def replay(pid, eid):
    def make():
        g = espn.compact(fetch(f'{WNBA}/summary?event={eid}'), quarter=600)
        if not g['final'] or pid not in g['players'] or not any(e[0] == 'sub' for e in g['ev']):
            return None
        g['quarter'] = 600
        r = engine.replay(g)
        facts = engine.facts(g, r, pid)
        if abs(sum(s['sec'] for s in facts)/60 - g['players'][pid]['min']) > 2:
            return None
        def segment(parts):
            keys = ('fg','fga','three','threea','ft','fta','orb','drb','assists','steals','blocks','turnovers','fouls','points')
            v = dict(zip(keys, map(sum, zip(*(s['p'] for s in parts)))))
            v.update(rebounds=v['orb']+v['drb'], minutes=sum(s['sec'] for s in parts)/60,
                     possessions=sum(sum(s['on'][2]) for s in parts)/2, clutch=sum(s['c'][0] for s in parts),
                     assistedPoints=sum(s['a'][0] for s in parts))
            return v
        return segment(facts), segment(facts[:1])
    try:
        return cache(f'wnba/replay/{fast.VERSION}/{eid}/{pid}', make, None)
    except Exception:
        log.warning('WNBA replay unavailable: %s', eid)


def wnba(pid, games):
    averages = {}
    for year in {g['s'] for g in games}:
        try:
            averages[year] = wnba_ts(year)
        except Exception:
            log.warning('No WNBA season totals for %s', year)
    modern = [g for g in games if g['s'] >= 2006]
    for g, parts in zip(modern, espn.many(replay, [(pid, g['id']) for g in modern])):
        if parts:
            g['v'], g['normal'] = parts
    for g in games:
        for v in (g['v'], g.get('normal')):
            if v and g['s'] in averages:
                v['expected'] = averages[g['s']] * (v['fga'] + .44 * v['fta']) * 2


def season_rows(sport, pid, y, ty, info, b):
    def make():
        if sport == 'mlb':
            return mlb(pid, y, ty)
        if sport == 'nhl':
            return nhl(pid, y, ty) if [y, ty] in b['played'] else []
        if sport == 'soccer':
            return soccer(pid, y, info[str(y)])
        return espn_games(sport, pid, y)
    version = 4 if sport == 'cfb' else 2
    key = f'games{version}/{sport}/{pid}/{y}' + (f'-{ty}' if sport in ('mlb','nhl') else '')
    # Even a successful CFB lookup can disagree with a later box correction.
    old_ttl = 86400 if sport == 'cfb' else None
    games = cache(key, make, old_ttl if y < dt.date.today().year-1 else 1800)
    return [dict(g, s=y, ty=g.get('ty', ty)) for g in games if ty == 0 or g.get('ty', ty) == ty]


def gaps(sport, pid, games):
    """Flag incomplete ESPN years before slicing off the first N games."""
    def expected():
        x = fetch(f'{espn.WEB}/sports/{PATH[sport]}/athletes/{pid}/stats')
        for c in x.get('categories', []):
            if 'GP' in c['labels']:
                i = c['labels'].index('GP')
                return {str(r['season']['year']): int(r['stats'][i]) for r in c['statistics'] if r['stats'][i].isdigit()}
        return {}
    try:
        gp = cache(f'appearances/{sport}/{pid}', expected, 21600)
    except Exception:
        return []
    observed = {}
    for g in games:
        if g['ty'] == 2 or sport in ('ncaam', 'ncaaw'):
            observed[g['s']] = observed.get(g['s'], 0) + 1
    return [f'{y}: {n} of {gp[str(y)]} games in the log.' for y, n in observed.items() if n < gp.get(str(y), 0)]


# Football and soccer season lines leave out or zero what nobody recorded, so there the games are safer.
PUBLISHED = ('wnba', 'mlb', 'nhl')


@router.get('/player')
def player(sport: str, pid: str, mode: str='first', n: int=0, season: int=0, ty: int=2, box: bool=False, league: str=''):
    if sport not in START or not re.fullmatch('[0-9]{1,10}', pid) or mode not in ('season','first','career') or ty not in (0,2,3) or not 0 <= n <= 5000:
        raise HTTPException(422, 'Check the player and season.')
    try:
        b = bio(sport, pid)
        info = cache(f'seasons/{sport}/{pid}', lambda: seasons(sport, pid, b), 21600)
        years = sorted(int(y) for y in info if int(y) >= START[sport]
                       and (not league or sport == 'soccer' and league in info[y]))
        logged_years = set(years)
        notes = []
        try:
            published = sports_totals.published(sport, pid, ty, b, league, years) if sport in PUBLISHED else {}
        except Exception:
            log.warning('Published totals unavailable: %s %s', sport, pid, exc_info=True)
            notes.append('Published totals unavailable. Counts use available games only.')
            published = {}
        # Include seasons which are absent from the box-score index entirely.
        years = sorted(logged_years.union(*(set(rows) for rows in published.values())))
        if not years:
            raise HTTPException(404, f'No game logs available for {b["name"]}. Try another player.')
        if mode == 'first' and not n:
            n = {'nfl': 17, 'cfb': 12, 'soccer': 20}.get(sport, 30)
        selected = [season if season in years else years[-1]] if mode == 'season' else years
        games = []
        start = min(logged_years or years)  # the game logs, not the published seasons
        if mode != 'season' and (any(int(y)<start for y in info) or min(b.get('debut') or start, years[0]) < start):
            notes.append(f'Coverage starts in {start}; earlier games are missing.')
        types = (2,3) if ty == 0 and sport in ('mlb','nhl') else (ty,)
        batch = 1 if mode == 'first' or sport == 'soccer' else 6
        checked = []
        for i in range(0, len(selected), batch):
            checked.extend(selected[i:i+batch])
            work = [(sport, pid, y, t, info, b) for y in selected[i:i+batch] if y in logged_years for t in types]
            for task, rows in zip(work, espn.many(season_rows, work, workers=6)):
                if not rows and task[3] == 2 and not published:
                    notes.append(f'No regular-season rows in {task[2]}.')
                games.extend(g for g in rows if not league or g.get('league') == league)
            if mode == 'first' and n and all(sum(g.get('role') == role for g in games) >= n for role in b.get('roles', [None])):
                break
        if (sport == 'nfl' and ty != 3) or (sport in ('ncaam','ncaaw') and ty == 0):
            notes.extend(gaps(sport, pid, games))
        coverage = sports_totals.coverage(published, games, checked)
        if mode == 'first':
            for part in coverage.values():
                part['prefix'] = n
        games.sort(key=lambda g: (g['d'], g.get('order',1), g['id']))
        if mode == 'first':
            selected = []
            for role in b.get('roles', [None]):
                selected.extend([g for g in games if g.get('role') == role][:n])
            games = selected
        if sport == 'wnba' and not box:
            wnba(pid, games)
        if any(g.get('partial') for g in games):
            notes.append('Some college game logs do not reconcile with published season totals.')
        return dict(bio=b, seasons=years, games=games, notes=notes, coverage=coverage)
    except HTTPException:
        raise
    except Exception:
        log.exception('Game logs unavailable: %s %s', sport, pid)
        raise HTTPException(502, 'Couldn’t load these game logs. Try a single season or another player.')
