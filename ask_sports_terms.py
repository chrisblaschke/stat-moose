"""Independent follow-up grammar fixtures. Run: ASK_SPORTS=1 uv run python ask_sports_terms.py

Each token has an independently written phrase, never a display label. Use a
counting stat alongside ratios: 'per game' then applies only to the count.
Unsupported standalone denominators are negative controls, not answer matches.
"""

import collections
import sys

import ask_route
import ask_sports as sports


GROUPS = [
    (
        'NFL Patrick Mahomes',
        'Josh Allen',
        'completions',
        {
            'passingYards': 'passing yards',
            'passingTouchdowns': 'touchdown passes',
            'scoredTD': 'touchdowns scored',
            'scores': 'total touchdowns',
            'scrimmageTD': 'scrimmage touchdowns',
            'passingAttempts': 'pass attempts',
            'completions': 'completions',
            'rushingYards': 'rushing yards',
            'rushingTouchdowns': 'rushing touchdowns',
            'rushingAttempts': 'carries',
            'ypa': 'yards per pass attempt',
            'ypc': 'yards per carry',
            'completion': 'completion percentage',
            'rating': 'passer rating',
            'interceptions': 'interceptions',
            'fumblesLost': 'fumbles lost',
            '_yards': 'yards',
            '_td': 'touchdowns',
        },
    ),
    (
        'NFL Justin Jefferson',
        'JaMarr Chase',
        'receptions',
        {
            'receivingYards': 'receiving yards',
            'receivingTouchdowns': 'touchdown catches',
            'scrimmage': 'yards from scrimmage',
            'ypr': 'yards per catch',
            'ypt': 'yards per target',
            'receptions': 'receptions',
            'receivingTargets': 'targets',
        },
    ),
    (
        'NFL Myles Garrett',
        'TJ Watt',
        'tackles',
        {
            'sacks': 'sacks',
            'totalTackles': 'tackles',
            'soloTackles': 'solo tackles',
            'passesDefended': 'passes defended',
            'fumblesForced': 'forced fumbles',
        },
    ),
    (
        'MLB Aaron Judge',
        'Juan Soto',
        'hits',
        {
            'avg': 'batting average',
            'ops': 'OPS',
            'obp': 'OBP',
            'slg': 'slugging percentage',
            'homeRuns': 'home runs',
            'stolenBases': 'stolen bases',
            'caughtStealing': 'caught stealing',
            'strikeOuts': 'strikeouts',
            'baseOnBalls': 'walks',
            'atBats': 'at bats',
            'plateAppearances': 'plate appearances',
            'hits': 'hits',
            'rbi': 'runs batted in',
            'runs': 'runs',
            'doubles': 'doubles',
            'triples': 'triples',
        },
    ),
    (
        'MLB Gerrit Cole',
        'Tarik Skubal',
        'strikeouts',
        {'earnedRuns': 'earned runs', 'era': 'ERA', 'whip': 'WHIP', 'wins': 'wins', 'losses': 'losses'},
    ),
    (
        'NHL Igor Shesterkin',
        'Connor Hellebuyck',
        'saves',
        {
            'gaa': 'goals against average',
            'svp': 'save percentage',
            'goalsAgainst': 'goals against',
            'shutouts': 'shutouts',
            'saves': 'saves',
        },
    ),
    (
        'NHL Connor McDavid',
        'Nathan MacKinnon',
        'assists',
        {
            'plusMinus': 'plus minus',
            'powerPlayGoals': 'power play goals',
            'powerPlayPoints': 'power play points',
            'gameWinningGoals': 'game winning goals',
            'pim': 'penalty minutes',
            'goals': 'goals',
            'hat': 'hat tricks',
        },
    ),
    (
        'MLS Lionel Messi',
        'Luis Suarez',
        'goals',
        {
            'penaltyKickGoals': 'penalty goals',
            'shotsOnTarget': 'shots on target',
            'shots': 'shots',
            'nonPenalty': 'non penalty goals',
            'yellowCards': 'yellow cards',
            'redCards': 'red cards',
        },
    ),
    ('Premier League Alisson Becker', 'David Raya', 'saves', {'cleanSheet': 'clean sheets'}),
    (
        'WNBA Caitlin Clark',
        'Angel Reese',
        'assists',
        {
            'fgp': 'field goal percentage',
            'ts': 'true shooting percentage',
            'efg': 'effective field goal percentage',
            'threep': 'three point percentage',
            'three': 'threes',
            'ftp': 'free throw percentage',
            'ft': 'free throws',
            'minutes': 'minutes',
            'points': 'points',
            '_scoring': 'scoring',
            'assists': 'assists',
            'rebounds': 'rebounds',
            'blocks': 'blocks',
            'steals': 'steals',
            'turnovers': 'turnovers',
            'games': 'games played',
            'dbl': 'double doubles',
            'clutch': 'clutch points',
        },
    ),
]


def cases():
    seen = set()
    for first, second, companion, terms in GROUPS:
        for key, term in terms.items():
            assert key not in seen
            seen.add(key)
            part = sports.scan(sports.clean(term))
            if key == 'hat':
                assert part['c'] == [['goals', '>=', 3]]
            else:
                assert key in part.get('_terms', []), (key, term)
            for basis in ('total', 'game'):
                special = key in ('dbl', 'hat', 'games')
                pair = term if special or term == companion else companion + ' and ' + term
                unit = ' per game' if basis == 'game' else ''
                prefix = 'total ' if basis == 'total' and not special else ''
                root = prefix + pair + unit + ' in 2024'
                replacement = (
                    first[: first.index(' ')] + ' ' + second
                    if not first.startswith('Premier League')
                    else 'Premier League ' + second
                )
                yield (
                    key,
                    basis,
                    first + ' ' + root,
                    'how many did ' + second + ' have',
                    replacement + ' ' + root,
                    special and basis == 'game',
                )
                if not special and companion != term:
                    yield (
                        key,
                        basis,
                        first + ' ' + prefix + companion + unit + ' in 2024',
                        term + ' too',
                        first + ' ' + root,
                        False,
                    )
    assert seen == sports.TERMS.keys(), seen ^ sports.TERMS.keys()


def read(text, prev=None):
    assert ask_route.wants(text, None, prev), 'NBA route'
    q = sports.check(sports.parse(text, prev)[0])
    q.pop('followed', None)
    return q


def run():
    assert ask_route.nba_ready() and len(sports.ENABLED) == len(sports.LABELS)
    counts = collections.Counter()
    misses = []
    for key, basis, first, follow, full, negative in cases():
        try:
            if negative:
                try:
                    read(first)
                except sports.Cannot:
                    counts['invalid basis refused'] += 1
                    continue
                raise AssertionError('invalid denominator accepted')
            prev = read(first)
            expected = read(full)
            actual = read(follow, prev)
            assert actual == expected, (actual, expected)
            assert expected.get('basis') == basis or key in ('hat', 'dbl'), expected
            counts['same'] += 1
        except Exception as e:
            misses.append((key, basis, first, follow, str(e)))
    print(len(sports.TERMS), 'terms', counts, 'misses', len(misses))
    for miss in misses:
        print(*miss)
    return bool(misses)


if __name__ == '__main__':
    sys.exit(run())
