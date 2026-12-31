"""Exercise the launch configuration through the same entry point as the UI.

uv run python ask_sports_gate.py
"""

import os
import subprocess
import sys


CASES = {
    'mlb': 'Mariano Rivera career saves',
    'nfl': 'Patrick Mahomes passing yards 2024',
    'soccer': 'Messi La Liga goals 2011-12',
    'cfb': 'Patrick Mahomes CFB passing yards 2016',
    'wnba': 'Caitlin Clark WNBA points 2024',
    'ncaam': 'Zach Edey NCAAM ppg 2023-24',
    'ncaaw': 'Caitlin Clark NCAAW points 2024',
    'nhl': 'Connor McDavid goals 2024',
}


def test():
    import ask
    import ask_route as route
    import ask_sports as sports

    assert route.nba_ready()
    assert ask.answer('Stephen Curry career points')['ok']
    enabled = sports.ENABLED

    def closed(r):
        assert (
            not r['ok']
            and r['sentence'] == route.SOON
            and not any(r.get(k) for k in ('query', 'open', 'chips', 'tables', 'suggestions'))
        ), r['sentence']

    for s, text in CASES.items():
        q = sports.check(sports.parse(text)[0])
        assert q['sport'] == s
        for r in (ask.answer(text), ask.answer(query=q)):
            if s not in enabled:
                closed(r)
                continue
            assert r['ok'] and r['query']['sport'] == s, (text, r['sentence'])
            for chip in r['chips']:
                for option in chip['o']:
                    assert option['q']['sport'] in enabled
        if enabled and s not in enabled:
            closed(ask.answer('at home', prev=q))
    if enabled and 'mlb' not in enabled:
        closed(ask.answer('vs Trevor Hoffman'))  # the UI drops prev on a refusal
        p = sports.parse(CASES['mlb'])[0]
        for t in ('vs Trevor Hoffman', 'Trevor Hoffman', 'most saves in a season'):
            closed(ask.answer(t, prev=p))
    if enabled and 'nfl' not in enabled:
        closed(ask.answer('longest field goal ever'))
    if enabled:
        failed = ask.answer('WNBA imaginary points 2024')
        for option in failed['suggestions']:
            assert sports.parse(option['ask'])[0]['sport'] in enabled, option
    print(os.environ['ASK_SPORTS'] or 'NBA only', 'ok')


if __name__ == '__main__':
    if sys.argv[1:]:
        test()
    else:
        for value in ('', 'wnba,nhl,ncaam,ncaaw,cfb', '1'):
            subprocess.run([sys.executable, __file__, 'test'], check=True, env={**os.environ, 'ASK_SPORTS': value})
