"""Run `uv run python check_reasons.py [dev|hold|tags]` with network access.

Each player-season: take the two shortest nights, most fouls (shortest
breaks ties), largest absolute margin, shortest close (<=8) game and
midpoint, without replacement. Enriched challenge set, NOT prevalence.
Gold from ESPN/AP game reports at https://www.espn.com/nba/recap/_/gameId/{id}
plus substitutions/box score. A last-second foul-out isn't a shortened game.
Prioritize actual exits, then documented restrictions/benchings over blowouts.
"""
import collections
import sys

import engine
import espn
import reasons

# (ESPN player ID, season ending year): {game ID: label}, '-' means no unusual exit.
DEV = {
    ('3059318', 2023): {  # Embiid: calf, starters rested, OT foul-out, early night, two finishes
        '401469242': 'inj', '401468767': 'blow', '401468511': 'pull',
        '401469202': 'blow', '401468239': '-', '401468837': '-',
    },
    ('1966', 2018): {  # James: playoff rest, rout, 4th foul, sat out Q4, two finishes
        '400975966': 'pull', '400974993': 'blow', '400975543': 'pull',
        '400975361': 'blow', '400975204': '-', '400975392': '-',
    },
    ('5104157', 2024): {  # Wembanyama: starters sat, rout, fouled out with 8.8s left, rout, foul trouble, return
        '401585169': 'blow', '401584774': 'blow', '401584944': '-',
        '401584727': 'blow', '401584701': 'pull', '401585222': '-',
    },
    ('3992', 2013): {  # Harden: fever, reserves took over, played late, rested Q4, two finishes
        '400277873': 'inj', '400278799': 'pull', '400278295': '-',
        '400278385': 'blow', '400278931': '-', '400278327': '-',
    },
}
HOLD = {
    ('3202', 2017): {  # Durant: knee, rout, foul trouble, rout, rested for playoffs, finished
        '400900295': 'inj', '400899756': 'blow', '400899888': 'pull',
        '400900128': 'blow', '400900589': 'pull', '400899899': '-',
    },
    ('3112335', 2022): {  # Jokic: knee, rout, 4th foul, rout, ejected at 6:09 (NBA game 0022100411), OT
        '401359878': 'inj', '401359899': 'blow', '401360258': 'pull',
        '401360468': 'blow', '401360235': 'inj', '401360497': '-',
    },
    ('4433255', 2025): {  # Holmgren: hip, ankle (SI Mar 1), five fouls (USA Today /82163480007/), rout, two finishes
        '401704773': 'inj', '401705417': 'inj', '401705486': 'pull',
        '401705327': 'blow', '401705386': '-', '401705406': '-',
    },
    ('3975', 2018): {  # Curry: ankle twice, fouled out, rout, 2 fouls at 8:04 Q1 (Sporting News Oct 18), returned
        '400975722': 'inj', '400975674': 'inj', '400974987': 'pull',
        '400975592': 'blow', '400974438': 'pull', '400975343': '-',
    },
}


def main(split):
    tags = engine.TAGS
    engine.TAGS = {}  # neither truth nor membership in the hand-checked set reaches the detector
    samples = []
    if split == 'tags':
        for pid in tags:
            picks = []
            for y in espn.seasons(pid):
                picks.extend((y, e, t) for e, t in espn.season_games(pid, y)['games'] if t == 2)
                if len(picks) >= 105:
                    break
            for g in engine.build(pid, picks[:105])[:99]:
                samples.append((pid, g, tags[pid].get(g['d'], ['-'])[0]))
    else:
        for (pid, year), labels in {'dev': DEV, 'hold': HOLD}[split].items():
            picks = [(year, e, t) for e, t in espn.season_games(pid, year)['games'] if t == 2]
            games = {g['id']: g for g in engine.build(pid, picks)}
            samples.extend((pid, games[eid], gold) for eid, gold in labels.items())

    def verify(pid, g, gold):
        if 'review' in g:
            hit = reasons.review(int(pid), int(g['id']), g['s'], g['ty'], g['review'])
            if hit and (not g.get('confirmed') or hit['confirmed']):
                g.update(hit)
        actual = g.get('tag', '-')
        if split != 'tags' or gold != '-' or actual in ('inj', 'pull'):
            print(pid, g['d'], gold, actual, g.get('why', ''), 'confirmed' if g.get('confirmed') else '')
        return gold, actual

    counts = collections.Counter(espn.many(verify, samples, workers=3))
    print(split, len(samples), counts)
    for k in ['inj', 'pull', 'blow']:
        if split == 'tags' and k == 'blow':
            print('Blowouts are not covered by tags.json')
            continue
        correct = counts[k, k]
        print(f'{k}: precision {correct}/{sum(n for (_, a), n in counts.items() if a==k)}, recall {correct}/{sum(n for (b, _), n in counts.items() if b==k)}')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'tags')
