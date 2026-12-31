"""Account for the question's content after the parser resolves a player and a sport.

Names are matched in full, operators/units are parsed with their objects, and
function words provide structure. The remaining vocabulary must have a typed
consumer. In particular, a bare record is not a generic request for stats.
"""

import re
from ask_sports_feeds import Cannot

SPLIT = r'(?:(?:by|each|every|per) (season|year|month)|(season|year|month) by \2|(?:by|each|every) (game|match)|(game|match) by \4)'

# These are the only words that can disappear unconditionally from a player
# request. Content-bearing connector phrases are accounted for separately.
SYNTAX = (
    r'how many|how much|what about|how about|how|who|whose|which|what|whats|give|me|show|list|find|tell|please|can|you|'
    r'did|does|do|had|has|have|is|are|was|were|get|got|for|of|in|on|to|during|over his|over her|at|by|a|an|the|his|her|their|'
    r'with|and|both|instead|only'
)
# Unlike syntax, these words are provisional until verified on the final query.
USES = {
    'group': r'each|every',
    'season': r'seasons?|years?|so far|ever',
    'appearance': r'games?|matches|match|times?|played|play',
    'stats': r'numbers|stats?|statistics|line|statline|performance',
    'condition': r'where|when',
    'comparison': r'compare|comparison|between',
    'throw': r'threw|throw for|throw|thrown|threw for',
    'rebound': r'grab|grabbed',
    'bat': r'hit',
    'score': r'scored|score',
    'stat_verb': r'make|made|put up|recorded|record',
    'all': r'all',
}


def subjects(t):
    """Return the exact player/team spans and obligations for consumed words."""
    used = set()
    for purpose, rx in USES.items():
        t, n = re.subn(rf'\b(?:{rx})\b', ' ', t)
        if n:
            used.add(purpose)
    t = re.sub(rf'\b(?:{SYNTAX})\b', ' ', t)
    return ' '.join(t.split()), used


def verify(q, uses):
    k = q['kind']
    stats = set(q['m']) | {c[0] for c in q['c']}
    active = set()
    if q.get('players') or k in ('leaders', 'awards'):
        active.add('stats')
    if q.keys() & {
        'year',
        'from_year',
        'to_year',
        'career',
        'nth',
        'rookie',
        'month',
        'calendar_year',
        'per',
        'split',
        'first',
        'last',
        'date',
    } or k in ('leaders', 'awards', 'best'):
        active.add('season')
    if q.get('players') or k == 'awards':
        active.add('appearance')
    if q.get('career') or q.get('split') or k in ('count', 'awards', 'leaders'):
        active.add('all')
    if q.get('split'):
        active.add('group')
    if k == 'compare':
        active.add('comparison')
    if q['c'] or k in ('find', 'awards', 'best', 'streak', 'count'):
        active.add('condition')
    if stats:
        active.add('stat_verb')
    if any(x.startswith('passing') or x in ('interceptions', 'completions') for x in stats):
        active.add('throw')
    if 'rebounds' in stats:
        active.add('rebound')
    if q['sport'] == 'mlb' and stats & {'hits', 'doubles', 'triples', 'homeRuns', 'avg', 'rbi'}:
        active.add('bat')
    if stats & {
        'points',
        'goals',
        'totalGoals',
        'runs',
        'homeRuns',
        'scoredTD',
        'scores',
        'totalTD',
        'rushingTouchdowns',
        'receivingTouchdowns',
        'penaltyKickGoals',
        'clutch',
        'three',
        'ft',
        'fieldGoalsMade',
    }:
        active.add('score')
    if uses - active:
        raise Cannot('Part of that question doesn’t match the requested stat or breakdown. Please rephrase it.')


def extract(t, q):
    t = re.sub(r'\bby (years|seasons|games|months)\b', lambda m: 'by ' + m[1][:-1], t)
    matches = list(re.finditer(rf'\b{SPLIT}\b', t))
    if matches:
        if len(matches) > 1:
            raise Cannot('Please ask for one breakdown at a time.')
        m = matches[0]
        q['split'] = 'game' if m[3] or m[4] else 'month' if (m[1] or m[2]) == 'month' else 'season'
        t = t[: m.start()] + ' ' + t[m.end() :]
    if re.search(
        r'\b(?:by|per) (?:team|opponent|half|minute|period|week|quarter|drive|round|play|series|day|win|loss|venue|league|conference|position)\b',
        t,
    ):
        raise Cannot('I can break down one player’s stats by season, month or game, not by that category.')
    if re.search(r'\b(?:by|per|each|every)\s*$', t):
        raise Cannot('Please specify the requested grouping or rate.')
    return ' '.join(t.split())
