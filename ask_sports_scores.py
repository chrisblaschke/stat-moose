"""Historical final scores. Require a unique completed meeting, not a guessed game."""

import functools
import re

import ask_sports_feeds as feeds
from ask_sports_feeds import Cannot
import sports_teams


@functools.lru_cache(maxsize=12)
def index(s):
    names = {}
    for name, tid, _, aliases in sports_teams.teams().get(s, []):
        for alias in aliases:
            names.setdefault(alias, set()).add((name, tid))
    return names


def pairs(s, words):
    lookup = index(s)
    for i in range(1, len(words)):
        left = lookup.get(' '.join(words[:i]), set())
        right = lookup.get(' '.join(words[i:]), set())
        if len(left) == len(right) == 1 and left != right:
            yield next(iter(left))[0], next(iter(right))[0]


def recognizes(t, explicit):
    # Anonymous matching is local. Only the parser should check schedules.
    return bool(parse(t, explicit, None))


def parse(t, explicit, enabled):
    if (
        explicit == 'soccer'
        or not re.search(r'\bscore\b', t)
        or not (year := re.search(r'\b((?:19|20)\d\d)(?:-(\d\d(?:\d\d)?))?\b', t))
    ):
        return None
    y = int(year[1])
    if year[2]:
        y += 1
    t = t[: year.start()] + t[year.end() :]
    number = re.search(r'\bgame ([1-7])\b', t)
    if number:
        t = t[: number.start()] + t[number.end() :]
    stage = re.search(
        r'\b(stanley cup final|world series|fiesta bowl|rose bowl|orange bowl|sugar bowl|playoffs?|postseason)\b', t
    )
    note = stage[1] if stage else ''
    if stage:
        t = t[: stage.start()] + t[stage.end() :]
    t = re.sub(
        r'\b(?:what was|what is|the|game|final|score|season|vs|against|at|in|of|for|between|and|nfl|mlb|nhl|cfb|ncaam|ncaaw|college football|college basketball)\b',
        ' ',
        t,
    )
    args = dict(kind='final_score', year=y)
    if number:
        args['game_no'] = int(number[1])
    if stage:
        args['stage'] = note
    stage_sport = {'stanley cup final': 'nhl', 'world series': 'mlb'}.get(note, 'cfb' if note.endswith('bowl') else None)
    sports = set(feeds.LABELS) - {'soccer'}
    if explicit:
        sports &= {explicit}
    if stage_sport:
        sports &= {stage_sport}
    if number:
        sports &= {'nhl', 'mlb', 'wnba'}
    if year[2]:
        sports &= feeds.SPLIT
    # 'Score' also occurs as a verb in multi-season player questions.
    # Do not consume a date or report an invalid season until the remaining
    # words independently identify a matchup or a named final.
    named_final = not t.strip() and stage_sport in ('nhl', 'mlb')
    choices = [dict(args, sport=s, team=a, rival=b) for s in sorted(sports) for a, b in pairs(s, t.split())]
    if not named_final and not choices:
        return None
    if enabled is None:
        return True
    if year[2] and not str(y).endswith(year[2]):
        raise Cannot('Please give consecutive years for a split season.')
    if named_final:
        if stage_sport not in sports:
            raise Cannot('Check the league, stage and season for that game.')
        return dict(args, sport=stage_sport)
    if len(choices) == 1:
        return choices[0]
    candidates = [q for q in choices if q['sport'] in enabled]
    if not candidates:
        return choices[0]  # all closed: use the standard league gate
    unique = [q for q in candidates if events(q)]
    if len(unique) == 1:
        return unique[0]
    if not unique:
        raise Cannot('No verified meeting in that season. Please check the league and year.')
    raise Cannot('Which league was that game in?')


def validate(q):
    if (
        q.get('sport') == 'soccer'
        and q.keys() == {'kind', 'sport', 'league', 'year'}
        and q['league'] in feeds.CUPS
        and type(q['year']) == int
        and 1930 <= q['year'] <= feeds.today().year
    ):
        return q
    if (
        q.keys() - {'sport', 'kind', 'year', 'stage', 'team', 'rival', 'game_no'}
        or q.get('sport') not in feeds.LABELS
        or q.get('sport') == 'soccer'
    ):
        raise Cannot('Invalid score request.')
    if (
        type(q.get('year')) != int
        or not 1900 <= q['year'] <= feeds.today().year + 1
        or type(q.get('game_no', 1)) != int
        or not 1 <= q.get('game_no', 1) <= 7
    ):
        raise Cannot('Check the season and game number.')
    if not all(isinstance(q.get(k, ''), str) and len(q.get(k, '')) <= 120 for k in ('team', 'rival', 'stage')) or (
        'team' in q
    ) != ('rival' in q):
        raise Cannot('Check the match details.')
    if not (q.get('team') and q.get('rival')) and (q['sport'], q.get('stage')) not in {
        ('nhl', 'stanley cup final'),
        ('mlb', 'world series'),
    }:
        raise Cannot('Name both teams.')
    return q


def events(q):
    s, y = q['sport'], q['year']
    stage = q.get('stage', '')
    if 'team' in q:
        team, rival = q['team'], q['rival']
    else:
        final = feeds.champion(s, y)
        if not final:
            raise Cannot('No verified final for that season.')
        team, rival = final[0][2:]
    tid, rid = [feeds.team(s, None, club)[1] for club in (team, rival)]
    matches = {}
    years = (y - 1, y) if stage.endswith('bowl') else (y,)
    for year in years:
        for ty in (3,) if stage or q.get('game_no') else (2, 3):
            url = feeds.SITE + feeds.path(s, None) + f'/teams/{tid}/schedule?season={year}&seasontype={ty}'
            for event in feeds.get(url, 3600).get('events', []):
                if event['season']['year'] != year or event['seasonType']['type'] != ty:
                    continue
                c = event['competitions'][0]
                if not c['status']['type']['completed'] or {r['team']['id'] for r in c['competitors']} != {tid, rid}:
                    continue
                headline = ' '.join(n.get('headline', '') for n in c.get('notes', [])).lower()
                if stage not in ('', 'playoff', 'playoffs', 'postseason') and stage not in headline:
                    continue
                if 'game_no' in q and not re.search(r'\bgame ' + str(q['game_no']) + r'\b', headline):
                    continue
                if stage.endswith('bowl') and feeds.game(event)[0].year != y:
                    continue
                matches[event['id']] = event
    return list(matches.values())


def answer(q):
    if q['sport'] == 'soccer':
        from ask_sports_tables import cups

        return cups(q)
    matches = events(q)
    if len(matches) != 1:
        raise Cannot('Please give the season, both teams and the round or game number to identify one final score.')
    _, _, row = feeds.game(matches[0])
    date, away, home, _ = row
    return f'Final score on {date}: {away}, {home}.', [feeds.table(['Date', 'Away', 'Home', 'Status'], [row])]
