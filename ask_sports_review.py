"""Regression checks for the three rounds of review. Run: uv run python ask_sports_review.py

No NBA database needed. Live standings/schedules use the 2026 season from
review; the soccer and Texas records can change as that season progresses.
"""

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import ask
import ask_sports as a
import ask_route
import sports
import espn


def retry():
    # Simulate a transient failure with no games: no row can carry a partial flag.
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(espn, 'CACHE', Path(tmp)),
        patch.object(sports, 'fetch', return_value={'events': {}}),
        patch.object(sports, 'fill_cfb', side_effect=[OSError('offline'), None]) as fill,
    ):
        for _ in range(2):
            try:
                sports.season_rows('cfb', '1', 2018, 0, {}, {})
            except OSError:
                pass
        return fill.call_count == 2, f'{fill.call_count} attempts'


def keeper():
    game = dict(id='1', d='2024-09-01', s=2024, v=dict(minutes=90, saves=5, cleanSheet=1, goalsConceded=0))
    d = dict(bio=dict(name='Keeper', pos='GK'), year=2024, sport='soccer', games=[game], notes=[])
    q = dict(kind='stat', sport='soccer', players=['1'], basis='rate', unit='per 90', year=2024, ty=2, m=[], c=[])
    with patch.object(a, 'load_player', return_value=d), patch.object(sports, 'bio', return_value=d['bio']):
        r = a.answer(query=q)
    return r['ok'] and r['tables'][0]['rows'][0][3:] == ['5.00', '1.00', '0.00'], r['sentence']


def nba_switch():
    # Exercise the real parser boundary, not a particular NBA database build.
    prev = a.answer('Mahomes passing yards 2024')['query']

    class Parsed(Exception):
        pass

    with (
        patch.object(ask.S, 'load'),
        patch.object(ask.S, 'names', create=True),
        patch.object(ask, 'Parser') as parser,
        patch.object(ask, 'unsure', return_value={}),
    ):
        parser.return_value.parse.side_effect = Parsed
        try:
            ask.answer('Luka points', prev=prev)
        except Parsed:
            pass
        args = parser.return_value.parse.call_args
        return bool(args and args.args[1] is None), str(args)


def query(text, prev=None):
    if prev:
        prev = a.answer(prev)['query']
    if not ask_route.wants(text, None, prev):
        return dict(nba=True, ok=False, sentence='routed to NBA')
    return a.answer(text, prev=prev)


def alt(r):
    return [o['q']['players'] for c in r['chips'] if c['k'] == 'sport' for o in c['o']]


def rows(r):
    return r['tables'][0]['rows']


def rookie(r):
    page = r['open']
    for side in 'ab':
        d = sports.player('wnba', page[side].split(':')[1], page['mode'], page['n'], page['s' + side], page['ty'], box=True)
        if [g for g in d['games'] if page.get('over', {}).get(side + g['id'], True)] != d['games'][:5]:
            return False
    return True


def cases():
    yield 'Tyrese Maxey field goal percentage in the 4th quarter', lambda r: r.get('nba')
    yield 'switch to Luka points', nba_switch
    yield 'How many games did Caitlin Clark score at most 10 points in 2024?', '6 games with at most 10 points'
    yield (
        'Aaron Judge longest hitting streak',
        'longest streak with at least 1 hit as a hitter over their career was 14 games',
    )
    yield 'longest point streak by Nathan MacKinnon', 'longest streak with at least 1 point over their career was 20 games'
    yield (
        'Caitlin Clark 20+ points first 3 games in June 2024',
        lambda r: len(rows(r)) == 1 and rows(r)[0][0] == '2024-06-07',
    )
    yield 'Caitlin Clark games with 20+ points per 36 minutes in 2024', False
    yield 'Texas football record 2026', lambda r: rows(r)[0][1:3] == ['11', '3']
    yield 'Texas football schedule 2026', lambda r: len(rows(r)) == 15 and rows(r)[0][0] == '2026-09-05'
    yield 'Who has the most NFL career receiving touchdowns per game?', False
    yield (
        'Best record in MLB on July 4 2025',
        'Dodgers topped the MLB standings as of July 4, 2025 with 56 wins and 33 losses',
    )
    yield (
        'Who had the fifth most MLB home runs in 2024?',
        lambda r: rows(r) == [[5, n, '39'] for n in ('Marcell Ozuna', 'José Ramírez', 'Brent Rooker')],
    )
    yield 'MLB career home runs leaders in 1950', False
    yield (
        'what about assists',
        lambda r: r['query']['m'] == ['goalAssists'] and rows(r)[0][-1] == '16',
        'Messi MLS goals 2024',
    )
    yield 'Caitlin Clark 2024 games with 5+ clutch points', '5 games with at least 5 clutch points'
    yield (
        'Caitlin Clark longest streak of 10+ points at home 2024',
        'longest streak with at least 10 points at home in 2024 was 14 games',
    )
    yield 'Caitlin Clark vs Angel Reese first 5 games of rookie season', rookie
    yield 'Top 5 Premier League points 2024-25', False
    yield 'Who led NHL in penalty minutes in 2023-24?', lambda r: rows(r)[0][-1] == '153'
    yield 'Derrick Henry rushing yards', lambda r: alt(r) == [['546368']]
    yield 'Tom Brady passing yards', lambda r: not alt(r)
    yield 'How many games did Aaron Judge play with a hit in 2024?', '113 games with at least 1 hit'
    yield 'Who won the 2024 College Football Playoff National Championship?', 'Ohio State'
    yield (
        'Aaron Judge 2024 most plate appearances in a game',
        'highest single-game mark as a hitter in 2024 was 6 plate appearances',
    )
    yield 'retry after incomplete CFB season', retry
    yield 'keeper per 90 with no outfield statistics', keeper
    yield 'Arsenal record 2026', lambda r: 'Arsenal had 11 wins, 1 loss and 5 draws' in r['sentence']
    yield 'Caitlin Clark top games with the fewest turnovers in 2024', 'lowest single-game mark in 2024 was 2 turnovers'
    for prev in ('Caitlin Clark assists 2024', None):
        yield 'Who scored at least 20 points in the WNBA in 2024?', False, prev
    yield 'How many points did Caitlin Clark average per 36 minutes in 2024?', '19.6 points per 36'
    yield 'Who had the best season ERA in MLB in 2024?', 'Chris Sale had the lowest ERA among MLB pitchers at 2.38'
    yield 'What team was the 2024 Heisman Trophy winner on?', False

    # Same failure modes: transitions, ambiguous game filters and tie boundaries.
    yield 'What about Luka points per game?', lambda r: r.get('nba'), 'Caitlin Clark assists 2024'
    yield (
        'What about strikeouts?',
        lambda r: r['query']['role'] == 'pitching' and rows(r)[0][-1] == '167',
        'Shohei Ohtani pitching ERA in 2023',
    )
    yield (
        'what about touchdowns',
        lambda r: r['query']['m'] == ['passingTouchdowns', 'rushingTouchdowns'] and rows(r)[0][-2:] == ['26', '2'],
        'Mahomes passing yards 2024',
    )
    yield 'What about her career?', False, 'Caitlin Clark assists at home 2024'
    yield 'what about assists for the season?', False, 'Caitlin Clark assists in June 2024'
    yield 'What about July?', False, 'Caitlin Clark assists in June 2024'
    yield 'WNBA assists in 2025', False, 'Caitlin Clark assists 2024'
    yield (
        'Aja Wilson total points in 2024',
        lambda r: rows(r)[0][-1] == '1,021' and 'home' not in r['query'],
        'Caitlin Clark assists on the road 2025',
    )
    yield (
        'Derrick Henry college rushing yards 2015',
        lambda r: r['query']['players'] == ['546368'] and rows(r)[0][-1] == '2,219',
    )
    yield 'Caitlin Clark games with assists 2024', False
    yield 'How many games did Judge play with 6+ hits in 2024?', '0 games with at least 6 hits'
    yield (
        'Caitlin Clark current streak of 10+ points at home in 2024',
        'current streak with at least 10 points at home in 2024 was 14 games',
    )
    yield 'Who had the sixth most MLB home runs in 2024?', False
    yield 'Top 5 MLB home runs 2024', lambda r: [row[0] for row in rows(r)] == [1, 2, 3, 4, 5, 5, 5]
    yield (
        'Caitlin Clark games with at least 10 points and at most 2 turnovers in 2024',
        '2 games with at least 10 points and at most 2 turnovers',
    )
    yield 'Caitlin Clark lowest and highest points in 2024', False

    # Second review: compatible follow-ups and the boundary between game
    # count language and compound statistics.
    yield 'Assists instead', '8.6 assists per 36 min', 'Caitlin Clark points per 36 minutes in 2024'
    yield (
        'How many games with 1+ power play goals did Connor McDavid have in 2024?',
        '7 games with at least 1 power play goal',
    )
    yield 'How many games with a triple-double did Caitlin Clark have in 2024?', '2 games with a triple-double'
    yield 'How many games with a double-double did Caitlin Clark have in 2024?', '14 games with a double-double'
    yield 'How many games with a hat trick did Connor McDavid have in 2024?', '0 games with at least 3 goals'
    yield 'How many points did Caitlin Clark score in games played at home in 2024?', '418 points'
    yield 'Same in 2025', lambda r: r['query']['year'] == 2025 and rows(r)[0][-1] == '115', 'Caitlin Clark assists 2024'

    # Third review: answer checks complement the full-query grid.
    yield 'Aaron Judge games played with a hit in 2024', '113 games with at least 1 hit'
    yield 'How many games with a passing touchdown did Mahomes have in 2024?', '14 games with at least 1 passing touchdown'
    yield 'How many games with a homer did Judge have in 2024?', '53 games with at least 1 home run'
    yield 'How many games with a steal did Caitlin Clark have in 2024?', '26 games with at least 1 steal'
    yield 'How many home games did Caitlin Clark play in 2024?', 'played 20 games'
    yield (
        'Same for Angel Reese in 2024',
        'Angel Reese averaged 2.45 turnovers per 36 minutes in 34 games',
        'Caitlin Clark turnovers per 36 minutes in 2024',
    )
    yield (
        'What about plate appearances?',
        '704 plate appearances',
        'Aaron Judge home runs per 600 plate appearances in 2024',
    )
    yield 'What about minutes?', '1,416 minutes', 'Caitlin Clark points per 36 minutes in 2024'
    yield (
        'What about passing attempts?',
        '581 passing attempts',
        'Patrick Mahomes passing yards per 100 passes in 2024',
    )

    # Routed follow-ups, joined game clauses and tournament coverage.
    yield 'What about games played in 2025?', 'played 13 games', 'Caitlin Clark assists per game 2024'
    yield 'What about Caitlin Clark college points in 2024?', '1,234 points in 39 games', 'Caitlin Clark WNBA points in 2024'
    yield 'Caitlin Clark total points in games with a steal and a block in 2024', '154 points in 8 games'
    yield 'Caitlin Clark total points in games with blocks in 2024', False
    yield 'Number of home runs for Aaron Judge in 2024', '58 home runs'
    yield 'In games played at home in 2024, how many points did Caitlin Clark score?', '418 points'
    yield 'Caitlin Clark games played and points in 2024', lambda r: rows(r)[0][1:] == [40, 'Total', '769']
    yield 'What about at home?', '418 points', 'Caitlin Clark total points in 2024'
    # A full name read exactly by the NBA reader starts its own question.
    yield 'And Zach Edey?', lambda r: r.get('nba'), 'Braden Smith NCAAM assists in 2024'
    yield 'Zach Edey NCAAM assists 2024', '79 assists in 39 games', 'Braden Smith NCAAM assists in 2024'
    for wording in ('What about Victor Wembanyama?', 'Same for Kobe Bryant?'):
        yield (
            wording,
            lambda r: r.get('nba'),  # an NBA-only name starts a new question
            'Braden Smith NCAAM points 2024',
        )
    yield 'Haaland Champions League goals 2022-23', '12 goals in 11 games'
    yield 'Messi goals against France in the 2022 World Cup final', '2 goals in 1 game'
    yield 'Will Howard college football passing yards including playoffs 2024', '4,010 passing yards in 16 games'
    yield 'Derrick Henry college CFP games with 1+ rushing touchdowns in 2015', '2 games with at least 1 rushing touchdown'

    # G is the selection count, not a metric to divide by minutes or games.
    yield (
        'Caitlin Clark games played with a steal, a block and an assist in 2024',
        '8 games with at least 1 steal, 1 block, and 1 assist',
    )
    yield 'What about the number of assists?', '337 assists', 'Caitlin Clark points per game in 2024'
    yield 'Caitlin Clark games played and points per game in 2024', lambda r: rows(r)[0][1:] == [40, 'Per game', '19.2']
    yield 'What about in June 2025?', '88 points in 5 games', 'Caitlin Clark points in 2024'
    yield 'Alex Ovechkin games played in 2024', 'played 79 games'
    yield (
        'Caitlin Clark longest streak of games played with 10+ points in 2024',
        'longest streak with at least 10 points in 2024 was 25 games',
    )
    for subject in ('', 'Caitlin Clark '):
        yield f'What about {subject}against the Aces?', '55 points in 4 games', 'Caitlin Clark points in 2024'

    # Locked-test review: verify selected rows and answers as well as the
    # generated grid's parser-level assertions.
    yield 'Ovi games where he scored and assisted in 2024', '7 games with at least 1 goal and 1 assist'
    yield 'How many runs did Judge drive in during home games in 2024?', '71 RBI'
    yield (
        'Breanna Stewart fifth season points',
        # The 17 points in the Commissioner's Cup final aren't regular-season points.
        lambda r: '569 points in 28 games' in r['sentence'] and '2021, season 5' in ' '.join(r['notes']),
    )
    yield (
        'Haaland goals in his second Premier League season',
        lambda r: '27 goals' in r['sentence'] and '2023, season 2' in ' '.join(r['notes']),
    )
    yield 'Will Howard 2024 regular season plus bowls passing yards', '3,468 passing yards in 14 games'
    yield 'Caitlin Clark last season 20+ point games', '4 games with at least 20 points'
    yield 'Bo Nix bowl game passing touchdowns since 2022', '7 passing touchdowns in 2 games'
    yield (
        'Messi goals in the 2022 World Cup',
        lambda r: r['ok'] and not any('home' in opt['q'] for chip in r['chips'] for opt in chip['o']),
    )
    yield 'When did Tom Brady win the Super Bowl?', '2001, 2003, 2004, 2014, 2016, 2018, 2020'

    yield 'Will Howard college football passing yards including the 2024 playoffs', '4,010 passing yards in 16 games'
    yield 'Caitlin Clark games with 20 points, June 1, 2024', '0 games with at least 20 points on June 1, 2024'
    yield 'And June 7, 2024?', '30 points in 1 game on June 7, 2024', 'Caitlin Clark points in 2024'
    yield 'When did Aaron Judge hit a home run in 2024?', False
    yield 'Emiliano Martinez goals against in the 2022 World Cup', '8 goals conceded'
    yield 'Caitlin Clark most games played in 2024', False
    yield (
        'In games with a steal, how many points did Caitlin Clark score in 2024?',
        '506 points in 26 games with at least 1 steal',
    )
    yield 'How often did Caitlin Clark have 20+ points in 2024?', '19 games with at least 20 points'
    yield (
        'What about goals against France?',
        '2 goals in 1 game against France in the 2022 FIFA World Cup',
        'Messi goals in the 2022 World Cup',
    )
    yield 'Shohei Ohtani vs Aaron Judge strikeouts in 2024', lambda r: rows(r)[0][-1] == '162' and rows(r)[2][-1] == '171'
    yield 'Ovi goals scored per game in 2024', '0.39 goals per game in 79 games'
    yield 'How many games did Ovi score no goals in 2024?', '54 games with exactly 0 goals'
    yield (
        'How many hits did Aaron Judge have in games where he homered in 2024?',
        '98 hits in 53 games with at least 1 home run',
    )
    yield (
        'How many consecutive games did Aaron Judge homer in 2024?',
        'longest streak with at least 1 home run as a hitter in 2024 was 5 games',
    )

    yield (
        'How many touchdowns did Derrick Henry score in 2024?',
        lambda r: '18 touchdowns' in r['sentence'] and 'rushing and receiving' in r['sentence'],
    )
    yield 'Mahomes touchdowns 2024', '26 passing touchdowns and 2 rushing touchdowns'
    yield 'Jayden Daniels passing yards per game as a rookie', '209.9 passing yards per game'
    yield 'Sidney Crosby multi goal games 2023-24', '9 games with at least 2 goals'
    yield 'Aaron Judge multi-hit games 2024', '55 games with at least 2 hits'
    yield 'Aaron Judge multi-homer games 2024', '5 games with at least 2 home runs'
    yield 'Derrick Henry multi-touchdown games 2024', '5 games with at least 2 touchdowns'
    for start, winner, value in [(2000, 'Barry Bonds (2001)', '73'), (2022, 'Aaron Judge (2022)', '62')]:
        yield f'Most home runs in a season since {start}', lambda r, w=winner, v=value: rows(r)[0] == [1, w, v]

    yield 'How many goals per game did Ovi score in 2024?', '0.39 goals per game in 79 games'
    yield (
        'Josh Allen passing yards in games where he threw for at least 2 touchdowns in 2024',
        '2,585 passing yards in 10 games with at least 2 passing touchdowns',
    )
    yield 'Bo Nix college last playoff game in 2023', False
    yield 'Bo Nix college first 3 regular season games passing yards in 2023', '893 passing yards in their first 3 games'
    yield (
        'Second most home runs in a season',
        lambda r: 'ranked second' in r['sentence'] and 'record' not in r['sentence'] and rows(r)[0][-1] == '70',
    )
    yield 'How many games has Aaron Judge homered in 2024?', '53 games with at least 1 home run'
    yield (
        'How many games in a row did Aaron Judge homer in 2024?',
        'longest streak with at least 1 home run as a hitter in 2024 was 5 games',
    )
    yield 'How often did Caitlin Clark score 20 in 2024?', '19 games with at least 20 points'
    yield 'Caitlin Clark season low in 2024', '3 points on June 2, 2024'

    yield 'How many assists did Caitlin Clark record in 2024?', '337 assists'
    yield 'Cam Ward college total touchdowns 2024', '44 total touchdowns'
    yield 'Cam Ward regular season college total TDs 2024', '41 total touchdowns'
    yield 'Cam Ward college bowl total TDs 2024', '3 total touchdowns'
    yield 'Cam Ward college total TDs on October 26 2024', '1 total touchdown'
    yield 'Josh Allen passing yards vs Kansas City Chiefs in 2024', '262 passing yards'
    yield 'Mahomes passing yards in his last game vs Steelers 2024', '320 passing yards'
    yield 'How many total touchdowns did Josh Allen throw in 2024?', '28 passing touchdowns'
    yield 'How many total touchdowns did Josh Allen score in 2024?', '13 touchdowns'
    yield 'Josh Allen total TDs in 2024', '41 total touchdowns'
    yield 'Yankees vs Dodgers last meeting 2024', lambda r: rows(r)[0][0] == '2024-10-30' and 'lost 6–7' in r['sentence']
    yield 'Josh Allen touchdown passes and total touchdowns in 2024', '28 passing touchdowns and 41 total touchdowns'
    yield 'Mahomes vs Josh Allen total touchdowns since 2024', lambda r: len(r['open']['over']) == 190
    yield 'Ashton Jeanty rushing yards vs Oregon in 2024', '192 rushing yards'
    yield 'How many TDs at home?', '17 passing touchdowns', 'Josh Allen passing yards in 2024'
    yield 'Same stats for Patrick Mahomes', '3,928 passing yards', 'Josh Allen passing yards in 2024'
    yield (
        'What about Connor Hellebuyck goals against average in 2024-25?',
        'goals against average of 2.00',
        'Josh Allen passing yards in 2024',
    )
    yield 'Sue Bird career assists', '3,234 assists in 580 games'
    yield 'Sue Bird assists 2002', '191 assists in 32 games'
    yield (
        'Tina Charles rebounds by season',
        lambda r: any(str(row[0]) == '2012' and row[1:3] == [33, '345'] for row in rows(r)),
    )
    yield 'Frank Gore career rushing yards', 'Incomplete log:'
    yield 'Ichiro hits 2004', '262 hits'
    yield 'Luton Town record 2023-24', '6 wins, 24 losses and 8 draws'
    for text, club in [
        ('Toronto Leafs', 'Toronto Maple Leafs'),
        ('San Francisco Niners', 'San Francisco 49ers'),
        ('New England Pats', 'New England Patriots'),
        ('New York Yanks', 'New York Yankees'),
    ]:
        yield text + ' record 2024', club
    for text in ('LeBron James stats vs Spurs', 'Lakers vs Spurs record', 'What about points against the Mavericks?'):
        yield text, lambda r: r.get('nba'), 'Haaland goals 2024'
    yield 'Jordan points', lambda r: r.get('nba'), 'Josh Allen passing yards 2024'
    yield 'Curry 3s', lambda r: r.get('nba'), 'Aaron Judge home runs 2024'
    yield 'Chargers Jaguars playoff game 2022 season final score', 'Jacksonville Jaguars 31'
    yield 'Blue Jays Mariners game 7 score 2025', 'Toronto Blue Jays 4'
    yield '2019 Stanley Cup Final game 7 score', 'St. Louis Blues 4'
    yield 'Boise State Oklahoma Fiesta Bowl score 2007', 'Boise State Broncos 43'
    yield 'App State Michigan 2007 score', 'Appalachian State Mountaineers 34'
    yield 'UMBC Virginia score 2018', 'UMBC Retrievers 74'
    yield 'World Cup 2026 final score', 'Spain 1, Argentina 0'
    yield 'What was the 2022 World Cup final score?', 'Argentina won 4–2 on penalties'
    yield 'What was the World Cup 2022 final score?', 'Argentina won 4–2 on penalties'
    yield 'Spurs Premier League record 2024', 'Tottenham Hotspur'
    yield 'Spurs EPL standings', 'Tottenham Hotspur'
    yield 'Corey Seager hits with the Rangers', 'Texas Rangers'
    yield 'Corey Seager MLB hits with the Rangers', 'Texas Rangers'
    for name, metric in [('Connor McDavid', 'goals'), ('Caitlin Clark', 'points')]:
        yield (
            f'How many {metric} did {name} score 2020-2024',
            lambda r: r.get('ok') and r['query'].get('from_year') == 2020 and r['query'].get('to_year') == 2024,
        )
    yield 'Giants Cardinals 2014 playoff game 5 score', 'San Francisco Giants 6'
    yield 'Giants Cardinals 2014 score', lambda r: not r['ok'] and 'Which league' in r['sentence']
    yield 'Jets Panthers 2025 Stanley Cup Final game 7 score', False
    yield 'Oilers Panthers 2023-24 game 7 score', 'Florida Panthers 2'
    yield '2023-24 Stanley Cup Final game 7 score', 'Florida Panthers 2'
    yield (
        'Nathan MacKinnon home vs away points 2023-24',
        lambda r: {z[0]: z[2] for z in rows(r)} == {'Home': '89', 'Away': '51'},
    )
    yield (
        'Derrick Henry or Nick Chubb more rushing yards 2022',
        lambda r: '1,538 rushing yards' in r['sentence'] and '1,525 rushing yards' in r['sentence'],
    )
    yield 'Everton last 5 games', lambda r: len(rows(r)) == 5 and r['query'].get('team') == 'Everton'
    yield 'Arsenal last 5 games', lambda r: len(rows(r)) == 5 and r['query'].get('team') == 'Arsenal'
    yield 'Yankees last 10 games', lambda r: len(rows(r)) == 10 and r['query'].get('team') == 'New York Yankees'
    yield 'Luton Town past 5 matches', lambda r: len(rows(r)) == 5 and r['query'].get('team') == 'Luton Town'
    yield 'Yankees past 5 results', lambda r: len(rows(r)) == 5 and r['query'].get('team') == 'New York Yankees'
    yield 'Who won the 2019 World Cup?', 'United States won the 2019 FIFA Women’s World Cup'
    yield 'Who won the 2018 World Cup?', 'France won the 2018 FIFA World Cup'
    yield 'Tony Gwynn career average', lambda r: r['sentence'].startswith('Tony Gwynn recorded a batting average of .338')
    yield 'MLS standings 2024', lambda r: rows(r)[0][0] == 'Inter Miami CF' and rows(r)[0][-1] == '74'
    yield 'blocks?', '1.9 blocks per game in 2022', 'who led the wnba in steals 2022'
    yield 'assists', 'assists by season', 'Bukayo Saka goals by season'
    yield 'how about 2023', 'at least 30 points in 2023', 'Aja Wilson 30 point games 2024'
    yield 'Rangers home record 2024-25', '19 wins, 19 losses and 3 overtime losses'
    yield 'Arsenal home record 2024-25', '11 wins, 2 losses and 6 draws'
    yield 'Inter Miami record 2024', '22 wins, 4 losses and 8 draws'
    yield 'longest field goal ever', '68-yard field goal'
    yield (
        'vs trevor hoffman',
        lambda r: '652 saves' in r['sentence'] and '601 saves' in r['sentence'],
        'Mariano Rivera career saves',
    )
    yield 'Frank Gore rushing yards each season', lambda r: any('2016 (incomplete)' in str(row[0]) for row in rows(r))
    yield 'Messi La Liga goals by season', lambda r: any('2011-12 (incomplete)' in str(row[0]) for row in rows(r))
    yield 'Who won the Champions League last year?', lambda r: r['query']['year'] == a.today().year - 2
    yield 'Bo Nix passing yards vs Washington in 2023', '576 passing yards in 2 games against Washington Huskies'
    yield 'Mahomes vs Kansas in 2016', '277 passing yards'
    for players in ['Ashton Jeanty vs Cam Ward', 'Cam Ward vs Ashton Jeanty']:
        yield (
            players + ' touchdowns in 2024',
            lambda r: 'Jeanty had 30 touchdowns' in r['sentence'] and 'Ward had 5 touchdowns' in r['sentence'],
        )
    yield 'Zach Edey ppg 2025-26', lambda r: r.get('nba'), 'Zach Edey points in 2023-24'
    yield 'Stephen Curry career points', lambda r: r.get('nba'), 'Steph Curry career points at Davidson'
    yield 'Reggie Jackson points 2024', lambda r: r.get('nba'), 'Reggie Jackson MLB home runs 1977'
    yield 'Patrick Mahomes passing yards in 2024', '3,928 passing yards', 'Mahomes CFB passing yards 2016'
    yield 'Where does Jokic rank in assists?', lambda r: r.get('nba'), 'Josh Allen passing yards 2024'
    yield 'Most points against OKC', lambda r: r.get('nba'), 'Josh Allen passing yards 2024'
    yield 'NHL standings 2024', lambda r: [z[0] for z in rows(r)[3:5]] == ['Winnipeg Jets', 'Florida Panthers']
    yield 'WNBA standings 2024', lambda r: [z[0] for z in rows(r)[8:10]] == ['Washington Mystics', 'Chicago Sky']
    yield (
        'SEC NCAAM standings 2024',
        lambda r: [z[0] for z in rows(r)[1:4]] == ['Kentucky Wildcats', 'Auburn Tigers', 'Alabama Crimson Tide'],
    )
    yield (
        'Champions League standings 2023-24',
        lambda r: all(
            [int(z[-1]) for z in tab['rows']] == sorted((int(z[-1]) for z in tab['rows']), reverse=True)
            for tab in r['tables']
        ),
    )


def run():
    failed = []
    for i, (text, expected, *ctx) in enumerate(cases(), 1):
        if sys.argv[1:] and str(i) not in sys.argv[1:]:
            continue
        try:
            if expected in (retry, keeper, nba_switch):
                ok, detail = expected()
            else:
                r = query(text, *ctx)
                detail = r['sentence']
                if expected is False:
                    ok = (
                        not r['ok']
                        and not r.get('nba')
                        and bool(r.get('suggestions'))
                        and 'couldn’t verify that answer' not in detail
                    )
                elif isinstance(expected, str):
                    ok = r['ok'] and expected in detail
                else:
                    ok = expected(r)
        except Exception as exc:
            ok = False
            detail = f'{exc!r} {locals().get("detail", "")}'
        if not ok:
            failed.append(i)
        print(i, 'ok' if ok else 'FAIL', text, ':', detail[:140])
    print('Failed:', failed)
    return bool(failed)


if __name__ == '__main__':
    sys.exit(run())
