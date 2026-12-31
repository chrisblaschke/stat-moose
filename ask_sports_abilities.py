"""Score routed end-to-end answers by the requested semantic fields, not wording.
Run: uv run python ask_sports_abilities.py /tmp/unique-output.jsonl
"""

import collections
import json
import sys
from pathlib import Path

import ask
import ask_route


def grade(r, expectation):
    if expectation == 'NO':
        return [] if not r['ok'] and 'couldn’t verify' not in r['sentence'] else ['expected clear refusal']
    if not r['ok']:
        return ['no answer']
    sport, kind, *fields = expectation.split()
    q = r['query'].copy()
    q['m'] = ','.join(q['m'])
    q['c'] = ','.join(f'{k}:{v:g}' if op == '>=' else f'{k}{op}{v:g}' for k, op, v in q['c'])
    want = {'sport': sport, 'kind': kind}
    for f in fields:
        if f.startswith('!'):
            want[f[1:]] = None
        else:
            k, v = f.split('=', 1)
            want[k] = int(v) if v.isdigit() else v
    return [f'{k}: {q.get(k)} != {v}' for k, v in want.items() if q.get(k) != v]


def run(filename):
    assert ask_route.nba_ready(), 'Install NBA data to test the full router.'
    counts = collections.Counter()
    with open(filename, 'x') as out:
        for line in Path(__file__).with_suffix('.txt').read_text().splitlines():
            if not line or line.startswith('#'):
                continue
            group, trigger, text, want = line.split('|')
            try:
                routed = ask_route.wants(text)
                r = ask.answer(text=text)
                errors = grade(r, want) if routed or want == 'NO' else ['route']
            except Exception as exc:
                errors = [repr(exc)]
                r = {}
            counts[group, trigger] += int(not errors)
            if errors:
                print(group, trigger, text, errors, r.get('sentence', '')[:90], flush=True)
            print(
                json.dumps(
                    dict(text=text, expected=want, errors=errors, query=r.get('query'), sentence=r.get('sentence')),
                    ensure_ascii=False,
                ),
                file=out,
                flush=True,
            )
    print('Passed', sum(counts.values()), '/72', sorted(counts.items()))
    return sum(counts.values()) != 72


if __name__ == '__main__':
    sys.exit(run(sys.argv[1]))
