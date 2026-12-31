"""Metamorphic word-order grid. No fixture contains a known answer.

Each group describes one request; the independent order axis includes year
placement, statement/question, auxiliary, and amount or denominator placement.
Count dissenting forms vs the modal successful answer. Report refusals apart.
"""

import collections
import concurrent.futures as cf
import json
import sys

import ask
import ask_route
import ask_sports as a
from ask_sports_clauses import FIXTURES

# Stat, base verb, past tense, past participle, generic singular object, pronoun
VERBS = {
    'nfl': ('passing touchdowns', 'throw', 'threw', 'thrown', 'passing touchdown', 'he'),
    'cfb': ('passing touchdowns', 'throw', 'threw', 'thrown', 'passing touchdown', 'he'),
    'mlb': ('home runs', 'hit', 'hit', 'hit', 'home run', 'he'),
    'nhl': ('goals', 'score', 'scored', 'scored', 'goal', 'he'),
    'wnba': ('points', 'score', 'scored', 'scored', 'point', 'she'),
    'ncaam': ('points', 'score', 'scored', 'scored', 'point', 'he'),
    'ncaaw': ('points', 'score', 'scored', 'scored', 'point', 'she'),
    'soccer': ('goals', 'score', 'scored', 'scored', 'goal', 'he'),
}


def forms(s, who, metric):
    stat, base, past, part, unit, pronoun = VERBS[s]
    yield 'rate', 'statement', f'{who} {stat} per game'
    yield 'rate', 'front', f'{stat} per game for {who}'
    yield 'rate', 'past', f'{who} {stat} {part} per game'
    for aux, verb in [('did', base), ('has', part), ('does', base)]:
        yield 'rate', aux + '-before', f'How many {stat} per game {aux} {who} {verb}'
        yield 'rate', aux + '-after', f'How many {stat} {aux} {who} {verb} per game'
    for amount in ('1+', '2+', 'exactly 1', 'fewer than 2', 'at least 2'):
        group = 'games-' + amount
        obj = unit if amount == 'exactly 1' else stat
        yield group, 'statement', f'{who} {amount} {unit} games'
        yield group, 'where', f'{who} games where {pronoun} {past} {amount} {obj}'
        yield group, 'with', f'{who} games with {amount} {obj}'
        yield group, 'front', f'{amount} {unit} games for {who}'
        if amount == '1+' and s == 'mlb':
            for aux, verb in [('did', 'homer'), ('does', 'homer'), ('has', 'homered')]:
                yield group, aux + '-bare', f'How many games {aux} {who} {verb}'
                yield 'streak', aux + '-row', f'How many games in a row {aux} {who} {verb}'
                yield 'streak', aux + '-consecutive', f'How many consecutive games {aux} {who} {verb}'
            yield 'streak', 'statement', f'{who} longest streak with a home run'
        for aux, verb, have in [('did', base, 'have'), ('has', part, 'had'), ('does', base, 'have')]:
            yield group, aux + '-before', f'How many {amount} {unit} games {aux} {who} {have}'
            yield group, aux + '-after', f'How many games {aux} {who} {verb} {amount} {obj}'
            yield group, aux + '-often', f'How often {aux} {who} {verb} {amount} {obj}'
        if s in ('nfl', 'cfb'):
            yield 'filtered-' + amount, 'with', f'{who} {metric} in games with {amount} {obj}'
            yield 'filtered-' + amount, 'threw', f'{who} {metric} in games where he threw {amount} {obj}'
            yield 'filtered-' + amount, 'threw-for', f'{who} {metric} in games where he threw for {amount} {obj}'
        if s in ('wnba', 'nhl', 'ncaam', 'ncaaw', 'soccer') and amount == 'at least 2':
            yield group, 'often-bare', f'How often did {who} score 2'
    if s in ('wnba', 'nhl', 'ncaam', 'ncaaw'):
        yield 'low', 'statement', f'{who} season low'
        yield 'low', 'explicit', f'{who} season low in points'
        yield 'low', 'front', f'Lowest points in a game by {who}'
    for scope in ['regular season'] + ([] if s == 'soccer' else ['playoff']):
        for window in ('first 3', 'last'):
            games = 'games' if window == 'first 3' else 'game'
            group = window + '-' + scope
            yield group, 'inside', f'{who} {metric} in the {window} {scope} {games}'
            yield group, 'before', f'{who} {scope} {metric} in the {window} {games}'
            yield group, 'front', f'{window} {scope} {games} {metric} for {who}'


def grid():
    for s, league, name, _, year, _, _, metric, _ in FIXTURES:
        for group, order, text in forms(s, f'{name} {league}', metric):
            for end in ('first', 'last'):
                wording = f'In {year}, {text}' if end == 'first' else f'{text} in {year}'
                yield dict(group=s + ':' + group, order=order, year=end, text=wording)


def parsed(row):
    try:
        if not ask_route.wants(row['text']):
            return None
        return a.check(a.parse(row['text'])[0])
    except a.Cannot:
        return None


def answer(key):
    q = json.loads(key)
    r = ask.answer(query=q)
    if not r['ok']:
        return None
    # Keep answer and all selected rows, including dates and typed basis.
    return [r['sentence'], r['tables']]


def run(path):
    assert ask_route.nba_ready()
    rows = list(grid())
    keys = [json.dumps(parsed(r), sort_keys=True) for r in rows]
    unique = set(keys) - {'null'}
    with cf.ThreadPoolExecutor(5) as pool:
        results = dict(zip(unique, pool.map(answer, unique)))
    groups = collections.defaultdict(list)
    for r, k in zip(rows, keys):
        result = results.get(k)
        r.update(query=json.loads(k), sentence=result[0] if result else None)
        groups[r['group']].append((r, json.dumps(result, sort_keys=True) if result else None))
    conflicts = disagree = refused = unanswered = 0
    with open(path, 'x') as out:
        for group, batch in groups.items():
            counts = collections.Counter(k for _, k in batch if k)
            refused += sum(k is None for _, k in batch)
            unanswered += not bool(counts)
            if len(counts) > 1:
                conflicts += 1
                disagree += sum(counts.values()) - max(counts.values())
                print(group, list(counts.values()), [json.loads(k)[0][:130] for k in counts])
            for row, k in batch:
                print(json.dumps(dict(row, conflict=len(counts) > 1), ensure_ascii=False), file=out)
    print(
        len(rows),
        'forms',
        len(groups),
        'groups;',
        conflicts,
        'conflicting groups;',
        disagree,
        'dissenting forms;',
        refused,
        'refusals;',
        unanswered,
        'fully refused groups',
    )
    return bool(conflicts)


if __name__ == '__main__':
    sys.exit(run(sys.argv[1]))
