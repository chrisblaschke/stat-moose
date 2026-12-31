"""Offline preflight or explicit, resumable live-data bootstrap. See docs/DATA.md."""
import argparse
import gzip
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
# Keep each builder in a separate process: they cache inputs in memory and some
# stages use substantial RAM. History also caches totals used by old_games.py.
STAGES = (
    (("bref.py", "seed"), ("data/players.json.gz", "data/teams.json.gz", "data/league.json.gz")),
    (("ask_data.py", "history"), ("ask_history.json.gz",)),
    (("old_games.py",), ("data/games.parquet", "data/complete.parquet", "data/gaps.json.gz", "data/refused.json.gz")),
    (("ask_data.py", "build"), ("cache/ask/box.parquet", "cache/ask/old.parquet")),
)
OPTIONAL = ("data/words.txt", "ask_gaps.parquet", "ask_bios.csv", "sports_teams.json.gz", "sports_wnba.json.gz",
            "cache/ask/seeds.json", "cache/ask/who.parquet", "cache/ask/bio.parquet", "cache/ask/gameinfo.parquet")


def present(name):
    path = ROOT / name
    return path.is_file() and path.stat().st_size > 0


def missing_required():
    """Fast startup gate for the live app; never starts a build or fetches data."""
    return [name for _, files in STAGES for name in files if not present(name)]


def validate(name):
    path = ROOT / name
    if name.endswith(".parquet"):
        import pyarrow.parquet as pq
        table = pq.read_metadata(path)
        if not table.num_rows:
            raise ValueError("empty table")
        columns = {
            "games.parquet": "id slug d s ty tm opp ok_games ok_pts",
            "complete.parquet": "s ty stat complete missing",
            "box.parquet": "gid pid d s ty n tid oid pts",
            "old.parquet": "pid slug n s ty tm g pts",
        }
        missing = set(columns[path.name].split()) - set(table.schema.names)
        if missing:
            raise ValueError("missing columns: " + ", ".join(sorted(missing)))
        return
    with gzip.open(path, "rt", encoding="utf-8") as f:
        obj = json.load(f)
    if name == "ask_history.json.gz":
        if not all(obj.get(k) for k in ("awards", "champs", "fmvp", "series")) or not any(
            row[0] < 1994 and row[6] for row in obj["series"]
        ):
            raise ValueError("incomplete awards or playoff history")
    elif name == "data/players.json.gz":
        if not any(row[4] for row in obj):
            raise ValueError("no player birth dates")
    elif not isinstance(obj, dict) or (not obj and name in ("data/teams.json.gz", "data/league.json.gz")):
        raise ValueError("expected a JSON map of records")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "build"), nargs="?", default="check",
                        help="check local files (default), or build missing stages with network access; only use authorized sources")
    build = parser.parse_args().action == "build"
    failed = False
    if not shutil.which("node"):
        print("Missing Node.js: put node on PATH for the rate calculator.")
        failed = True
    for cmd, files in STAGES:
        if build and failed:
            break
        if build and not all(map(present, files)):
            print("Running:", " ".join(cmd), flush=True)
            if subprocess.run([sys.executable, *cmd], cwd=ROOT).returncode:
                print("Stage failed. Review its output before retrying:", " ".join(cmd))
                return 1
        for name in files:
            if not present(name):
                print("Missing or empty:", name)
                failed = True
                continue
            try:
                validate(name)
            except (OSError, EOFError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                print(f"Invalid {name}: {exc}")
                failed = True
    keys = list((ROOT / "cache/ask/pbp").glob("*.keys.npy"))
    for key in keys:
        for suffix in ("rows.npy", "bpm.npy"):
            name = f"cache/ask/pbp/{key.name[:4]}.{suffix}"
            if not present(name):
                print(f"Incomplete play-by-play: {key.name} requires {name}")
                failed = True
    if failed:
        print("Live mode is not ready. See docs/DATA.md to supply files or rebuild.")
        return 1
    print("Core live files present. This does not verify statistical coverage.")
    for name in OPTIONAL:
        if not present(name):
            print("Optional, not installed:", name)
    if not keys:
        print("Optional, not installed: play-by-play tables (cache/ask/pbp/)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
