"""Load popular players' careers and yesterday's games ahead of time, slowly. Run nightly: uv run python prewarm.py [players]"""
import datetime, sys, time
import app, bref, espn, fast

espn.gate.top = espn.gate.limit = 3  # never more than three requests at once
ALWAYS = ["1966", "3975", "3202", "110", "3112335", "3032977"]  # James, Curry, Durant, Bryant, Jokic, Antetokounmpo


def scorers(count):
    y = espn.current_season()
    r = espn.get(f"{espn.WEB}/sports/basketball/nba/statistics/byathlete?limit={count}&page=1&sort=offensive.avgPoints:desc&season={y}&seasontype=2")
    return [a["athlete"]["id"] for a in r["athletes"]]


def main(count):
    t, bad = time.time(), 0
    day = datetime.date.today() - datetime.timedelta(days=1)
    games = espn.get(f"{espn.SITE}/scoreboard?dates={day:%Y%m%d}")["events"]
    bad += len(fast.pieces({(espn.current_season(), g["id"]): [] for g in games if g["status"]["type"].get("completed")})[1])
    try:
        bref.refresh()
    except Exception as e:
        print("rookies not refreshed", repr(e), flush=True)
    try:
        ids = scorers(count)
    except Exception as e:  # out of season, or the list moved
        print("no scoring list", repr(e), flush=True)
        ids = []
    for pid in dict.fromkeys(ALWAYS + ids):
        try:
            app.gather(pid, pid)
            want = {(y, e): [pid] for y in app.seasons_of(pid)[1] if y >= 2003 for e, _ in espn.season_games(pid, y)["games"]}
            bad += len(fast.pieces(want)[1])
            print(espn.bio(pid)["name"], len(want), "games", f"{time.time() - t:.0f}s", flush=True)
        except Exception as e:
            print("skipped", pid, repr(e), flush=True)
    print(f"done in {time.time() - t:.0f}s, {bad} games could not be loaded")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 60)
