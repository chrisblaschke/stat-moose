"""Offline smoke check: uv run --frozen python smoke.py (requires Node.js)."""
import json
import math
import os
from pathlib import Path
import subprocess

import engine
from ask_parse import Names, Parser

ROOT = Path(__file__).resolve().parent


def check_demo(html):
    # Run the page's own calculator on the two fictional players, then check
    # its scoring averages against a direct sum of the embedded box scores.
    data, _ = json.JSONDecoder().raw_decode(html.split("window.DATA=", 1)[1].lstrip())
    assert data and data.get("demo"), "Expected fictional demo data on a fresh install"
    groups = [{"rows": data[side]["games"]} for side in ("a", "b")]
    request = {"basis": "game", "lg": data["lg"], "groups": groups}
    result = subprocess.run(
        ["node", ROOT / "ask_calc.js"], input=json.dumps(request),
        stdout=subprocess.PIPE, text=True, check=True,
    )
    for group, stats in zip(groups, json.loads(result.stdout)["out"], strict=True):
        games = group["rows"]
        points = sum(seg["p"][engine.S["pts"]] for g in games for seg in g["seg"])
        assert points > 0 and math.isclose(stats["raw"]["pts"], points / len(games))


def check_game_filters():
    import ask

    # Both fresh queries and their saved-link form must validate the same leaves.
    pts = {"k": "pts", "op": ">=", "v": 20}
    parts = [{"conds": [pts]}, {"home": 1}]
    query = ask.check({"kind": "leaders", "any": parts})
    assert ask.check(query) == query
    params = []
    assert " or " in ask.conds(query, params) and params == [20]
    for invalid in ([dict(pts, op="unknown")], [dict(pts, k="unknown")],
                    [dict(pts, v=None)], [pts] * 9, [query["conds"][0]]):
        alts = [{"conds": invalid}]
        for filters in ({"any": alts}, {"conds": [dict(query["conds"][0], alts=alts)]}):
            try:
                ask.check({"kind": "leaders", **filters})
            except ask.Unsure:
                continue
            raise AssertionError("Invalid nested game condition accepted")


def check_game_keys():
    import ask
    import numpy as np

    # Recovered games can share the same negative ID across many players.
    players = np.array([2, 2, 3, 3], dtype=np.int32)
    games = np.array([-7, 10, -7, 10], dtype=np.int32)
    store = ask.Store()
    store.keys = {2016: ask.player_game_keys(players, games)}
    rows, found = store.adv(2016, players[::-1], games[::-1], False)
    assert found.all() and rows.tolist() == [3, 2, 1, 0]


def main():
    os.environ.pop("STAT_MOOSE_LIVE", None)
    import app

    paths = app.app.openapi()["paths"]
    assert "/" in paths and "/api/search" not in paths, paths.keys()
    page = app.home()
    assert page.status_code == 200 and b"static/app.js" in page.body
    check_demo(page.body.decode())
    check_game_filters()
    check_game_keys()

    query = Parser(Names([])).parse("Who scored the most points in the 1986-87 season?")
    assert query["kind"] == "leaders" and query["metrics"] == ["pts"], query
    assert query["seasons"] == [1987, 1987] and query["agg"] == "total", query

    for folder in (ROOT, ROOT / "static"):
        for script in folder.glob("*.js"):
            subprocess.run(["node", "--check", script], check=True)
    print("Offline smoke check passed.")


if __name__ == "__main__":
    main()
