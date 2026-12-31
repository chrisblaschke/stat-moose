"""A repeatable, offline comparison in the same format as a saved matchup."""
import json
import math
from datetime import date, timedelta
from random import Random


HEADER = '''<header id="top"><div style="display:flex;justify-content:space-between;padding:0 var(--gap)">
<p><b>Stat Moose demo</b><br><small>Fictional players and stats</small></p>
<span class="jump mut" style="margin:0">Try switching from per game to per 36 minutes. Does the lead change?</span>
<a href="https://github.com/chrisblaschke/stat-moose/blob/main/docs/DATA.md" target="_blank" rel="noopener noreferrer">Set up live data ↗</a>
</div></header>'''

# Box score order matches engine.facts and static/app.js, followed by pace, TS%, ORtg and eFG%.
LEAGUE = [42, 89, 13, 36, 17, 22, 11, 33, 26, 8, 5, 14, 19, 114, 100, .578, 114, .545]
OPPONENTS = 'BAY RID OAK LAK FIN GLN PNE FAL WLD CAP'.split()
GAMES = 2 * len(OPPONENTS)


def _court(rng, minutes):
    """Team and opponent box scores for one stint on or off the floor."""
    poss = round(minutes * 2.1)
    boxes = []
    for _ in range(2):
        orb, tov, fta = (round(poss * rate) for rate in (.11, .14, .23))
        fga = poss + orb - tov - round(.44 * fta)
        threes = round(fga * .4)
        fg3 = round(threes * rng.uniform(.25, .49))
        fg = fg3 + round((fga - threes) * rng.uniform(.46, .65))
        ft = round(fta * rng.uniform(.68, .92))
        boxes.append([fg, fga, fg3, threes, ft, fta, orb, 0, round(.62 * fg),
                      round(.08 * poss), round(.05 * poss), tov, round(.19 * poss), 2 * fg + fg3 + ft])
    for team, other in (boxes, boxes[::-1]):
        team[7] = other[1] - other[0] - other[6]
    return [*boxes, [poss, poss]]


def _segment(rng, guard, minutes, duration):
    """A perimeter playmaker and a forward who does most of his scoring inside."""
    on, off = _court(rng, minutes), _court(rng, duration - minutes)

    def count(rate):
        return round(minutes / 36 * rate * rng.uniform(.45, 1.55))

    zones = [count(n) for n in ([4, 3, 3, 9] if guard else [8, 4, 3, 4])]
    makes, shots = [0] * 4, []
    ranges = [(0, 3, .68), (4, 9, .44), (10, 21, .42), (24, 27, .39 if guard else .33)]
    for i, (lo, hi, pct) in enumerate(ranges):
        for _ in range(zones[i]):
            angle, radius = rng.uniform(-1.45, 1.45), rng.uniform(lo, hi)
            x, y = round(25 + radius * math.sin(angle)), round(radius * math.cos(angle))
            made = int(rng.random() < pct)
            makes[i] += made
            shots.append([max(1, min(x, 49)), y, made, int(i == 3)])
    fg, fta = sum(makes), count(5 if guard else 7)
    ft = sum(rng.random() < (.87 if guard else .74) for _ in range(fta))
    ast = count(8 if guard else 4)
    p = [fg, sum(zones), makes[3], zones[3], ft, fta, count(1 if guard else 3), count(4 if guard else 8),
         ast, count(1.6 if guard else 1), count(.45 if guard else 1.6), count(3), count(2), 2 * fg + makes[3] + ft]
    assisted_threes = round(ast * .4)
    return dict(p=p, sec=minutes * 60, tsec=duration * 60, on=on, off=off, z=zones, zm=makes, sh=shots,
                a=[2 * ast + assisted_threes, assisted_threes, round(ast * .4)], c=[0] * 9,
                m=[fg, round(fg * (.66 if guard else .42)), round(zones[3] / 5), round(makes[0] * (.1 if guard else .4))])


def _player(rng, guard):
    if guard:
        bio = dict(name='Eli Mercer', pos='PG', height='6′ 3″', weight='192 lb', dob='8/6/2004', draft='2024, pick 7')
        team, year = 'HBR', 2024
        exits = {4: ('inj', 'Left with a sprained ankle', 11), 5: ('pull', 'Minutes limit', 19)}
    else:
        bio = dict(name='Jonas Vale', pos='PF', height='6′ 9″', weight='235 lb', dob='15/3/2005', draft='2025, pick 4')
        team, year = 'SUM', 2025
        exits = {12: ('pull', 'Foul trouble', 21)}
    bio.update(id=team, last=bio['name'].split()[-1], honors=[])
    games = []
    for i in range(GAMES):
        tag, why, minutes = exits.get(i, ('', '', rng.randint(32, 38) if guard else rng.randint(29, 35)))
        main = _segment(rng, guard, minutes, 48)
        score = [main['on'][j][13] + main['off'][j][13] for j in range(2)]
        late = _segment(rng, guard, 0, 0)
        if abs(score[0] - score[1]) >= 16 and not tag:
            tag, why = 'blow', 'Sat out the final four minutes'
            # Separate the last four minutes without changing the final score.
            late = _segment(rng, guard, 0, 4)
            main['tsec'] -= late['tsec']
            main['off'] = [[a - b for a, b in zip(full, end)] for full, end in zip(main['off'], late['off'])]
        if not tag and abs(score[0] - score[1]) <= 6:
            shots = rng.sample(main['sh'], 2)
            fg, threes = sum(s[2] for s in shots), sum(s[2] * s[3] for s in shots)
            main['c'][:5] = [2 * fg + threes, len(shots), sum(s[3] for s in shots), fg, threes]
        bpm = round(rng.gauss(3, 5), 1)
        leg, opponent = divmod(i, len(OPPONENTS))
        games.append(dict(id=str(i), tm=team, opp=OPPONENTS[opponent], h=i % 2 == leg,
                          d=str(date(year, 10, 22) + timedelta(days=i * 2)), s=year + 1, min=minutes, sc=score,
                          tag=tag, why=why, pbp=True, seg=[main, late], bpm=[bpm, bpm]))
    return dict(bio=bio, games=games)


def page(template: str) -> str:
    # Fixed samples with a close result: switching to per 36 minutes flips the leader.
    data = dict(demo=True, mode='first', n=GAMES, ty=2, lg={2025: LEAGUE, 2026: LEAGUE},
                a=_player(Random(42), guard=True), b=_player(Random(941), guard=False))
    blob = json.dumps(data, separators=(',', ':')).replace('<', r'\u003c')
    return template.replace('<header id="top" hidden></header>', HEADER).replace('window.DATA=null', 'window.DATA=' + blob)
