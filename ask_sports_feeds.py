"""Published tables for non-NBA questions. Keep league, season and competition explicit."""

import datetime as dt
import functools
import hashlib
import re
import unicodedata
from zoneinfo import ZoneInfo

import espn
import sports
import ask_sports_words as words

CT = ZoneInfo('America/Chicago')
SITE = 'https://site.api.espn.com/apis/site/v2/sports/'
CORE = 'https://sports.core.api.espn.com/v2/sports/'
MLB = 'https://statsapi.mlb.com/api/v1/'
NHL = 'https://api-web.nhle.com/v1/'
PATHS = {**sports.PATH, 'mlb': 'baseball/mlb', 'nhl': 'hockey/nhl'}
LABELS = {
    'nfl': 'NFL',
    'mlb': 'MLB',
    'nhl': 'NHL',
    'wnba': 'WNBA',
    'cfb': 'College football',
    'ncaam': 'Men’s college basketball',
    'ncaaw': 'Women’s college basketball',
    'soccer': 'Domestic soccer',
}
CUPS = {
    'fifa.world': 'FIFA World Cup',
    'fifa.wwc': 'FIFA Women’s World Cup',
    'uefa.champions': 'UEFA Champions League',
    'uefa.europa': 'UEFA Europa League',
    'uefa.euro': 'UEFA Euro',
    'conmebol.america': 'Copa América',
}
LEAGUES = {
    **CUPS,
    'eng.1': 'Premier League',
    'esp.1': 'La Liga',
    'ger.1': 'Bundesliga',
    'ita.1': 'Serie A',
    'fra.1': 'Ligue 1',
    'usa.1': 'MLS',
    'usa.nwsl': 'NWSL',
    'eng.w.1': 'Women’s Super League',
    'ksa.1': 'Saudi Pro League',
}
COLLEGE = {'cfb', 'ncaam', 'ncaaw'}
BASKET = {'wnba', 'ncaam', 'ncaaw'}
SPLIT = {'nhl', 'ncaam', 'ncaaw'}
LIVE = {'next', 'last_game', 'game', 'record', 'schedule', 'scores', 'standings'}


class Cannot(ValueError):
    pass


def fold(s):
    s = unicodedata.normalize('NFKD', s.lower().replace('’', "'")).encode('ascii', 'ignore').decode()
    s = re.sub(r"'s\b", '', s.replace("men's", 'mens'))
    return ' '.join(re.sub(r"['?;!,\"]|\.(?!\d)", '', s).split())


def today():
    return dt.datetime.now(CT).date()


def current(s, league=None, d=None):
    d = d or today()
    if s in SPLIT:
        return d.year + (d.month >= 9)
    if s == 'soccer' and league not in ('usa.1', 'usa.nwsl', 'fifa.world', 'fifa.wwc', 'uefa.euro', 'conmebol.america'):
        return d.year - (d.month < 7)
    return d.year - (s in ('cfb', 'nfl') and d.month < 3)


def league_name(q):
    return LEAGUES.get(q.get('league'), LABELS[q['sport']])


def path(s, league=None):
    return 'soccer/' + league if league else PATHS[s]


def core(s, league=None):
    return CORE + path(s, league).replace('/', '/leagues/')


def get(url, ttl=3600):
    key = 'sports/questions/' + hashlib.sha256(url.encode()).hexdigest() + '.gz'
    return espn.cached(key, ttl, lambda: espn.get(url, tries=2))


def ref(o):
    u = o['$ref'].replace('http:', 'https:')
    if not u.startswith(CORE):
        raise Cannot('The league did not return an athlete record.')
    return get(u, 86400)


def tournament(league, pid, year):
    # An athlete's eventlog can include matches for former clubs in which
    # they didn't play. Never pool across competitions or infer a stage from
    # a round number: ESPN numbers the same round differently by edition.
    root = f'{sports.SOCCER}/leagues/{league}'
    edition = f'{root}/seasons/{year}'
    try:
        log = get(f'{edition}/athletes/{pid}/eventlog?limit=100')
        events = log['events']
        if events.get('pageCount', 1) > 1 or not log['$ref'].replace('http:', 'https:').startswith(edition + '/'):
            raise Cannot('No complete event list for that tournament edition.')
        by_match = {}
        for event in events['items']:
            if not event.get('played'):
                continue
            match = re.search(r'/events/(\d+)', event['event']['$ref'])
            if not match or not event.get('statistics'):
                raise Cannot('ESPN is missing an appearance in that edition.')
            by_match.setdefault(match[1], set()).add(event['teamId'])
        if not by_match:
            raise Cannot(f'No verified {year} {CUPS[league]} appearances for that player.')

        def load(eid, teams):
            if len(teams) > 1:
                # A transfer can list both clubs as played when they met.
                # The stats endpoint mirrors the player's values on both;
                # the actual lineup identifies the correct side.
                teams = [
                    tid
                    for tid in teams
                    if any(
                        str(row['playerId']) == pid
                        for row in get(f'{root}/events/{eid}/competitions/{eid}/competitors/{tid}/roster', 86400)['entries']
                    )
                ]
                if len(teams) != 1:
                    raise Cannot('Conflicting lineups for one tournament appearance.')
            (tid,) = teams
            event = get(f'{root}/events/{eid}', 86400)
            stage = event['seasonType']
            if not stage['$ref'].replace('http:', 'https:').startswith(edition + '/types/'):
                raise Cannot('The match belongs to a different tournament edition.')
            slug = ref(stage)['slug']
            g = sports.soccer_match(pid, league, eid, tid)
            if not g:
                # The event index marks some unused substitutes as played.
                # Exclude only when the match statistics explicitly say DNP.
                line = get(f'{root}/events/{eid}/competitions/{eid}/competitors/{tid}/roster/{pid}/statistics/0')
                if any(v['name'] == 'dnp' and v['value'] == 1 for c in line['splits']['categories'] for v in c['stats']):
                    return None
                raise Cannot('ESPN does not have a complete match log for that player.')
            return dict(g, s=year, stage='group' if slug == 'group-stage' else slug)

        games = sorted(filter(None, espn.many(load, list(by_match.items()), workers=6)), key=lambda g: g['d'])
    except Cannot:
        raise
    except Exception as e:
        raise Cannot(
            f'Could not verify {CUPS[league]} in {year}. Check the edition year or try a different tournament.'
        ) from e
    return dict(bio=sports.bio('soccer', pid), games=games, sport='soccer', year=year, mode='season', notes=[])


def athlete(row):
    return ref(row['athlete'])['displayName']


def fmt(v):
    return f'{v:,.0f}' if v == int(v) else f'{v:,.2f}'.rstrip('0').rstrip('.')


def table(cols, rows, title=''):
    return dict(cols=cols, rows=rows, title=title)


# Schedules, official standings and daily scoreboards.
@functools.lru_cache(maxsize=80)
def teams(s, league, day):
    x = get(SITE + path(s, league) + '/teams?limit=1000', 43200)
    entries = x['sports'][0]['leagues'][0]['teams']
    return [team_row(a['team']) for a in entries]


def team_row(t):
    keys = {
        fold(t[k]) for k in ('displayName', 'name', 'location', 'shortDisplayName', 'abbreviation', 'nickname') if t.get(k)
    }
    keys.update(k.removesuffix(' fc').removesuffix(' cf').removeprefix('fc ') for k in list(keys))
    return t['displayName'], t['id'], t.get('abbreviation'), keys


def team(s, league, name):
    if s == 'soccer' and not league:
        raise Cannot('Please name the soccer league so I can identify the opponent.')
    key = fold(name)
    if s == 'nhl' and key in ('arizona coyotes', 'coyotes'):
        # ESPN's current index contains Utah but no longer the Arizona club.
        return ('Arizona Coyotes', '24', 'ARI', {'coyotes', 'arizona coyotes'})
    pool = teams(s, league, today())
    matches = [t for t in pool if key in t[-1]]
    if not matches:
        import sports_teams

        matches = [row for row in sports_teams.teams().get(league or s, []) if key in row[-1]]
    if not matches and len(key) >= 4:
        matches = [t for t in pool if any(z.startswith(key + ' ') for z in t[-1])]
    if len(matches) != 1:
        raise Cannot(f'Please give the full {LEAGUES.get(league, LABELS[s])} team name instead of “{name}”.')
    return matches[0]


def home_league(name):
    """The domestic league a club plays in, so nobody has to say that Chelsea is in the Premier League."""
    found = []
    for lg in ('eng.1', 'esp.1', 'ger.1', 'ita.1', 'fra.1', 'usa.1', 'ksa.1', 'usa.nwsl'):
        try:
            team('soccer', lg, name)
            found.append(lg)
        except Cannot:
            pass
    if not found:
        raise Cannot(f'Please say which league {name} plays in.')
    return found[0]  # the MLS list also names clubs that only visited, so it comes late


def standings(q):
    s, league, y = q['sport'], q.get('league'), q['year']
    group, date = q.get('group'), q.get('date')
    rows, cols = [], ['Team', 'W', 'L']
    if s == 'nhl' and not group and (date or not q.get('team')):
        # ESPN orders by conference and omits the league-wide tiebreaker.
        # Use the NHL's own sequence on the requested or final playing date.
        season = next((r for r in get(NHL + 'standings-season', 3600)['seasons'] if r['id'] % 10000 == y), None)
        if not season:
            raise Cannot('No NHL standings for that season.')
        asof = date or season['standingsEnd']
        data = get(NHL + 'standings/' + asof, 300)['standings']
        extra = ['ties'] if season['tiesInUse'] else []
        if season['pointForOTlossInUse']:
            extra.append('otLosses')
        cols += [('T' if k == 'ties' else 'OTL') for k in extra] + ['Pts']
        rows = [
            [a['teamName']['default'], a['wins'], a['losses'], *[a[k] for k in extra], a['points']]
            for a in sorted(data, key=lambda r: r['leagueSequence'])
            if a['date'] == asof and a['seasonId'] == season['id']
        ]
    elif date and s == 'mlb':
        x = get(MLB + f'standings?leagueId=103,104&season={date[:4]}&date={date}', 300)
        for r in x['records']:
            for t in r['teamRecords']:
                rows.append([t['team']['name'], t['wins'], t['losses'], t['winningPercentage']])
        # The feed is grouped by division. Compare exact records, not the
        # rounded display percentages or the order of the divisions.
        rows.sort(key=lambda r: r[1] / (r[1] + r[2]) if r[1] + r[2] else -1, reverse=True)
        cols += ['Win %']
    elif date:
        raise Cannot('Day-by-day standings are available only for MLB and NHL.')
    else:
        url = 'https://site.api.espn.com/apis/v2/sports/' + path(s, league) + f'/standings?season={y}'
        if group and s in ('mlb', 'nfl'):
            url += '&level=3'
        # League-level WNBA seeds settle ties across conferences.
        overall = s == 'wnba' and not group
        if overall:
            url += '&level=1'
        x = get(url, 120)
        entries = []
        for conf in [x] if overall else x.get('children', []):
            for g in (conf.get('children') or [conf]) if group else [conf]:
                name = (
                    g['name']
                    .replace('American League', 'AL')
                    .replace('National League', 'NL')
                    .replace('Southeastern Conference', 'SEC')
                    .replace('Atlantic Coast Conference', 'ACC')
                )
                if group and not name.lower().startswith(group.lower()):
                    continue
                for t in g.get('standings', {}).get('entries', []):
                    if q.get('team') and t['team']['displayName'] != q['team']:
                        continue
                    # NCAA standings repeat names for home, road and ranked
                    # opponents. Use the explicit overall and conference lines.
                    stats = {}
                    for a in t['stats']:
                        stats.setdefault(a['name'], a.get('value'))
                        if a['name'] in ('overall', 'vs. Conf.') and s in COLLEGE:
                            nums = a['displayValue'].split('-')
                            if len(nums) >= 2 and all(v.isdigit() for v in nums[:2]):
                                w, l = map(int, nums[:2])
                                rate = w / (w + l) if w + l else 0
                                if a['name'] == 'overall':
                                    stats.update(wins=w, losses=l, winPercent=rate)
                                else:
                                    stats.update(conf=a['displayValue'], confPct=rate)
                    entries.append((t['team']['displayName'], stats))
        keys = ['wins', 'losses']
        if s == 'nhl':
            cols += ['OTL', 'Pts']
            keys += ['otLosses', 'points']
        elif s == 'soccer':
            cols = ['Team', 'W', 'D', 'L', 'Pts', 'GF', 'GA']
            keys = ['wins', 'ties', 'losses', 'points', 'pointsFor', 'pointsAgainst']
            if q.get('team') and league not in CUPS and (league != 'usa.1' or group):  # MLS ranks its conferences apart
                cols += ['Place']
                keys += ['rank']
        else:
            if s == 'nfl':
                cols += ['T']
                keys += ['ties']
            cols += ['Win %']
            keys += ['winPercent']
        if league == 'usa.1':
            # ESPN returns MLS alphabetically within conferences, not in
            # Supporters’ Shield order. Compare points across conferences.
            entries.sort(
                key=lambda pair: tuple(pair[1].get(k) or 0 for k in ('points', 'wins', 'pointDifferential', 'pointsFor')),
                reverse=True,
            )
        elif s == 'soccer':
            entries.sort(key=lambda pair: pair[1].get('rank') or 999)
        elif s == 'wnba':
            entries.sort(key=lambda pair: (-(pair[1].get('winPercent') or 0), pair[1].get('playoffSeed') or 999))
        else:
            entries.sort(key=lambda pair: pair[1].get(keys[-1]) or 0, reverse=True)
        if s in COLLEGE and group:
            cols += ['Conf.']
            keys += ['conf']
            # Conference record comes first, then the provider's conference
            # seed, never the team's unrelated overall win percentage.
            entries.sort(key=lambda pair: (-(pair[1].get('confPct') or 0), pair[1].get('playoffSeed') or 999))
        for name, values in entries:
            rows.append(
                [name]
                + [
                    '–'
                    if values.get(k) is None
                    else f'{values[k]:.3f}'
                    if k == 'winPercent'
                    else values[k]
                    if k == 'conf'
                    else fmt(values[k])
                    for k in keys
                ]
            )
    if not rows:
        raise Cannot(f'{q["team"]} isn’t in the {league_name(q)} table for that season.' if q.get('team') and not date else 'No standings were published for that competition and date.')
    if date and group:
        raise Cannot('A division filter isn’t available for past dates.')
    if date and q.get('team'):
        rows = [r for r in rows if r[0] in q['team']]
        if len(rows) != 1:
            raise Cannot('No matching team for those standings.')
    when = 'as of ' + words.day(date) if date else 'in ' + words.season(q, y)
    top = dict(zip(cols, rows[0]))
    record = words.record(
        top['W'], top['L'], top.get('D', top.get('OTL', top.get('T'))), s if 'OTL' in top or s != 'nhl' else None
    )
    if 'OTL' in top and 'T' in top:
        record += f', plus {top["T"]} ties'
    if 'Pts' in top:
        record += f' for {top["Pts"]} points'
    more = f' It has scored {top["GF"]} goals and conceded {top["GA"]}.' if q.get('team') and str(top.get('GF', '–')) != '–' else ''
    if str(top.get('Place', '–')) != '–':
        more = f' Place in the table: {top["Place"]}.' + more
    league = group or league_name(q)
    name = rows[0][0]
    sentence = (
        f'{name} had {record} in {league} {when}.{more}'
        if q.get('team')
        else f'{name} topped the {league} standings {when} with {record}.'
    )
    return sentence, [table(cols, rows, 'Standings' if not q.get('team') else 'Record')]


def game(e):
    c = e['competitions'][0]
    if len(c.get('competitors', [])) != 2:
        return None
    t = dt.datetime.fromisoformat(e['date']).astimezone(CT)
    away, home = sorted(c['competitors'], key=lambda a: a['homeAway'] == 'home')
    status = c['status']['type']

    def side(a):
        v = a.get('score')
        score = v.get('displayValue') if isinstance(v, dict) else v
        label = a['team']['displayName']
        return label + (f' {score}' if score is not None and status['state'] != 'pre' else '')

    label = status.get('description', '')
    if status['state'] == 'pre' and e.get('timeValid', c.get('timeValid', True)) and label == 'Scheduled':
        label = t.strftime('%-I:%M %p CT')
    return (t, status['state'], [str(t.date()), side(away), side(home), label])


def live(q):
    s, league, y, kind = q['sport'], q.get('league'), q['year'], q['kind']
    if s == 'soccer' and not league:
        raise Cannot('Which domestic league? Try Premier League, MLS or La Liga.')
    if kind in ('record', 'standings'):
        return standings(q)
    root = SITE + path(s, league)
    events = {}

    def add(url):
        for e in get(url, 90).get('events', []):
            g = game(e)
            if g and (e.get('seasonType', {}).get('type') != 1 or s == 'soccer'):
                events[e['id']] = g

    if kind in ('scores', 'game'):
        date = dt.date.fromisoformat(q['date'])
        suffix = '&groups=50' if s in ('ncaam', 'ncaaw') else '&groups=80' if s == 'cfb' else ''
        for day in (date, date + dt.timedelta(days=1)):
            add(root + f'/scoreboard?dates={day:%Y%m%d}&limit=1000' + suffix)
        rows = [
            r
            for t, _, r in sorted(events.values())
            if t.date() == date and (not q.get('team') or any(a.startswith(q['team']) for a in r[1:3]))
        ]
        if not rows:
            return f'No {q.get("team") or league_name(q)} games were listed for {words.day(str(date))} (CT).', []
    else:
        _, tid, *_ = team(s, league, q['team'])

        def schedule(season):
            base = f'{root}/teams/{tid}/schedule?season={season}'
            add(base if s == 'soccer' else base + '&seasontype=2')
            if s == 'soccer':
                add(base + '&fixture=true')
            else:
                add(base + '&seasontype=3')

        def selected():
            return [
                r
                for t, state, r in sorted(events.values())
                if kind == 'schedule'
                or kind == 'last_game'
                and state == 'post'
                or kind == 'next'
                and state == 'pre'
                and t >= dt.datetime.now(CT)
            ]

        schedule(y)
        if not selected() and kind != 'schedule' and not q.get('explicit'):
            schedule(y + (1 if kind == 'next' else -1))
        rows = selected()
        if not rows:
            return (
                f'No {"upcoming" if kind == "next" else "matching"} {q["team"]} games were listed for {words.season(q, y)}.',
                [],
            )
        if kind == 'last_game':
            rows = rows[-1:]
        if kind == 'next':
            rows = rows[:1]
    d, a, b, status = rows[0]
    league = league_name(q)
    if kind == 'schedule':
        sentence = f'The {words.season(q, y)} {league} schedule for {q["team"]} lists {words.games(len(rows))}, starting with {a} at {b} on {words.day(d)} ({status}).'
    else:
        label = {'last_game': 'Last game', 'next': 'Next game', 'game': 'Game', 'scores': 'Scores'}[kind]
        if q.get('explicit'):
            league = words.season(q, y) + ' ' + league
        sentence = f'{label} in {league} on {words.day(d)}: {a} at {b} ({status}).'
        if len(rows) > 1:
            sentence += f' The table lists all {len(rows)} games.'
    return sentence, [table(['Date', 'Away', 'Home', 'Status'], rows, q.get('team') or league_name(q))]


# Ordered league feeds. Use the league's published scope, never a sample of
# previously searched players. ESPN's default season type is often postseason.
MLB_METRICS = {
    'avg': 'battingAverage',
    'ops': 'onBasePlusSlugging',
    'obp': 'onBasePercentage',
    'slg': 'sluggingPercentage',
    'rbi': 'runsBattedIn',
    'era': 'earnedRunAverage',
    'whip': 'walksAndHitsPerInningPitched',
    'baseOnBalls': 'walks',
    **{k: k for k in 'hits homeRuns strikeOuts doubles triples wins saves runs stolenBases'.split()},
}
FOOT = {
    'passing': 'passingYards passingTouchdowns completions passingAttempts completionPct QBRating',
    'rushing': 'rushingYards rushingTouchdowns rushingAttempts yardsPerRushAttempt',
    'receiving': 'receivingYards receivingTouchdowns receptions receivingTargets yardsPerReception',
    'defensive': 'totalTackles sacks soloTackles passesDefended',
}
BALL = {
    'points': ('offensive', 'Points'),
    'assists': ('offensive', 'Assists'),
    'rebounds': ('general', 'Rebounds'),
    'blocks': ('defensive', 'Blocks'),
    'steals': ('defensive', 'Steals'),
    'three': ('offensive', 'ThreePointFieldGoalsMade'),
}


def nhl_results(games):
    def season(tm, y):
        if not re.fullmatch('[A-Z]{2,4}', tm):
            raise Cannot('Unknown NHL team.')
        data = get(NHL + f'club-schedule-season/{tm}/{y - 1}{y}')
        return {
            str(g['id']): g['homeTeam']['score'] - g['awayTeam']['score']
            for g in data['games']
            if g['gameState'] in ('OFF', 'FINAL') and 'score' in g['homeTeam'] and 'score' in g['awayTeam']
        }

    lookup = {}
    for one in espn.many(season, {(g['tm'], g['s']) for g in games}, workers=4):
        lookup.update(one)
    for g in games:
        if g['id'] in lookup:
            margin = lookup[g['id']] * (1 if g['h'] else -1)
            g['result'] = 'W' if margin > 0 else 'L' if margin < 0 else 'T'


def ranked(rows, limit):
    """Assign competition ranks before trimming a list. Compare the raw
    metric, never rounded labels like 20.4 points per game."""
    result = []
    last = None
    for i, (value, *cells) in enumerate(rows, 1):
        if value is None:
            raise Cannot('The source is missing values needed to verify that rank.')
        if value != last:
            if i > limit:
                break
            rank = i
            last = value
        result.append([rank, *cells])
    return result


def season_table(q, metric, limit):
    s, y = q['sport'], q['year']
    if s in BASKET:
        if metric not in BALL:
            raise Cannot('No published ranking for that basketball stat.')
        cat, name = BALL[metric]
        per = q['basis'] == 'game'
        stat = 'avg' + name if per else name[0].lower() + name[1:]
    else:
        stat = {
            'rating': 'QBRating',
            'completion': 'completionPct',
            'ypc': 'yardsPerRushAttempt',
            'ypr': 'yardsPerReception',
        }.get(metric, metric)
        cat = next((k for k, v in FOOT.items() if stat in v.split()), None)
        if not cat:
            raise Cannot('No published football ranking for that stat.')
        if q['basis'] == 'game' and stat in ('passingYards', 'rushingYards', 'receivingYards'):
            stat += 'PerGame'
        elif q['basis'] == 'game':
            raise Cannot('That leaderboard doesn’t offer a per-game column.')
        per = False
    url = f'{espn.WEB}/sports/{PATHS[s]}/statistics/byathlete?season={y}&seasontype={q["ty"] or 2}&sort={cat}.{stat}:desc&limit=100'
    x = get(url)
    if x.get('requestedSeason', {}).get('year') != y:
        raise Cannot('ESPN has no rankings for that season.')
    names = next(c['names'] for c in x['categories'] if c['name'] == cat)
    if stat not in names and s == 'wnba' and q['ty'] == 2 and not per:
        # ESPN can sort on a season total that it only exposes as an
        # average. Never round that average back into an invented total.
        archive = sports.sports_totals.wnba_archive()
        totals = sorted(
            ((seasons[str(y)][metric], pid) for pid, seasons in archive.items() if metric in seasons.get(str(y), {})),
            reverse=True,
        )
        names_by_id = {a['athlete']['id']: a['athlete']['displayName'] for a in x['athletes']}
        entries = ranked(((v, pid, fmt(v)) for v, pid in totals), limit)
        result = [[rank, names_by_id.get(pid) or sports.bio(s, pid)['name'], value] for rank, pid, value in entries]
        return result, 'Basketball Reference regular-season totals.'
    if stat not in names:
        raise Cannot('No published ranking for that statistic.')
    index = names.index(stat)
    out = []
    for a in x['athletes']:
        cats = {c['name']: c for c in a['categories']}
        gp = cats['general']['values'][0]
        if not gp or per and gp < 10:
            continue
        v = cats[cat]['totals'][index]
        if v == '-' and s != 'cfb':
            continue
        out.append((a['athlete']['displayName'], v, a['athlete']['id'], cats[cat]['values'][index]))

    # College football returns the ordered players but sometimes blank values.
    def fill(name, v, pid, value):
        if v == '-':
            d = get(f'{espn.WEB}/sports/{PATHS[s]}/athletes/{pid}/stats')
            c = next(c for c in d['categories'] if c['name'] == cat)
            line = next(r for r in c['statistics'] if r['season']['year'] == y)
            v = line['stats'][c['names'].index(stat)]
            value = float(v.replace(',', ''))
        return [value, name, v]

    # Read past the requested boundary only as far as needed to settle ties.
    def values():
        for i in range(0, len(out), limit + 1):
            yield from espn.many(fill, out[i : i + limit + 1], workers=6)

    return ranked(values(), limit), ('ESPN season table; at least 10 games for averages.' if per else 'ESPN season table.')


def core_leaders(q, metric, limit):
    s, league, y = q['sport'], q.get('league'), q['year']
    career = q.get('career')
    if s == 'soccer' and not league:
        raise Cannot('Please specify a league, such as MLS or Premier League.')
    if career and s not in ('nfl', 'nhl'):
        raise Cannot('I don’t have an all-time table for that league. Try one season.')
    k = {
        'goalAssists': 'assists',
        'totalGoals': 'goals',
        'svp': 'savePct',
        'gaa': 'avgGoalsAgainst',
        'pim': 'penaltyMinutes',
        'scores': 'totalTouchdowns',
    }.get(metric, metric)
    u = core(s, league)
    if not career:
        u += f'/seasons/{y}/types/{1 if s == "soccer" else q["ty"]}'
    x = get(u + '/leaders?limit=100')
    if career and s == 'nhl':
        key = {'goals': 'G', 'assists': 'A', 'points': 'PTS', 'wins': 'W', 'shutouts': 'SO', 'pim': 'PIM'}.get(metric)
        match = lambda c: c['abbreviation'] == key
    elif career and k == 'receivingTouchdowns':
        # Total TDs are an upper bound on receiving TDs. Stop only after the
        # next unseen player cannot enter the requested top N.
        total = next(c['leaders'] for c in x['categories'] if c['name'] == 'totalTouchdowns')

        def receiving(r):
            cats = ref(r['statistics'])['splits']['categories']
            val = next((s['value'] for c in cats for s in c['stats'] if s['name'] == k), 0)
            return val, r

        top = []
        for i in range(0, len(total), 8):
            top.extend(espn.many(receiving, [(r,) for r in total[i : i + 8]]))
            top.sort(key=lambda pair: -pair[0])
            if len(top) >= limit and top[limit - 1][0] > total[min(i + 8, len(total) - 1)]['value']:
                rows = ranked(((v, r, fmt(v)) for v, r in top), limit)
                return [
                    [rank, athlete(r), value] for rank, r, value in rows
                ], 'ESPN career touchdown leaders, ranked by receiving touchdowns.'
        raise Cannot('The published list is too short to verify that rank.')
    else:
        match = lambda c: c['name'] == k
    entries = next((c['leaders'] for c in x['categories'] if match(c)), [])
    rows = ranked(((r['value'], r) for r in entries), limit)
    names = espn.many(athlete, [(r,) for _, r in rows], workers=8)
    return [
        [rank, name, fmt(r['value']) if s == 'soccer' else r['displayValue']] for name, (rank, r) in zip(names, rows)
    ], 'ESPN published leaders.'


class UnboundedRecord(Cannot):
    suggestion = 'Most home runs in a season'

    def __init__(self):
        super().__init__(
            'MLB’s all-time records can’t be limited by year directly, and its published list doesn’t cover this range. Try the all-time single-season record.'
        )


def dated_home_runs(url, q, n):
    # The API silently ignores startSeason. Its single-season list does
    # include years, so filter the ranked prefix locally, and require a
    # strictly lower value past the cutoff to prove we have every tie.
    leaders = get(url)['leagueLeaders'][0]['leaders']
    selected = []
    for entry in leaders:
        if selected and len(selected) >= n and int(entry['value']) < int(selected[-1]['value']):
            return selected
        if q.get('from_year', 0) <= int(entry['season']) <= q.get('to_year', 9999):
            rank = selected[-1]['rank'] if selected and entry['value'] == selected[-1]['value'] else len(selected) + 1
            selected.append(dict(entry, rank=rank))
    raise UnboundedRecord()


def leaders(q, label):
    s, k, y, n = q['sport'], q['m'][0], q['year'], q.get('rank') or q.get('limit', 10)
    if q.get('per') and s != 'mlb':
        raise Cannot('Single-season records are available for MLB only.')
    if q.get('career') and q['ty'] == 3:
        raise Cannot('No verified all-time playoff leaders for that filter.')
    if q['basis'] == 'game' and s not in BASKET | {'nfl', 'cfb'}:
        raise Cannot('No per-game leaderboard for that sport.')
    if s == 'mlb':
        if k not in MLB_METRICS or q['ty'] != 2:
            raise Cannot('Try a regular-season MLB leaderboard.')
        kind = 'career' if q.get('career') else 'statsSingleSeason' if q.get('per') else 'season'
        bounded = kind == 'statsSingleSeason' and k == 'homeRuns' and bool(q.keys() & {'from_year', 'to_year'})
        limit = 250 if bounded else n
        url = (
            MLB
            + f'stats/leaders?leaderCategories={MLB_METRICS[k]}&sportId=1&limit={limit}&statType={kind}&statGroup={q.get("role", "hitting")}'
        )
        if kind == 'season':
            url += f'&season={y}'
        if q.get('circuit'):
            league_id = 103 if q['circuit'] == 'AL' else 104
            url += f'&leagueId={league_id}'
        entries = (
            dated_home_runs(url, q, q.get('rank') or q.get('limit', 1))
            if bounded
            else get(url)['leagueLeaders'][0]['leaders']
        )
        if q.get('circuit') and any(e.get('league', {}).get('id') != league_id for e in entries):
            raise Cannot('MLB did not return the requested league.')
        rows = [
            [
                int(e['rank']),
                e['person']['fullName'] + (f' ({e["season"]})' if kind == 'statsSingleSeason' else ''),
                e['value'],
            ]
            for e in entries
            if int(e['rank']) <= n
        ]
        note = 'MLB official leaderboard and qualification rules.'
    elif not q.get('career') and s in BASKET | {'nfl', 'cfb'}:
        rows, note = season_table(q, k, n)
    else:
        rows, note = core_leaders(q, k, n)
    rank = q.get('rank', 1)
    if q.get('rank'):
        rows = [r for r in rows if r[0] == rank]
    if not rows:
        raise Cannot('That rank is unavailable or skipped because of a tie. Try asking for the top players.')
    return (
        words.leaderboard(q, q.get('circuit') or league_name(q), label, rows),
        [table(['Rank', 'Player', label], rows)],
        [note],
    )


AWARDS = {
    'nfl': {'mvp': 477, 'supermvp': 317, 'dpoy': 479, 'opoy': 478},
    'cfb': {'heisman': 9},
    'wnba': {'mvp': 237, 'roy': 247, 'dpoy': 238, 'finalsmvp': 257},
    'ncaam': {'wooden': 339, 'naismith': 340, 'ap': 337},
    'ncaaw': {'wooden': 359, 'naismith': 360, 'ap': 357},
    'nhl': {'hart': 112, 'mvp': 112, 'vezina': 107, 'norris': 108, 'calder': 105, 'ross': 110, 'smythe': 197},
}


def champion(s, year):
    """Require the named title game or a completed final series, never
    infer a champion from the last date in a schedule."""
    dates, pattern = {
        'nfl': ([f'{year + 1}02', f'{year + 1}01'], r'^Super Bowl '),
        'cfb': ([f'{year + 1}01'], r'Playoff National Championship|BCS National Championship'),
        'ncaam': ([f'{year}04'], r'Championship - National Championship'),
        'ncaaw': ([f'{year}04'], r'Championship - National Championship'),
        'wnba': ([f'{year}10', f'{year}09'], r'^WNBA Finals'),
        'mlb': ([f'{year}11', f'{year}10'], r'^World Series'),
        'nhl': ([f'{year}06', f'{year}07'], r'^Stanley Cup Final'),
    }[s]
    for date in dates:
        x = get(f'{SITE}{PATHS[s]}/scoreboard?dates={date}&limit=1000')
        for e in x.get('events', []):
            c = e['competitions'][0]
            if not c['status']['type']['completed'] or e['season']['year'] != year:
                continue
            if s in ('wnba', 'mlb', 'nhl') and not c.get('series', {}).get('completed'):
                continue
            note = next((a['headline'] for a in c.get('notes', []) if re.search(pattern, a.get('headline', ''), re.I)), None)
            if note:
                winner = next(t['team']['displayName'] for t in c['competitors'] if t.get('winner'))
                opponent = next(t['team']['displayName'] for t in c['competitors'] if not t.get('winner'))
                return [[year, note, winner, opponent]]
    return []


def awards(q, person):
    s, y, what = q['sport'], q.get('year'), q['award']
    pid, name = person or ('', '')
    rows = []
    if y and not pid and what == 'title' and s != 'soccer':
        rows = champion(s, y)
    elif s == 'mlb' and y and not pid and what in ('mvp', 'cy', 'roy'):
        for prefix in [q['circuit']] if q.get('circuit') else ('AL', 'NL'):
            x = get(MLB + f'awards/{prefix}{what.upper()}/recipients?season={y}')
            rows.extend([y, a['name'], a['player']['nameFirstLast']] for a in x['awards'] if int(a['season']) == y)
    elif s == 'nfl' and what == 'title' and pid:
        data = sports.player(s, pid, 'season' if y else 'career', season=y or 0, ty=3)
        if data['notes']:
            raise Cannot('Incomplete playoff logs: I can’t verify a title count.')
        rows = [
            [g['s'], 'Super Bowl', g['tm']]
            for g in data['games']
            if re.search(r'^super bowl\b', g.get('event') or '', re.I) and g['result'] == 'W'
        ]
    elif s == 'mlb' and pid:
        x = get(MLB + f'people/{pid}/awards', 86400)
        mapping = {'mvp': ['ALMVP', 'NLMVP'], 'title': ['WSCHAMP'], 'cy': ['ALCY', 'NLCY'], 'roy': ['ALROY', 'NLROY']}
        rows = [
            [int(a['season']), a['name'], name] for a in x['awards'] if what == 'all' or a['id'] in mapping.get(what, [])
        ]
    elif s == 'nhl' and pid:
        x = get(NHL + f'player/{pid}/landing', 86400)
        for a in x.get('awards', []):
            label = a['trophy']['default']
            if (
                what == 'all'
                or {'title': 'Stanley Cup', 'mvp': 'Hart', 'smythe': 'Smythe'}.get(what, what).lower() in label.lower()
            ):
                rows.extend([int(r['seasonId']) % 10000, label, name] for r in a['seasons'])
    elif pid:
        x = get(core(s) + f'/athletes/{pid}/awards?limit=200', 86400)
        refs = [r for r in x['items'] if what == 'all' or f'/awards/{AWARDS.get(s, {}).get(what)}?' in r['$ref']]
        for award in espn.many(ref, [(r,) for r in refs]):
            rows.append([int(re.search(r'/seasons/(\d+)', award['$ref'])[1]), award['name'], name])
    elif y and what in AWARDS.get(s, {}):
        x = get(core(s) + f'/seasons/{y}/awards/{AWARDS[s][what]}')
        rows = [[y, x['name'], athlete(r)] for r in x.get('winners', []) if 'athlete' in r]
    rows = sorted([r for r in rows if not y or r[0] == y], reverse=True)
    if not rows:
        raise Cannot('I couldn’t verify that award or title in the available records.')
    cols = ['Season', 'Award', 'Winner']
    if len(rows[0]) == 4:
        cols.append('Runner-up')
        return words.award(q, [row[:3] for row in rows], person).rstrip('.') + f', defeating {rows[0][3]}.', [
            table(cols, rows)
        ]
    return words.award(q, rows, person), [table(cols, rows)]
