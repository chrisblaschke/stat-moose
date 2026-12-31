"""Load many games quickly: fetch in parallel, work on several CPU cores, and never replay the same game twice."""
import concurrent.futures as cf, gzip, hashlib, json, multiprocessing, sys, threading
from pathlib import Path
import engine, espn

HERE = Path(__file__).parent
VERSION = hashlib.sha256(b"".join(p.read_bytes() for p in (HERE / "engine.py", HERE / "espn.py", HERE / "reasons.py"))).hexdigest()[:16]  # a code change throws away saved work
CORES = 8
pool, rows_lock = None, threading.Lock()


def start_pool():
    """Only the web app calls this. Scripts that import the engine do the work in their own process."""
    global pool
    pool = cf.ProcessPoolExecutor(CORES, initializer=follow_parent)
    for f in [pool.submit(warm_up) for _ in range(CORES)]:
        f.add_done_callback(lambda f: f.exception())


def stop_pool():
    if pool:
        pool.shutdown(cancel_futures=True)


def follow_parent():
    """Stop this worker when the web app goes away, however it goes."""
    import os
    from multiprocessing.connection import wait
    threading.Thread(target=lambda: (wait([multiprocessing.parent_process().sentinel]), os._exit(0)), daemon=True).start()


def warm_up():
    import time
    time.sleep(0.05)  # long enough that every worker gets one


def digest(eid, body, pids):
    """Game -> {player: piece}, and whether the game is over. body is the fetched page, or None if the game is already on disk."""
    g = espn.keep_game(eid, body) if body else espn.saved_game(eid)
    return None if g is None else ({p: engine.piece(g, p) for p in pids}, g["final"])


def digest_all(jobs):
    out = []
    for eid, pids in jobs:
        try:
            out.append(digest(eid, None, pids))
        except Exception as e:
            print("game failed", eid, repr(e), file=sys.stderr)
            out.append(None)
    return out


def on_core(fn, *args):
    global pool
    p = pool
    if p:
        try:
            return p.submit(fn, *args).result()
        except cf.BrokenExecutor:  # a worker was killed: finish here and start afresh
            with rows_lock:
                if pool is p:
                    start_pool()
    return fn(*args)


def rows_file(pid, season):
    return espn.CACHE / f"rows/{pid}-{season}.gz"


def read_rows(pid, season):
    try:
        v = json.loads(gzip.decompress(rows_file(pid, season).read_bytes()))
        return v["rows"] if v["v"] == VERSION else {}
    except (FileNotFoundError, EOFError, ValueError, KeyError):
        return {}


def pieces(want, progress=lambda *_: None):
    """want: {(season, event id): [player ids]}. An empty list just makes sure the game is on disk.
    Returns ({(player, event id): piece or None}, [event ids that could not be loaded])."""
    out, saved = {}, {k: read_rows(*k) for k in {(p, s) for (s, _), ps in want.items() for p in ps}}
    todo = {}
    for (s, e), ps in want.items():
        need = []
        for p in ps:
            if e in saved[p, s]:
                out[p, e] = saved[p, s][e]
            else:
                need.append(p)
        if need or not ps and not espn.on_disk(e):
            todo[e] = (s, need)
    if not todo:
        return out, []
    done, failed, fresh, tick = len(want) - len(todo), [], {}, threading.Lock()

    def finish(e, res):
        nonlocal done
        with tick:
            done += 1
            if res is None:
                failed.append(e)
            else:
                for p, z in res[0].items():
                    out[p, e] = z
                    if res[1]:
                        fresh.setdefault((p, todo[e][0]), {})[e] = z
            progress(done, len(want))

    def download(e):
        try:
            res = on_core(digest, e, espn.raw_game(e), todo[e][1])
        except Exception as x:
            print("game failed", e, repr(x), file=sys.stderr)
            res = None
        finish(e, res)

    def from_disk(es):
        again = []
        for e, res in zip(es, on_core(digest_all, [(e, todo[e][1]) for e in es])):
            finish(e, res) if res else again.append(e)
        for e in again:  # written by an older version, or damaged
            download(e)

    here = [e for e in todo if espn.game_file(e).exists()]
    away = todo.keys() - set(here)
    size = 12
    jobs = [(from_disk, here[i:i + size]) for i in range(0, len(here), size)] + [(download, e) for e in away]
    espn.many(lambda fn, x: fn(x), jobs, espn.gate.top + CORES)
    with rows_lock:
        for (p, s), new in fresh.items():
            espn.save(rows_file(p, s), gzip.compress(json.dumps({"v": VERSION, "rows": {**read_rows(p, s), **new}}, separators=(",", ":")).encode(), 1))
    return out, failed
