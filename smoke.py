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


def main():
    os.environ.pop("STAT_MOOSE_LIVE", None)
    import app

    paths = app.app.openapi()["paths"]
    assert "/" in paths and "/api/search" not in paths, paths.keys()
    page = app.home()
    assert page.status_code == 200 and b"static/app.js" in page.body
    check_demo(page.body.decode())

    query = Parser(Names([])).parse("Who scored the most points in the 1986-87 season?")
    assert query["kind"] == "leaders" and query["metrics"] == ["pts"], query
    assert query["seasons"] == [1987, 1987] and query["agg"] == "total", query

    for folder in (ROOT, ROOT / "static"):
        for script in folder.glob("*.js"):
            subprocess.run(["node", "--check", script], check=True)
    print("Offline smoke check passed.")


if __name__ == "__main__":
    main()
