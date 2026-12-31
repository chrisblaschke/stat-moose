"""Answer prose only. Use the evaluated query and selected results, never the prompt."""

import calendar
import datetime as dt
import re

from ask_filters import days_text


def record(wins, losses, extra=None, sport=None):
    def number(n, singular, plural=None):
        return f'{n} {singular if int(n) == 1 else plural or singular + "s"}'

    parts = [number(wins, 'win'), number(losses, 'loss', 'losses')]
    if extra is not None:
        parts.append(
            number(extra, 'draw')
            if sport == 'soccer'
            else number(extra, 'overtime loss', 'overtime losses')
            if sport == 'nhl'
            else number(extra, 'tie')
        )
    return ', '.join(parts[:-1]) + ' and ' + parts[-1]


def listed(items):
    items = list(items)
    if len(items) < 3:
        return ' and '.join(items)
    return ', '.join(items[:-1]) + ', and ' + items[-1]


def ordinal(n):
    words = {
        1: 'first',
        2: 'second',
        3: 'third',
        4: 'fourth',
        5: 'fifth',
        6: 'sixth',
        7: 'seventh',
        8: 'eighth',
        9: 'ninth',
        10: 'tenth',
    }
    suffix = 'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
    return words.get(n, f'{n}{suffix}')


def day(value):
    return dt.date.fromisoformat(value).strftime('%B %-d, %Y')


def season(q, y):
    if q['sport'] in ('nhl', 'ncaam', 'ncaaw'):
        return f'{y - 1}-{y % 100:02d}'
    if q.get('league') in ('eng.1', 'eng.w.1', 'esp.1', 'ita.1', 'ger.1', 'fra.1', 'ksa.1', 'uefa.champions', 'uefa.europa'):
        return f'{y}-{(y + 1) % 100:02d}'
    if q['sport'] == 'soccer' and not q.get('league'):
        return f'the season that began in {y}'  # MLS plays within a year, Europe across two
    return str(y)


def games(n):
    return f'{n:,} game' + ('' if n == 1 else 's')


def amount(value, label):
    if value == '1':
        singles = {
            'threes': 'three-pointer',
            'passes defended': 'pass defended',
            'bases on balls': 'walk',
            'losses': 'loss',
            'shots on target': 'shot on target',
            'yards from scrimmage': 'yard from scrimmage',
            'goals against': 'goal against',
            'goals conceded': 'goal conceded',
        }
        label = singles.get(label, label.removesuffix('s'))
    return f'{value} {label}'


def per_game(key, x):
    if x is None:
        return '–'
    places = 2 if key in ('goals', 'totalGoals', 'goalAssists', 'nonPenalty', 'powerPlayGoals', 'homeRuns', 'sacks') else 1
    return f'{x:,.{places}f}'


def conditions(q, label, percent):
    phrases = []
    previous = None
    for key, op, n in q['c']:
        if key == 'dbl':
            phrases.append('a triple-double' if n == 3 else 'a double-double')
            previous = None
            continue
        word = {'>=': 'at least', '<=': 'at most', '>': 'more than', '<': 'fewer than', '=': 'exactly'}[op]
        number = f'{n:g}' + ('%' if key in percent else '')
        quantity = amount(number, label(key))
        phrases.append(quantity if op == previous else f'{word} {quantity}')
        previous = op
    return listed(phrases)


def phase(q):
    if q.get('phase'):
        part = {'bowl': 'bowl games', 'cfp': 'the College Football Playoff', 'post': 'bowl games and the playoffs'}[
            q['phase']
        ]
        return 'in ' + ('the regular season and ' if q['ty'] == 0 else '') + part
    if q.get('ty') == 3:
        return 'in the postseason' if q['sport'] == 'cfb' else 'in the playoffs'
    if q.get('ty') == 0:
        return 'including bowls and playoffs' if q['sport'] == 'cfb' else 'including the postseason'
    return ''


def scope(q, league, resolved=None, combined=False):
    """Scope shared by counts, streaks, single games and each side of a comparison."""
    parts = []
    for key in ('first', 'last'):
        if key in q:
            parts.append(('in their ' if combined else 'over their ') + f'{key} {games(q[key])}')
    if q.get('club'):
        parts.append('for ' + q['club'])
    if q.get('opp'):
        parts.append('against ' + q['oppname'])
    if 'home' in q:
        parts.append('at home' if q['home'] else 'on the road')
    if 'win' in q:
        parts.append('in wins' if q['win'] else 'in losses')
    if q.get('cut'):
        parts.append('excluding garbage time')
    role = q.get('position') or q.get('role')
    if role:
        parts.append(
            {
                'qb': 'at quarterback',
                'wr': 'at wide receiver',
                'rb': 'at running back',
                'defense': 'on defense',
                'goalie': 'as a goalie',
                'hitting': 'as a hitter',
                'pitching': 'as a pitcher',
            }.get(role, 'as a ' + role)
        )
    year = season(q, q['year']) if q.get('year') else ''
    if q.get('league'):
        stage = {'group': 'group stage', 'knockout': 'knockout stage'}.get(
            q.get('stage'), q.get('stage', '').replace('-', ' ')
        )
        if stage:
            prefix = 'in the ' + stage + ' of the '
        else:
            prefix = 'in ' if not year and league in ('MLS', 'La Liga', 'Serie A', 'Copa América') else 'in the '
        league_text = (year + ' ' if year else '') + league
        if year and q.get('league') not in (
            'fifa.world',
            'fifa.wwc',
            'uefa.euro',
            'conmebol.america',
            'uefa.champions',
            'uefa.europa',
        ):
            league_text += ' season'
        parts.append(prefix + league_text)
        year = ''
    elif q['sport'] in ('ncaaw', 'ncaam', 'cfb') and not q.get('phase'):
        parts.append('in the ' + year + ' ' + league.lower() + ' season' if year else 'in ' + league.lower())
        year = ''
    elif q['sport'] == 'soccer':
        parts.append('in domestic league play')
    if q.get('ty') == 3 or q.get('phase'):
        part = phase(q)
        if year and q.get('ty') == 3 and part.startswith('in the '):
            part = 'in the ' + year + ' ' + part[7:]
            year = ''
        parts.append(part)
    if 'date' in q:
        parts.append('on ' + day(q['date']))
    if 'dow' in q:
        parts.append('on ' + days_text(q['dow']))
    if 'month' in q:
        parts.append('in ' + calendar.month_name[q['month']] + (f' {q["calendar_year"]}' if 'calendar_year' in q else ''))
    if 'since' in q:
        parts.append(('from ' if 'until' in q else 'since ') + day(q['since']))
    if 'until' in q:
        parts.append('through ' + day(q['until']))
    if 'from_year' in q:
        parts.append(('from ' if 'to_year' in q else 'since ') + season(q, q['from_year']))
    if 'to_year' in q:
        parts.append('through ' + season(q, q['to_year']))
    if q.get('rookie') or q.get('nth'):
        which = 'rookie' if q.get('rookie') else ordinal(q['nth'])
        parts.append(f'in their {which} season' + (f' in {season(q, resolved)}' if resolved else ''))
    elif q.get('year'):
        if year:
            parts.append('in ' + year)
    elif not q.keys() & {'date', 'calendar_year', 'since', 'until', 'from_year', 'to_year'}:
        if q.get('career') or not q.keys() & {'first', 'last'}:
            parts.append('over their career')
    if q.get('ty') == 0 and not q.get('phase'):
        parts.append(phase(q))
    return ' '.join(parts)


def leaderboard(q, league, metric, rows):
    rank = rows[0][0]
    people = [r[1] for r in rows if r[0] == rank]
    names = listed(people)
    value = str(rows[0][2])
    if q.get('basis') == 'game':
        try:
            value = per_game(q['m'][0], float(value.replace(',', '')))
        except ValueError:
            pass
    if value.isdigit():
        value = f'{int(value):,}'
    if q['sport'] in ('cfb', 'ncaam', 'ncaaw'):
        league = league.lower()
    when = 'all-time' if q.get('career') else 'in ' + season(q, q['year'])
    if q.get('position') == 'goalie':
        league += ' goalies'
    if q.get('position') in ('qb', 'wr', 'rb', 'defense'):
        league += (
            ' '
            + {'qb': 'quarterbacks', 'wr': 'wide receivers', 'rb': 'running backs', 'defense': 'defenders'}[q['position']]
        )
    if q.get('role'):
        league += ' pitchers' if q['role'] == 'pitching' else ' hitters'
    if q.get('per'):
        if q.keys() & {'from_year', 'to_year'}:
            start = ('from ' if q.get('to_year') else 'since ') + str(q['from_year']) if q.get('from_year') else ''
            end = 'through ' + str(q['to_year']) if q.get('to_year') else ''
            period = ' '.join(filter(None, (start, end)))
            position = 'the most' if rank == 1 else f'the {ordinal(rank)} most'
            return f'{names} had {position} single-season {metric} among {league} {period}, with {value}.'
        if rank > 1:
            placement = 'tied for' if len(people) > 1 else 'ranked'
            return f'{names} {placement} {ordinal(rank)} among {league} in single-season {metric} with {value}.'
        return f'{names} set the single-season record for {metric} among {league} with {value}.'
    group = bool(q.get('role') or q.get('position'))
    if not group and league in ('WNBA', 'NFL', 'NHL', 'Premier League', 'Bundesliga', 'NWSL', 'Saudi Pro League'):
        league = 'the ' + league
    if q.get('low'):
        metric = 'lowest ' + metric
    if len(people) > 1 or rank > 1:
        place = 'tied for' if len(people) > 1 else 'ranked'
        among = 'among' if group else 'in'
        clause = f'{names} {place} {ordinal(rank)} {among} {league} in {metric} with {value}'
        if len(people) > 1:
            clause += ' each'
    elif q.get('low'):
        clause = f'{names} had the {metric} among {league} at {value}'
    else:
        clause = f'{names} led {league} with {amount(value, metric)}'
    scope_text = ' '.join(filter(None, (when, phase(q))))
    if 'limit' in q:
        return f'{clause} {scope_text}. The table shows the top {q["limit"]}, including ties.'
    return f'{clause} {scope_text}.'


def award(q, rows, person):
    if not person:
        lines = []
        for y, title, winner in rows:
            title = re.split(' Presented by ', title, flags=re.I)[0]
            if title.startswith('Super Bowl'):
                lines.append(f'{winner} won {title} for the {y} season.')
            else:
                if title.endswith('of the Year'):
                    title += ' award'
                lines.append(f'{winner} won the {season(q, y)} {title}.')
        return ' '.join(lines)
    name = person[1]
    n = len(rows)
    if q['award'] == 'title':
        noun = {'nfl': 'Super Bowl', 'nhl': 'Stanley Cup', 'mlb': 'World Series title'}.get(q['sport'], 'championship')
    elif q['award'] == 'all':
        noun = 'award'
    else:
        noun = rows[0][1]
        if not noun.lower().endswith(('award', 'trophy')):
            noun += ' award'
    if n != 1:
        noun = noun.removesuffix('y') + 'ies' if noun.endswith('Trophy') else noun + 's'
    years = ', '.join(season(q, y) for y in sorted({r[0] for r in rows}))
    return f'{name} won {n} {noun}: {years}.'
