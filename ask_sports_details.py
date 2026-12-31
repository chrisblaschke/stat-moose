"""Verified subsets of game logs and official split tables for Ask."""

import calendar
import espn
import ask_sports_feeds as feeds
from ask_sports_feeds import Cannot, table
import ask_sports_words as words

# One source of truth for stat phrases, labels and per-game computation.
SCRIMMAGE = ('rushingTouchdowns', 'receivingTouchdowns')
SCORED = SCRIMMAGE + (
    'kickReturnTouchdowns',
    'puntReturnTouchdowns',
    'interceptionTouchdowns',
    'fumblesTouchdowns',
    'blockedFieldGoalTouchdowns',
    'blockedPuntTouchdowns',
    'miscTouchdowns',
)
TOUCHDOWNS = {
    'passingTouchdowns': (
        r'passing (?:touchdowns?|tds?)|(?:touchdown|td) passes|pass tds?|(?:touchdowns?|tds?) (?:thrown|passing)',
        'passing touchdowns',
        ('passingTouchdowns',),
    ),
    'scoredTD': (r'(?:touchdowns?|tds?) scored|scored (?:touchdowns?|tds?)', 'touchdowns', SCORED),
    'scores': (r'total (?:touchdowns?|tds?)', 'total touchdowns', ('passingTouchdowns',) + SCORED),
    'scrimmageTD': (r'scrimmage (?:touchdowns?|tds?)', 'rushing and receiving touchdowns', SCRIMMAGE),
}


def fill_touchdowns(sport, pid, games, fields):
    """Prove each component against the official season *before* filtering.

    The game log omits catches by QBs and returns by receivers. A mismatch
    requires event-level data, not a guessed attribution to a particular
    game. College type 3 is cumulative; NFL type 3 is postseason only.
    """
    needed = set().union(*(sources for k, (_, _, sources) in TOUCHDOWNS.items() if k in fields and len(sources) > 1))
    if not needed:
        return
    root = feeds.core(sport)
    offense = {'passingTouchdowns', *SCRIMMAGE}

    def counts(url):
        cats = feeds.get(url, 21600)['splits']['categories']
        # The generic "scoring" category uses a different definition of
        # totalTouchdowns, and sometimes repeats part of a return total.
        raw = {v['name']: v['value'] for c in cats if c['name'] != 'scoring' for v in c['stats'] if v['name'] in needed}
        if not raw:
            raise Cannot('No scoring breakdown was published.')
        return raw, cats

    def published(year, ty):
        raw, cats = counts(f'{root}/seasons/{year}/types/{ty}/athletes/{pid}/statistics')
        # In the offensive tables the published total is passing plus
        # rushing plus receiving. Returns have their own tables.
        if offense <= needed:
            totals = {
                v['value']
                for c in cats
                if c['name'] in ('passing', 'rushing', 'receiving')
                for v in c['stats']
                if v['name'] == 'totalTouchdowns'
            }
            if totals != {sum(raw.get(k, 0) for k in offense)}:
                raise Cannot('The published touchdown categories do not add up.')
        # An ESPN missing-value sentinel may be summed as -1 per game
        # (Allen 2025 fumble scores: -17). Only resolve it if the scoring
        # table independently accounts for every non-passing touchdown.
        invalid = {k for k in needed if raw.get(k, 0) < 0}
        if invalid:
            scored = {
                v['value']
                for c in cats
                if c['name'] == 'scoring'
                for v in c['stats']
                if v['name'] == 'totalScoringTouchdowns'
            }
            if len(invalid) != 1 or not set(SCORED) <= needed or not invalid <= set(SCORED) or len(scored) != 1:
                raise Cannot('Invalid touchdown breakdown.')
            remaining = scored.pop() - sum(raw.get(k, 0) for k in set(SCORED) - invalid)
            if remaining < 0:
                raise Cannot('Invalid scoring total.')
            raw[invalid.pop()] = remaining
        return {k: raw.get(k, 0) for k in needed}

    groups = {}
    for g in games:
        groups.setdefault((g['s'], g['ty']), []).append(g)

    def event(g, missing):
        eid, tid = g['id'], g['teamId']
        raw, _ = counts(f'{root}/events/{eid}/competitions/{eid}/competitors/{tid}/roster/{pid}/statistics/0')
        g['v'] = {**g['v'], **{k: raw.get(k, 0) for k in missing}}

    try:
        periods = set(groups)
        if sport == 'cfb':
            periods.update((year, 2) for year, ty in groups if ty == 3)
        expected = dict(zip(periods, espn.many(published, list(periods), workers=5), strict=True))
        recover = []
        for (year, ty), rows in groups.items():
            target = expected[year, ty]
            if sport == 'cfb' and ty == 3:
                target = {k: v - expected[year, 2][k] for k, v in target.items()}
                expected[year, ty] = target
            missing = {k for k in needed if sum(g['v'].get(k, 0) for g in rows) != target[k]}
            for g in rows:
                g['v'] = {**dict.fromkeys(needed, 0), **g['v']}
                if missing:
                    recover.append((g, missing))
        if recover:
            espn.many(event, recover, workers=5)
        for period, rows in groups.items():
            if any(sum(g['v'][k] for g in rows) != n for k, n in expected[period].items()):
                raise Cannot('A game log does not match its published scoring breakdown.')
    except Exception as e:
        raise Cannot(
            'I can’t verify every touchdown category in these logs. Try a single season or a specific play type.'
        ) from e


def touchdowns(player, fields, pid):
    games = player['games']
    fill_touchdowns(player['sport'], pid, games, fields)
    notes = []
    for key, (_, label, sources) in TOUCHDOWNS.items():
        if key not in fields or len(sources) == 1:
            continue
        available = [k for k in sources if any(k in g['v'] for g in games)]
        if not available or any(not all(k in g['v'] for k in available) for g in games):
            raise Cannot('I can’t verify all touchdown categories in these game logs. Try rushing or receiving touchdowns.')
        for g in games:
            v = g['v']
            g['v'] = {**v, key: sum(v[k] for k in available)}
        if key == 'scrimmageTD':
            continue  # already names the two constituent stats
        counted = [k.removesuffix('Touchdowns') for k in available if k in SCRIMMAGE or k == 'passingTouchdowns']
        extra = bool(set(available) - set(SCRIMMAGE) - {'passingTouchdowns'})
        notes.append(
            'That counts ' + words.listed(counted) + ' touchdowns' + (', plus any returns' if extra else '') + ' in the log'
        )
    if notes:
        player['td_sources'] = '. '.join(notes)


def grouped(q, p, indices, metrics, measure, fmt, label, rates):
    published = {words.season(q, y): v for y, v in sorted(p.get('by_year', {}).items())}
    groups = {period: [] for period in published}
    for i in indices:
        game = p['games'][i]
        if q['split'] == 'venue':
            if game.get('h') is None:
                raise Cannot('Some games lack venue data.')
            key = 'Home' if game['h'] else 'Away'
        else:
            key = words.season(q, game['s']) if q['split'] == 'season' else game['d'][:7]
        groups.setdefault(key, []).append(i)
    if not groups:
        raise Cannot('No games matched the requested breakdown.')
    basis = q.get('basis', 'total')
    stats = [k for k in metrics if k != 'games']
    job = measure(
        [p],
        stats,
        q.get('role'),
        [list(groups.values())],
        cut=q.get('cut'),
        published=[[published.get(key) for key in groups]],
    )[0]
    unit = {'total': '', 'game': ' per game', 'rate': ' ' + job['rate'].lower(), 'poss': ' per 100 possessions'}[basis]
    cols = [q['split'].title(), 'G'] + [label(k) + ('' if k in rates else unit) for k in stats]
    rows = []
    short = {words.season(q, y) for y in p.get('short_years', ())}
    for (period, ix), value in zip(groups.items(), job['groups'], strict=True):
        if q['split'] == 'month':
            period = calendar.month_abbr[int(period[5:])] + ' ' + period[:4]
        rows.append(
            [
                period + ' (incomplete)' if period in short and period not in published else period,
                published.get(period, {}).get('games', len(ix)),
                *[fmt(k, value[basis].get(k), basis) for k in stats],
            ]
        )
    if q['m'] and any(all(r[j] == '–' for r in rows) for j in range(2, len(cols))):
        raise Cannot('That stat isn’t available for this player.')
    requested = words.listed(cols[2:]) or 'games played'
    filters = ' with ' + words.conditions(q, label, set()) if q['c'] else ''
    line = f'{p["bio"]["name"]}’s {requested} by {q["split"]} cover {words.games(sum(r[1] for r in rows))}{filters} {words.scope(q, feeds.league_name(q), p["year"])}.'
    if 'td_sources' in p:
        line += ' ' + p['td_sources'] + '.'
    return line, [table(cols, rows)]


def qb_record(q, p, ix):
    if p['bio']['pos'] != 'QB' or p['notes'] or not ix:
        raise Cannot('A quarterback record requires complete NFL starts and results.')

    def started(g):
        eid, tid = g['id'], g['teamId']
        url = feeds.core('nfl') + f'/events/{eid}/competitions/{eid}/competitors/{tid}/roster'
        rows = feeds.get(url, 86400)['entries']
        matches = [r for r in rows if str(r.get('playerId')) == q['players'][0]]
        if len(matches) != 1 or not isinstance(matches[0].get('starter'), bool):
            raise Cannot('Missing starter information for a game.')
        return matches[0]['starter']

    games = [p['games'][i] for i in ix]
    try:
        starts = espn.many(started, [(g,) for g in games], workers=6)
    except Exception as e:
        raise Cannot('I can’t verify every start in those NFL logs.') from e
    played = [g for g, start in zip(games, starts, strict=True) if start]
    outcomes = [g['result'] for g in played]
    if not played or set(outcomes) - set('WLT'):
        raise Cannot('I can’t verify a win-loss record for these starts.')
    record = words.record(outcomes.count('W'), outcomes.count('L'), outcomes.count('T') if 'T' in outcomes else None)
    sentence = f'{p["bio"]["name"]} had {record} as a starter {words.scope(q, feeds.league_name(q), p["year"])}.'
    if q.get('split'):
        groups = {}
        for g in played:
            key = g['s'] if q['split'] == 'season' else g['d'][:7]
            groups.setdefault(key, []).append(g['result'])
        rows = [
            [period, len(values), values.count('W'), values.count('L'), values.count('T')]
            for period, values in groups.items()
        ]
        return sentence, [table([q['split'].title(), 'Starts', 'W', 'L', 'T'], rows, 'Verified starts')]
    return sentence, [
        table(
            ['Date', 'Team', 'Opponent', 'Result'],
            [[g['d'], g['tm'], g['opp'], g['result']] for g in played],
            'Verified starts',
        )
    ]


def handed(q, bio, label):
    side = 'left' if q['hand'] == 'L' else 'right'
    code = 'v' + q['hand'].lower()
    pid = q['players'][0]
    url = feeds.MLB + f'people/{pid}/stats?stats=statSplits&gameType=R&season={q["year"]}&sitCodes={code}&group=hitting'
    entries = [
        row
        for stat in feeds.get(url)['stats']
        if stat['group']['displayName'] == 'hitting'
        for row in stat['splits']
        if row['split']['code'] == code and int(row['season']) == q['year'] and row['gameType'] == 'R'
    ]
    if len(entries) != 1:
        raise Cannot('No unambiguous MLB batting split for this season.')
    data = entries[0]['stat']
    metrics = q['m'] or ['avg', 'obp', 'slg', 'ops', 'hits', 'homeRuns', 'rbi']
    if any(k not in data for k in metrics):
        raise Cannot('That metric isn’t available in MLB handedness splits.')
    values = [str(data[k]) for k in metrics]
    line = (
        f'As a hitter against {side}-handed pitchers in {q["year"]}, {bio["name"]} had '
        + words.listed(words.amount(v, label(k)) for k, v in zip(metrics, values))
        + '.'
    )
    return line, [table(['Player', *[label(k) for k in metrics]], [[bio['name'], *values]])]
