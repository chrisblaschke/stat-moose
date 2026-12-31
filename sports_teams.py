"""Index full names and unambiguous short names, including relegated clubs.
Regenerate with uv run python sports_teams.py. Never guess by prefix here.
"""

from collections import defaultdict
import functools
import gzip
import json
from pathlib import Path
import re

import espn

FILE = Path(__file__).with_name('sports_teams.json.gz')


@functools.lru_cache(maxsize=1)
def teams():
    # Historical score matching indexes each league directly. Missing leagues
    # have no aliases; explicit team searches can still use current rosters.
    return defaultdict(list, json.loads(gzip.decompress(FILE.read_bytes())) if FILE.exists() else {})


# Include the city and the unabridged forms in the same longest-first
# matcher. Each original phrase is consumed once, including in a matchup.
ALIASES = [
    ('toronto', 'maple leafs', 'leafs'),
    ('montreal', 'canadiens', 'habs'),
    ('new england', 'patriots', 'pats'),
    ('san francisco', '49ers', 'niners'),
    ('tampa bay', 'buccaneers', 'bucs'),
    ('new york', 'yankees', 'yanks'),
    ('pittsburgh', 'penguins', 'pens'),
    ('jacksonville', 'jaguars', 'jags'),
    ('miami', 'dolphins', 'fins'),
    ('washington', 'nationals', 'nats'),
    ('toronto', 'blue jays', 'jays'),
    ('tottenham', 'hotspur', 'spurs'),
    ('st louis', 'cardinals', 'cards'),
    ('arizona', 'cardinals', 'cards'),
    ('boston', 'red sox', 'sox'),
    ('chicago', 'white sox', 'sox'),
]
SHORT_NAMES = {}
for city, club, nick in ALIASES:
    for phrase in (club, nick, city + ' ' + nick, city + ' ' + club):
        SHORT_NAMES[phrase] = city + ' ' + club if phrase != club else club
SHORT_NAMES.update({'red cards': 'red cards', 'yellow cards': 'yellow cards', 'san antonio spurs': 'san antonio spurs'})
SHORT_PATTERN = re.compile(r'\b(?:' + '|'.join(map(re.escape, sorted(SHORT_NAMES, key=len, reverse=True))) + r')\b')


def short_team(text, soccer=False):
    from ask_sports_feeds import Cannot

    def expand(m):
        term = m[0]
        if term == 'spurs' and not soccer:
            return term
        if term == 'sox':
            raise Cannot('Which Sox do you mean: the Boston Red Sox or the Chicago White Sox?')
        if term == 'cards':
            if re.search(r'\b(?:mlb|baseball)\b', text):
                return 'st louis cardinals'
            if re.search(r'\b(?:nfl|football)\b', text):
                return 'arizona cardinals'
            raise Cannot('Which Cardinals do you mean: St. Louis (MLB) or Arizona (NFL)?')
        return SHORT_NAMES[term]

    return SHORT_PATTERN.sub(expand, text)


def recent(text):
    """Shared team-result window; keep the complete club name intact."""
    return re.fullmatch(
        r'(.+?) (?:last|past) (\d+)(?: (?:games?|matches|results?))?(?: (?:in )?(\d{4}(?:-\d{2,4})?))?', text
    )


def identify(text):
    # Match a complete team argument, not words embedded in a player's name.
    import ask_sports_feeds as f

    if window := recent(text):
        text = window[1]
    text = re.sub(
        r'\b(?:what is|what was|show me|the|last|results?|record|home|road|away|scores?|games?|matches|schedule|standings|in|this season|last season|this year|last year|\d{4}(?:-\d{2,4})?)\b',
        ' ',
        text,
    )
    key = f.fold(text)
    candidates = [lg for lg, entries in teams().items() if lg not in f.COLLEGE and any(key in row[3] for row in entries)]
    if len(candidates) != 1:
        return None, None
    k = candidates[0]
    return ('soccer', k) if k in f.LEAGUES else (k, None)


def build():
    import ask_sports_feeds as f
    import sports

    jobs = []
    for key in sorted((set(f.LEAGUES) - set(f.CUPS)) | {'nfl', 'mlb', 'nhl', 'wnba'} | f.COLLEGE):
        years = range(sports.START['soccer'], f.today().year + 1) if key in f.LEAGUES else [f.today().year]
        for year in years:
            jobs.append((key, year))

    def load(key, year):
        sport, lg = ('soccer', key) if key in f.LEAGUES else (key, None)
        try:
            rows = f.get(f.SITE + f.path(sport, lg) + f'/teams?season={year}&limit=1000', 86400)['sports'][0]['leagues'][0][
                'teams'
            ]
            return [f.team_row(x['team']) for x in rows]
        except Exception as exc:
            print(key, year, str(exc)[:50], flush=True)
            return []

    index = {}
    for (league, year), rows in zip(jobs, espn.many(load, jobs, workers=5), strict=True):
        group = index.setdefault(league, {})
        for name, tid, abbr, keys in rows:
            previous = group.get(tid)
            if previous:
                keys.update(previous[3])
            group[tid] = [name, tid, abbr, sorted(keys)]
    if any(not rows for rows in index.values()):
        raise RuntimeError('Empty competition')
    print({k: len(v) for k, v in index.items()})
    FILE.write_bytes(
        gzip.compress(
            json.dumps({key: list(rows.values()) for key, rows in index.items()}, separators=(',', ':')).encode(), mtime=0
        )
    )


if __name__ == '__main__':
    build()
