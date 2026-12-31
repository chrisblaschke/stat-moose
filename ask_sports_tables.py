"""Team queries and tournament tables with closed, whole-question grammars."""

import datetime as dt
import re

import espn
import ask_sports_feeds as f
from ask_sports_feeds import Cannot, table
import ask_sports_words as words

KINDS = {'poll', 'team_streak', 'meetings'}


def handles(q):
    kind = q.get('kind')
    return (
        kind in KINDS
        or kind == 'record'
        and bool(q.keys() & {'rival', 'home', 'last'})
        or kind == 'standings'
        and q.get('sport') == 'nhl'
        and 'group' in q
        or q.get('league') in f.CUPS
        and kind in ('standings', 'awards')
    )


def period(text, q, sport, final, temporal, time_scope):
    """Interpret an edition identically in a whole question and a continuation."""
    league = q.get('league')
    european_final = final and league in ('uefa.champions', 'uefa.europa')
    if european_final:
        text = re.sub(
            r'\b(last|previous|this|current) year\b', lambda m: str(f.today().year - (m[1] in ('last', 'previous'))), text
        )
    remaining = temporal(text, q)
    raw = q.get('_season')
    time_scope(q, sport)
    if european_final and raw and not raw[1]:
        q['year'] -= 1
    return remaining


def special(t, s, league, comp, schools, team_hint, temporal, time_scope):
    if league in f.CUPS and re.search(r'\b(won|winner|champion|standings?|table|final score)\b', t):
        score = 'final score' in t
        if score:
            t = re.sub(r'^what (?:was|is) (?:the )?', '', t).replace('final score', 'winner')
        q = dict(sport='soccer', league=league)
        main = re.sub(rf'\b(?:{comp[league]})\b', ' ', t)
        final = bool(re.search(r'\b(?:won|winner|champion)\b', main))
        main = period(main, q, 'soccer', final, temporal, time_scope)
        if not re.fullmatch(
            r'(?:(?:who won|the|champion|winner|of|in|for|standings?|table|group stage|league phase|final)\s*)*', main
        ):
            raise Cannot('Ask for the tournament winner or standings and one edition.')
        if final and re.search(r'\b(?:standings?|table|group stage|league phase)\b', main) or not final and 'final' in main:
            raise Cannot('Ask for the winner or the group standings separately.')
        # Women's World Cups started in 1991, in years with no men's edition.
        if league == 'fifa.world' and not re.search(r'\bmens\b', t) and q.get('year') in range(1991, f.today().year + 1, 4):
            q['league'] = 'fifa.wwc'
        if 'year' not in q and league.startswith('uefa.') and league != 'uefa.euro' and not final:
            q['year'] = f.current('soccer', league)
        if not q.get('year'):
            raise Cannot('Give the year of the tournament.')
        if score:
            return dict(q, kind='final_score')
        return dict(q, kind='awards', award='title') if final else dict(q, kind='standings')
    if m := re.fullmatch(
        r'(?:(?:nhl|the) )?(atlantic|metropolitan|central|pacific) division standings(?: (?:right now|today|this season))?',
        t,
    ):
        return dict(sport='nhl', kind='standings', year=f.current('nhl'), group=m[1].title())
    if re.search(r'\bap (?:top 25|poll|rankings?)\b', t) and s in f.COLLEGE:
        main = re.sub(rf'\b(?:{comp[s]}|rankings?|the|current|this season|right now)\b', ' ', t)
        if s == 'cfb':
            main = re.sub(r'\bfootball\b', ' ', main)
        if ' '.join(main.split()) not in ('ap top 25', 'ap poll', 'ap'):
            raise Cannot('Ask for the current AP Top 25 in one college sport.')
        return dict(sport=s, year=f.current(s), kind='poll')
    streak = re.search(r'\b(longest|current) (winning|losing|win|loss) streak\b', t)
    meetings = re.search(r'\b(last (?:(\d+) )?(?:meetings?|matchups?|result|game|match))\b', t)
    if not (streak or meetings and re.search(r'\b(?:vs|against)\b', t)):
        return None
    if not s and 'football' in t and re.search(rf'\b(?:{schools})\b', t):
        s = 'cfb'
    if not s:
        s, league = team_hint(t)
    if not s or s == 'soccer' and not league:
        return None
    q = dict(sport=s)
    if league:
        q['league'] = league
    if streak:
        q.update(
            kind='team_streak', order='last' if streak[1] == 'current' else 'longest', win=int(streak[2].startswith('wi'))
        )
    else:
        q.update(kind='meetings', last=int(meetings[2] or 1))
    main = t.replace((streak or meetings)[0], ' ')
    main = re.sub(rf'\b(?:{comp[league or s]}|the|in|for|what was|what is)\b', ' ', main)
    if s in f.COLLEGE:
        main = re.sub(r'\b(?:football|basketball)\b', ' ', main)
    main = temporal(main, q)
    time_scope(q, s)
    if 'year' in q:
        q['explicit'] = 1
    q.setdefault('year', f.current(s, league))
    names = re.split(r'\b(?:vs|against)\b', main)
    if len(names) != (1 if streak else 2):
        raise Cannot('Give one team for a streak or two for a matchup.')
    # Don't claim a player’s last game against a team as a meeting.
    try:
        for name, key in zip(names, ('team', 'rival')):
            q[key] = f.team(s, league, name.strip())[0]
    except Cannot:
        if not streak:
            return None
        raise
    return q


def validate(q):
    kind = q['kind']
    fields = {'kind', 'year', 'sport', 'followed'}
    if q.get('league') in f.CUPS:
        fields.add('league')
        if kind == 'awards':
            if q.get('award') != 'title':
                raise Cannot('Only tournament winners are available.')
            fields.add('award')
        if q['sport'] != 'soccer' or q.get('league') not in f.CUPS:
            raise Cannot('Unknown tournament.')
    elif kind == 'standings':
        fields.add('group')
        if q['sport'] != 'nhl' or q.get('group') not in ('Atlantic', 'Metropolitan', 'Central', 'Pacific'):
            raise Cannot('Unknown NHL division.')
    elif kind == 'poll':
        if q['sport'] not in f.COLLEGE:
            raise Cannot('Choose a college sport.')
    else:
        fields |= {'team', 'league', 'explicit'}
        if not q.get('team'):
            raise Cannot('Please name the team.')
        if kind == 'team_streak':
            fields |= {'order', 'win'}
            if q.get('order') not in ('last', 'longest') or 'win' not in q:
                raise Cannot('Specify a winning or losing streak.')
        elif kind == 'meetings':
            fields |= {'rival', 'last'}
            if not q.get('rival') or not 1 <= q.get('last', 0) <= 30:
                raise Cannot('Give two teams and up to 30 games.')
        elif kind == 'record':
            fields |= {'rival', 'home', 'last'}
            if not 1 <= q.get('last', 1) <= 30:
                raise Cannot('Choose up to 30 games.')
    if (kind == 'poll' or kind == 'standings' and q['sport'] == 'nhl') and q.get('year') != f.current(q['sport']):
        raise Cannot('This table only covers the current season.')
    if not q.get('year') or q.keys() - fields:
        raise Cannot('That table cannot apply all the requested filters.')
    return q


def cups(q):
    lg, y = q['league'], q['year']
    edition = words.season(q, y) + ' ' + f.league_name(q)
    if q['kind'] in ('awards', 'final_score'):
        root = f.core('soccer', lg) + f'/seasons/{y}'
        stages = f.get(root + '/types')['items']
        final = next((r for r in espn.many(f.ref, [(e,) for e in stages], workers=4) if r['slug'] == 'final'), None)
        if not final:
            raise Cannot('No final has been published for that edition.')
        matches = f.get(root + f'/types/{final["id"]}/events')
        if matches.get('count') != 1:
            raise Cannot('No single verified final for that edition.')
        match = f.ref(matches['items'][0])
        sides = match['competitions'][0]['competitors']
        winners = [f.ref(row['team'])['displayName'] for row in sides if row.get('winner')]
        if len(winners) != 1 or dt.date.fromisoformat(match['date'][:10]) > f.today():
            raise Cannot('The final does not have a verified winner.')
        if q['kind'] == 'final_score':
            winner, loser = sorted(sides, key=lambda r: not r.get('winner'))
            a, b = (f.ref(side['score']) for side in (winner, loser))
            game = f'{winners[0]} {a["displayValue"]}, {f.ref(loser["team"])["displayName"]} {b["displayValue"]}'
            if a['value'] == b['value']:
                if 'shootoutScore' not in a or 'shootoutScore' not in b:
                    raise Cannot('I could not verify the shootout.')
                game += f' ({winners[0]} won {int(a["shootoutScore"])}–{int(b["shootoutScore"])} on penalties)'
            return f'{edition} final: {game}.', [table(['Date', 'Score'], [[match['date'][:10], game]])]
        return f'{winners[0]} won the {edition}.', [
            table(['Final', 'Match', 'Winner'], [[match['date'][:10], match['name'], winners[0]]])
        ]
    d = f.get('https://site.api.espn.com/apis/v2/sports/' + f.path('soccer', lg) + f'/standings?season={y}', 300)
    if d['season']['year'] != y:
        raise Cannot('No verified standings for that year.')
    tables = []
    for group in d['children']:
        rows = []

        # UEFA groups can arrive in arbitrary order. Rank includes the
        # head-to-head tiebreaks that cannot be reconstructed from GD.
        def rank(entry):
            return next((v['value'] for v in entry['stats'] if v['name'] == 'rank'), None)

        entries = group['standings']['entries']
        if {rank(e) for e in entries} != set(range(1, len(entries) + 1)):
            raise Cannot('The published group positions are incomplete.')
        for entry in sorted(entries, key=rank):
            values = {v['name']: v['displayValue'] for v in entry['stats']}
            rows.append(
                [
                    entry['team']['displayName'],
                    *[values[k] for k in ('gamesPlayed', 'wins', 'ties', 'losses', 'pointDifferential', 'points')],
                ]
            )
        if rows:
            tables.append(table(['Team', 'P', 'W', 'D', 'L', 'GD', 'Pts'], rows, group['name']))
    if not tables:
        raise Cannot('No group or league table available.')
    phase = 'league phase' if len(tables) == 1 else 'group stage'
    return f'{edition}: {sum(len(t["rows"]) for t in tables)} teams in the {phase}.', tables


def poll(q):
    root = f.SITE + f.path(q['sport']) + '/rankings'
    d = f.get(root, 900)
    data = next((r for r in d['rankings'] if r['name'] == 'AP Top 25'), None)
    if not data:
        ap = next((r for r in d.get('availableRankings', []) if r['name'] == 'AP Top 25'), None)
        if ap:
            hist = f.get(root + f'?seasons={q["year"]}&seasontypes={ap["seasonType"]}&weeks={ap["week"]}', 900)
            data = next((r for r in hist['rankings'] if r['name'] == 'AP Top 25'), None)
    if not data or data['season']['year'] != q['year']:
        raise Cannot('No current AP poll is available. I won’t substitute the coaches poll.')
    rows = [
        [e['current'], e['team'].get('nickname') or e['team']['location'], e['points'], e['firstPlaceVotes']]
        for e in data['ranks']
        if e['current'] <= 25
    ]
    if len(rows) < 25:
        raise Cannot('The AP Top 25 is incomplete.')
    return f'{rows[0][1]} ranked first in the AP Top 25 for {f.league_name(q).lower()} on {words.day(data["date"][:10])}.', [
        table(['Rank', 'Team', 'Pts', 'First-place votes'], rows)
    ]


def division(q):
    d = f.get(f.NHL + 'standings/now', 300)
    entries = [r for r in d['standings'] if r['divisionName'] == q['group'] and r['seasonId'] % 10000 == q['year']]
    entries.sort(key=lambda r: r['divisionSequence'])
    if not entries:
        raise Cannot('No standings for that division.')
    rows = [[r['teamName']['default'], r['wins'], r['losses'], r['otLosses'], r['points']] for r in entries]
    return f'{rows[0][0]} led the NHL {q["group"]} Division with {rows[0][-1]} points on {words.day(entries[0]["date"])}.', [
        table(['Team', 'W', 'L', 'OTL', 'Pts'], rows)
    ]


def results(q):
    s, league, year = q['sport'], q.get('league'), q['year']
    team, tid, *_ = f.team(s, league, q['team'])
    rival = f.team(s, league, q['rival'])[1] if q.get('rival') else None
    if tid == rival:
        raise Cannot('Name two different teams.')

    include_post = s in f.COLLEGE or q['kind'] == 'meetings' and s != 'soccer'

    def season(y):
        rows = {}
        types = (2, 3) if include_post else (2,)
        for ty in types:
            root = f.SITE + f.path(s, league) + f'/teams/{tid}/schedule?season={y}'
            data = f.get(root + ('' if s == 'soccer' else f'&seasontype={ty}'), 300)
            for e in data['events']:
                c = e['competitions'][0]
                if not c['status']['type']['completed'] or e['season']['year'] != y or len(c['competitors']) != 2:
                    continue
                if s != 'soccer' and e['seasonType']['type'] != ty:
                    continue
                a, b = sorted(c['competitors'], key=lambda side: side['team']['id'] != tid)
                if a['team']['id'] != tid or rival and b['team']['id'] != rival:
                    continue
                if 'home' in q and ((a['homeAway'] == 'home') != q['home'] or c.get('neutralSite')):
                    continue
                x, z = (int(side['score']['value']) for side in (a, b))
                result = 'W' if a.get('winner') else 'L' if b.get('winner') else 'T' if x == z else None
                if not result:
                    raise Cannot('Missing final game result.')
                if s == 'nhl' and ty == 2 and result == 'L':
                    status = c['status']
                    if status.get('period', 0) > 3 or re.search(
                        r'\b(?:\d*OT|SO|shootout|overtime)\b', status['type'].get('detail', ''), re.I
                    ):
                        result = 'OTL'
                    elif status.get('period') != 3:
                        raise Cannot('I can’t verify whether this loss was in overtime.')
                rows[e['id']] = [e['date'], b['team']['displayName'], result, f'{x}–{z}']
        return list(rows.values())

    def arrange(rows):
        rows.sort(key=lambda r: r[0])
        for r in rows:
            r[0] = str(dt.datetime.fromisoformat(r[0]).astimezone(f.CT).date())

    kind = q['kind']
    rows = season(year)
    latest_count = len(rows)
    if 'last' in q and not q.get('explicit'):
        for y in range(year - 1, year - 13, -1):
            if len(rows) >= q['last']:
                break
            rows += season(y)
    if not rows:
        raise Cannot('No completed games for those filters.')
    arrange(rows)
    scope = ('in the ' + f.league_name(q) + ' ' if league else '') + 'in ' + words.season(q, year)
    if include_post:
        scope += ', including the postseason'
    elif s != 'soccer':
        scope += ' (regular season)'
    if rival:
        scope = 'against ' + q['rival'] + ' ' + scope
    if 'home' in q:
        scope = ('at home ' if q['home'] else 'on the road ') + scope
    if kind == 'record' and 'last' in q:
        if len(rows) < q['last']:
            raise Cannot('There aren’t that many verified results.')
        rows = rows[-q['last'] :]
        if latest_count < len(rows):
            scope = (f'in the {f.league_name(q)} ' if league else '') + f'from {rows[0][0]} through {rows[-1][0]}'
        scope = f'in the last {words.games(len(rows))} ' + scope
    if kind == 'team_streak':
        target = 'W' if q['win'] else 'L'
        best, run = [], []
        for row in rows:
            run = run + [row] if row[2] == target or target == 'L' and row[2] == 'OTL' else []
            if len(run) > len(best):
                best = run
        current = q['order'] == 'last'
        rows = run if current else best
        sentence = f'{team}: the {"current" if current else "longest"} {"winning" if q["win"] else "losing"} streak {scope} was {words.games(len(rows))}.'
    else:
        if kind == 'meetings':
            if len(rows) < q['last']:
                raise Cannot('Not enough verified meetings in the available schedules.')
            rows = rows[-q['last'] :]
            if not q.get('explicit'):
                scope = f'against {q["rival"]} from {rows[0][0]} through {rows[-1][0]}'
            scope = f'in the last {words.games(len(rows))} ' + scope
        outcomes = [r[2] for r in rows]
        order = {'soccer': ('W', 'T', 'L'), 'nhl': ('W', 'L', 'OTL')}.get(s, 'WLT' if 'T' in outcomes else 'WL')
        if set(outcomes) - set(order):
            raise Cannot('The league record format changed during this time period.')
        extra = outcomes.count('OTL') if s == 'nhl' else outcomes.count('T') if 'T' in order else None
        record = words.record(outcomes.count('W'), outcomes.count('L'), extra, s)
        sentence = f'{team} had {record} {scope}.'
        if kind == 'meetings' and len(rows) == 1:
            title = 'Last meeting' + (' in the ' + f.league_name(q) if league else '')
            sentence = f'{title}: {team} {dict(W="won", L="lost", T="drew", OTL="lost after regulation")[rows[0][2]]} {rows[0][3]} against {rows[0][1]} on {rows[0][0]}.'
    return sentence, [table(['Date', 'Opponent', 'Result', 'Score'], rows, team)]


def answer(q):
    if q.get('league') in f.CUPS:
        return cups(q)
    return {'poll': poll, 'standings': division}.get(q['kind'], results)(q)
