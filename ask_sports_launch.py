"""Cross the five launch leagues' season-bearing first turns with each follow-up form.

ASK_SPORTS=wnba,nhl,ncaam,ncaaw,cfb uv run python ask_sports_launch.py
Use full, separately constructed questions as the oracle. No answer text matching
or live totals needed: compare the reader and all semantic query fields.
"""

import collections
import sys

import ask_route
import ask_sports as sports


# primary player, replacement, metric, second metric, team, nickname, replacement team, standings
LEAGUES = {
    'wnba': ('Angel Reese', 'Caitlin Clark', 'points', 'assists', 'Chicago Sky', 'Dallas', 'Dallas Wings', 'WNBA'),
    'nhl': (
        'Connor McDavid',
        'Nathan MacKinnon',
        'goals',
        'assists',
        'Arizona Coyotes',
        'the Kings',
        'Los Angeles Kings',
        'NHL',
    ),
    'ncaam': ('Braden Smith', 'Zach Edey', 'points', 'assists', 'Duke', 'Michigan', 'Michigan Wolverines', 'SEC NCAAM'),
    'ncaaw': ('Angel Reese', 'Caitlin Clark', 'points', 'assists', 'Iowa', 'Michigan', 'Michigan Wolverines', 'SEC NCAAW'),
    'cfb': (
        'Ashton Jeanty',
        'Cam Ward',
        'rushing yards',
        'rushing touchdowns',
        'Boise State',
        'Texas',
        'Texas Longhorns',
        'SEC CFB',
    ),
}


def questions(s):
    p, b, m, n, club, nickname, team, division = LEAGUES[s]
    year = '2023-24' if s in ('nhl', 'ncaam', 'ncaaw') else '2024'
    previous = '2022-23' if s in ('nhl', 'ncaam', 'ncaaw') else '2023'
    threshold = {'nhl': 1, 'cfb': 50}.get(s, 10)
    cond = f'{threshold}+ {m}'
    firsts = {
        'stat': f'{s} {p} {m}',
        'compare': f'{s} {p} vs {b} {m}',
        'count': f'{s} {p} games with {cond}',
        'find': f'last time {s} {p} had {cond}',
        'streak': f'{s} {p} longest streak with {cond}',
        'best': f'{s} {p} most {m} in a game',
        'leaders': f'{s} {m} leaders',
        'awards': f'who won the {s} championship',
        'record': f'{s} {club} record',
        'standings': f'{division} standings',
    }
    # All valid combinations have an explicit expectation. Incompatible
    # fragments are tested as referrals/refusals, never counted as matches.
    for kind, root in firsts.items():
        first = f'{root} {year}'
        award = {'wnba': 'defensive player of the year', 'nhl': 'norris trophy', 'cfb': 'heisman trophy'}.get(
            s, 'wooden award'
        )
        controls = {
            'award': ('what about the ' + award, f'{s} {award} {year}' if kind == 'awards' else None),
            'that season': (f'{b} {n} that season', f'{s} {b} {n} {year}'),
            'that year': (f'{b} {n} that year', f'{s} {b} {n} {year}'),
            'standalone': (f'now {s} {p} {m} {year}', f'{s} {p} {m} {year}'),
            'date': (f'for {previous}', f'{root} {previous}'),
            'relative': ('and the year before', f'{root} {previous}'),
            'club': (f'what about {nickname}', f'{s} {team} record {year}' if kind == 'record' else None),
            'too': (f'{n} too', f'{s} {p} {m} and {n} {year}' if kind == 'stat' else None),
            'swap': (
                f'how many did {b} have',
                f'{s} {b} games with {cond} {year}'
                if kind in ('count', 'find', 'streak')
                else f'{s} {b} {m} {year}'
                if kind in ('stat', 'best')
                else None,
            ),
            'winner': ('who did they beat', first if kind == 'awards' else None),
            'metric': (
                n,
                f'{s} {p} {n} {year}' if kind == 'stat' else f'{s} {n} leaders {year}' if kind == 'leaders' else None,
            ),
            'venue': ('at home', f'{s} {p} {m} at home {year}' if kind == 'stat' else None),
            'result': ('just in wins', f'{s} {p} {m} in wins {year}' if kind == 'stat' else None),
            'against': ('against ' + team, f'{s} {p} {m} against {team} {year}' if kind == 'stat' else None),
        }
        for form, (short, full) in controls.items():
            yield kind, first, form, short, full


def read(text, prev=None):
    if not ask_route.wants(text, None, prev):
        return 'nba'
    q = sports.check(sports.parse(text, prev)[0])
    q.pop('followed', None)
    return q


def run():
    assert ask_route.nba_ready() and set(LEAGUES) <= set(sports.ENABLED)
    stats = collections.Counter()
    bad = []
    for sport in LEAGUES:
        firsts = {}
        for kind, first, form, short, full in questions(sport):
            try:
                if first not in firsts:
                    firsts[first] = read(first)
                    assert firsts[first]['kind'] == kind and firsts[first]['sport'] == sport, firsts[first]
                prev = firsts[first]
                if not full:
                    # A team nickname by itself can be a valid new question;
                    # it must not manufacture a prior record after a non-record.
                    try:
                        got = read(short, prev)
                    except sports.Cannot:
                        got = None
                    if got is None:
                        stats['refused'] += 1
                    elif form == 'club' and got == 'nba' and not ask_route.wants(short):
                        stats['standalone team'] += 1
                    else:
                        raise AssertionError(got)
                    continue
                expected = read(full)
                assert expected != 'nba' and expected['sport'] == sport, expected
                actual = read(short, prev)
                assert actual == expected, (actual, expected)
                stats['same'] += 1
            except Exception as e:
                bad.append((sport, kind, form, short, str(e)))
    print('Launch:', stats, 'misses', len(bad))
    for miss in bad:
        print(*miss)
    return bool(bad)


if __name__ == '__main__':
    sys.exit(run())
