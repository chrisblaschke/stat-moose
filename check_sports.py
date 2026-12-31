"""uv run python check_sports.py — compare summed games to published *season* lines.

ESPN /stats (college seasons include the postseason), MLB yearByYear, NHL
seasonTotals and ESPN domestic league /seasons/{year}/types/1/.../statistics/0.
These are separate reports, not totals from the game-log feed being checked.
"""
from sports import player

# League, player, season, games, counting stats. MLB uses MLBAM IDs; NHL uses NHL IDs.
CASES = [
    ('nfl', '3139477', 2024, 16, dict(passingYards=3928, passingTouchdowns=26, interceptions=11)),  # Mahomes
    ('nfl', '3043078', 2024, 17, dict(rushingYards=1921, rushingTouchdowns=16)),  # Henry
    ('nfl', '4262921', 2024, 17, dict(receptions=103, receivingYards=1533)),  # Jefferson
    ('nfl', '3122132', 2024, 17, dict(totalTackles=47, sacks=14)),  # Garrett
    ('mlb', '660271', 2023, 135, dict(hits=151, homeRuns=44)),  # Ohtani, batting
    ('mlb', '660271', 2023, 23, dict(outs=396, earnedRuns=46, strikeOuts=167)),  # Ohtani, pitching
    ('mlb', '592450', 2024, 158, dict(hits=180, homeRuns=58)),  # Judge
    ('mlb', '543037', 2023, 33, dict(outs=627, earnedRuns=61, strikeOuts=222)),  # Cole
    ('nhl', '8478402', 2024, 76, dict(goals=32, assists=100)),  # McDavid
    ('nhl', '8471214', 2024, 79, dict(goals=31, assists=34)),  # Ovechkin
    ('nhl', '8478048', 2024, 55, dict(goalsAgainst=141, shotsAgainst=1606, saves=1466)),  # Shesterkin
    ('wnba', '4433403', 2024, 40, dict(points=769, rebounds=227, assists=337)),  # Clark
    ('wnba', '3149391', 2024, 38, dict(points=1021, rebounds=451, assists=88)),  # Wilson
    ('wnba', '2998928', 2024, 38, dict(points=777, rebounds=323, assists=134)),  # Stewart
    ('cfb', '4688380', 2024, 13, dict(passingYards=4313, passingTouchdowns=39)),  # Ward
    ('cfb', '4890973', 2024, 14, dict(rushingYards=2601, rushingTouchdowns=29)),  # Jeanty
    ('cfb', '4685415', 2024, 13, dict(receivingYards=1258, receptions=96)),  # Hunter
    ('ncaam', '5041939', 2025, 37, dict(points=709, rebounds=277, assists=156)),  # Flagg
    ('ncaam', '4600663', 2024, 39, dict(points=983, rebounds=474, assists=79)),  # Edey
    ('ncaam', '5105854', 2025, 36, dict(points=567, rebounds=162, assists=313)),  # Smith
    ('ncaaw', '4433403', 2024, 39, dict(points=1234, rebounds=287, assists=346)),  # Clark
    ('ncaaw', '4433730', 2025, 38, dict(points=756, rebounds=168, assists=176)),  # Bueckers
    ('ncaaw', '5175946', 2025, 33, dict(points=789, rebounds=224, assists=113)),  # Watkins
    ('soccer', '45843', 2024, 19, dict(totalGoals=20, goalAssists=16)),  # Messi, MLS
    ('soccer', '253989', 2024, 31, dict(totalGoals=22, goalAssists=3)),  # Haaland, Premier League
    ('soccer', '173896', 2024, 38, dict(totalGoals=29, goalAssists=18)),  # Salah, Premier League
]

if __name__ == '__main__':
    checks = 0
    for sport, pid, year, n, expected in CASES:
        ty = 0 if sport in ('cfb', 'ncaam', 'ncaaw') else 2
        data = player(sport, pid, 'season', season=year, ty=ty)
        games = data['games']
        if sport == 'mlb':
            role = 'pitching' if 'outs' in expected else 'hitting'
            games = [g for g in games if g['role'] == role]
        name = data['bio']['name']
        actual = {k: sum(g['v'][k] for g in games) for k in expected}
        print(sport, year, name, len(games), actual)
        assert len(games) == n and actual == expected, (name, n, expected)
        checks += len(expected) + 1
    print(f'{checks} exact matches across {len(CASES)} season lines.')
