"""Serve the comparison page and its data. Run: uv run uvicorn app:app --port 8478"""
import base64, collections, concurrent.futures as cf, contextlib, contextvars, gzip, hashlib, json, os, re, sys, threading, time
from pathlib import Path
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.gzip import GZipMiddleware
import ask, bref, engine, espn, fast, reasons, sports


@contextlib.asynccontextmanager
async def lifespan(_):
    fast.start_pool()
    try:
        ask.start()
        yield
    finally:
        fast.stop_pool()


# The public checkout contains no provider data. Don't expose live endpoints
# or start workers until the operator opts in and prepares the local files.
LIVE = os.environ.get("STAT_MOOSE_LIVE") == "1"
app = FastAPI(title="Stat Moose", lifespan=lifespan if LIVE else None)
live = APIRouter()
live.include_router(bref.router)
live.include_router(reasons.router)
live.include_router(sports.router)
live.include_router(ask.router)
app.add_middleware(GZipMiddleware, minimum_size=2000)
STATIC = Path(__file__).parent / "static"
PAGE = STATIC / "index.html"
app.mount("/static", StaticFiles(directory=STATIC), name="static")
memo, progress, lock, working = collections.OrderedDict(), {}, threading.Lock(), {}
CODE = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(Path(__file__).parent.glob("*.py")) + [Path(__file__).parent / "tags.json"] + sorted(bref.SEED.glob("*")))).hexdigest()


def seasons_of(pid):
    cur = espn.current_season()
    return bref.bio(pid), [y for y in bref.seasons(pid) if y <= cur]


def count(pid, ty=2):
    pid = bref.canon(pid)
    ys, known = [y for y in seasons_of(pid)[1] if y >= bref.first(pid)], 0
    if bref.PBP in ys and bref.has_old(pid) and (known := int(bref.count_in(bref.slug(pid), bref.PBP, ty))):
        ys.remove(bref.PBP)  # ESPN's list for 2002-03 has holes, which the page fills
    return bref.count(pid, ty) + known + sum(t == ty for s in espn.many(espn.season_games, [(pid, y) for y in ys]) for _, t in s["games"])


def gather(a, b):
    """Fetch everything small that both players need, all at once: bios, season lists, every season log, league averages."""
    def one(pid):
        ex.submit(contextvars.copy_context().run, bref.bio, pid)
        return espn.many(espn.season_games, [(pid, y) for y in bref.seasons(pid) if y >= bref.first(pid)])
    with cf.ThreadPoolExecutor(6) as ex:
        ex.submit(espn.league)
        ex.submit(espn.team_net, espn.current_season())
        for f in [ex.submit(contextvars.copy_context().run, one, p) for p in dict.fromkeys((a, b))]:  # the copy carries this request's deadline
            f.result()


def picks_of(pid, mode, val, ty):
    """[(season, event id, type)] for the games asked for, from the seasons with play-by-play. bref.games has the older ones."""
    b, ys = seasons_of(pid)
    if mode == "season":
        ys = [val] if val in ys else ys[-1:]
    elif mode == "first":
        val = max(0, val - bref.count(pid, ty))
        ys = ys if val else []
    ys = [y for y in ys if y >= bref.first(pid)]
    picks, cups = [], {str(e) for e in ask.data.cup_finals()}  # ESPN files NBA Cup finals under the regular season; the league doesn't count them
    for y in ys:
        listed = [e for e, t in espn.season_games(pid, y)["games"] if t == ty]
        picks += [(y, e, ty) for e in ask.all_games(pid, y, ty, listed) if e not in cups]
        if mode == "first" and len(picks) >= val + 6:  # a few extras: all-star games are dropped later
            break
    if mode == "first":
        picks = picks[: val + 6]
    return picks


def player(pid, mode, val, ty, got, failed, old=()):
    b, picks = bref.bio(pid), picks_of(pid, mode, val, ty)
    missing = [e for _, e, _ in picks if e in failed]
    old, ys, before = list(old), seasons_of(pid)[1], bref.count(pid, ty)
    late = (val if val in ys else ys[-1:] == [bref.PBP] and bref.PBP) == bref.PBP if mode == "season" else not missing and (mode == "career" or val > before)  # whether 2002-03 is part of it
    new = bref.join(pid, [], engine.build(pid, picks, got=got), ty, mode != "first", late)
    if mode == "first":
        new = new[:max(0, val - before)]
    g, due = old + new, bref.due(pid, mode, val, ty) + len(new)
    if not g:
        raise HTTPException(502, f"ESPN isn’t sending {b['name']}’s games right now. Try again in a minute.") if missing else HTTPException(404, bref.nothing(pid, mode, val, ty))
    return {"bio": b, "seasons": seasons_of(pid)[1], "games": g, **({"of": due} if due > len(g) else {}), **({"missing": len(missing)} if missing else {})}


def met(a, b):
    """[(season, event id, type)] for every game both players' logs list."""
    ys = [y for y in sorted(set(seasons_of(a)[1]) & set(seasons_of(b)[1])) if y >= max(bref.first(a), bref.first(b))]
    A = {e: (y, e, t) for y in ys for e, t in espn.season_games(a, y)["games"]}
    B = {e for y in ys for e, _ in espn.season_games(b, y)["games"]}
    return [A[e] for e in A if e in B and A[e][0] >= 2003]


def h2h(a, b, failed=()):
    out, games = [], [m for m in met(a, b) if m[1] not in failed]
    for (y, e, ty), g in zip(games, espn.many(espn.game, [(m[1],) for m in games])):
        pa, pb = g["players"].get(a), g["players"].get(b)
        if pa and pb and pa["t"] != pb["t"] and pa["min"] and pb["min"]:
            out.append({"d": g["date"], "ty": ty, "a": [pa["min"], pa["pm"], *pa["b"]], "b": [pb["min"], pb["pm"], *pb["b"]],
                        "sc": [g["teams"][pa["t"]]["pts"], g["teams"][pb["t"]]["pts"]], "t": [g["teams"][pa["t"]]["abbr"], g["teams"][pb["t"]]["abbr"]]})
    return out


def shared(a, b, ty):
    """How many games to compare when nobody said: as many as both have played."""
    return max(1, min(count(a, ty), count(b, ty), 400))


def wanted(a, b, mode, n, sa, sb, ty):
    """{(season, event id): [players who need it replayed]}: both players' games and every meeting, so it all loads in one trip."""
    want = {(y, e): [] for y, e, _ in met(a, b)}
    for pid, val in ((a, sa), (b, sb)):
        for y, e, _ in picks_of(pid, mode, (n or shared(a, b, ty)) if mode == "first" else val, ty):
            want.setdefault((y, e), []).append(pid)
    return want


def compare(a, b, mode="first", n=0, sa=0, sb=0, ty=2, key=""):
    a, b = bref.canon(a), bref.canon(b)
    gather(a, b)
    if mode == "first" and not n:
        n = shared(a, b, ty)
    want = wanted(a, b, mode, n, sa, sb, ty)
    old = [bref.games(p, mode, n if mode == "first" else v, ty, lambda text: progress.__setitem__(key, text)) for p, v in ((a, sa), (b, sb))]

    def tick(i, total):
        progress[key] = f"{i} of {total} games"
    got, failed = fast.pieces(want, tick)
    failed = set(failed)
    A, B = player(a, mode, n if mode == "first" else sa, ty, got, failed, old[0]), player(b, mode, n if mode == "first" else sb, ty, got, failed, old[1])
    if mode == "first":
        n = min(n, max(x.get("of", len(x["games"])) for x in (A, B)))
    ys = {str(g["s"]) for x in (A, B) for g in x["games"]}
    lg, early = bref.leagues(), bref.h2h(a, b, cached_only=True)  # older meetings follow the page when they still have to be fetched
    return {"a": A, "b": B, "mode": mode, "n": n, "ty": ty, "lg": {y: lg.get(y) or lg[max(lg)] for y in ys}, "h2h": (early or []) + h2h(a, b, failed), "h2h_ready": early is not None, "asof": time.strftime("%Y-%m-%d"), **({"failed": len(failed)} if failed else {})}


@app.get("/", response_class=HTMLResponse)
def home():
    # Every file's address carries its fingerprint, so a browser never runs an old copy after an update.
    page = re.sub(r'"static/([\w.]+)"', lambda m: f'"static/{m[1]}?v={hashlib.sha256((STATIC / m[1]).read_bytes()).hexdigest()[:10]}"', PAGE.read_text())
    if not LIVE:
        import demo
        page = demo.page(page)
    return HTMLResponse(page, headers={"Cache-Control": "no-cache"})


@live.get("/api/search")
def search(q: str):
    return bref.search(q[:60]) if len(q.strip()) > 1 else []


@live.get("/api/progress")
def prog(key: str):
    return {"text": progress.get(key, "")}


def check(a, b, mode, n, ty, key=""):
    if not (bref.valid(a) and bref.valid(b)) or mode not in ("first", "season", "career") or ty not in (2, 3) or not 0 <= n <= 2000 or len(key) > 40:
        raise HTTPException(422, "Bad request")


@live.get("/api/compare")
def api(request: Request, a: str, b: str, mode: str = "first", n: int = 0, sa: int = 0, sb: int = 0, ty: int = 2, key: str = ""):
    check(a, b, mode, n, ty, key)
    bref.start()
    try:
        body = answer((bref.canon(a), bref.canon(b), mode, n, sa, sb, ty), key)
        if "gzip" in request.headers.get("accept-encoding", ""):
            return Response(body, media_type="application/json", headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
        return Response(gzip.decompress(body), media_type="application/json")
    except HTTPException:
        raise
    except Exception as e:
        print("compare failed", (a, b, mode, n, sa, sb, ty), repr(e), file=sys.stderr)
        raise HTTPException(502, "Couldn’t load the data for that comparison. Try again in a minute.")
    finally:
        progress.pop(key, None)


def fingerprint(a, b, mode, n, sa, sb, ty):
    """Changes whenever the finished comparison would. Anything new that compare() reads from outside must be added here."""
    gather(a, b)
    if mode == "first" and not n:
        n = shared(a, b, ty)
    picks = [picks_of(p, mode, n if mode == "first" else v, ty) for p, v in ((a, sa), (b, sb))]
    ys = sorted({y for x in picks for y, *_ in x})
    lg = espn.league()
    parts = [CODE, n, picks, met(a, b), bref.state(a, b), [seasons_of(p) for p in (a, b)], espn.many(espn.team_net, [(y,) for y in ys]), [lg.get(str(y)) or lg[max(lg)] for y in ys]]
    parts.append([reasons.fingerprint(pid) for pid in (a, b)])
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest().encode()


def answer(k, key=""):
    """The finished comparison, gzipped: from memory, else from disk if nothing behind it changed, else worked out now."""
    with lock:
        hit = memo.get(k)
        one = working.setdefault(k, threading.Lock())
    if hit and time.time() - hit[0] < 900:
        return hit[1]
    with one:  # two people asking for the same thing wait for one answer
        with lock:
            hit = memo.get(k)
        if hit and time.time() - hit[0] < 900:
            return hit[1]
        p = espn.CACHE / "out" / f"{'-'.join(map(str, k))}-{bref.SHAPE}.bin"  # 64 characters of fingerprint, 10 of date, then the gzipped answer
        old, today = p.read_bytes() if p.exists() else b"", time.strftime("%Y-%m-%d").encode()
        checked = time.time()
        try:
            fp = fingerprint(*k)
            if old[:64] == fp:
                body = old[74:]
                if old[64:74] != today:  # same data, checked again today
                    body = gzip.compress(gzip.decompress(body).replace(b'"asof":"' + old[64:74], b'"asof":"' + today), 5)
                    espn.save(p, fp + today + body)
            else:
                d = compare(*k, key)
                body = gzip.compress(json.dumps(d, separators=(",", ":")).encode(), 5)
                if not d.get("failed") and all(espn.on_disk(e) for _, e in wanted(*k)):
                    espn.save(p, fp + today + body)
                    for x in sorted(p.parent.glob("*.bin"), key=lambda x: x.stat().st_mtime)[:-2000]:
                        x.unlink(missing_ok=True)
                else:
                    checked -= 840  # a game is still being played or could not be loaded: look again in a minute
        except HTTPException:
            raise
        except Exception as e:
            if not old:
                raise
            print("showing the saved copy", k, repr(e), file=sys.stderr)  # it carries its own "data as of" date
            return old[74:]
        with lock:
            memo[k] = (checked, body)
            while len(memo) > 50:
                memo.popitem(last=False)
        return body


@live.get("/api/preview")
def preview(a: str, b: str, mode: str = "first", n: int = 0, sa: int = 0, sb: int = 0, ty: int = 2):
    """Box-score totals from the season logs, ready long before the play-by-play."""
    check(a, b, mode, n, ty)
    a, b = bref.canon(a), bref.canon(b)
    if bref.has_old(a) or bref.has_old(b):
        raise HTTPException(404, "No quick look for older seasons")
    try:
        gather(a, b)
        if mode == "first" and not n:
            n = shared(a, b, ty)
        out = {}
        for s, pid, val in (("a", a, sa), ("b", b, sb)):
            picks = picks_of(pid, mode, n if mode == "first" else val, ty)
            logs = {y: espn.season_games(pid, y)["box"] for y in {p[0] for p in picks}}
            rows = [x for y, e, _ in picks if (x := logs[y].get(e))][: n if mode == "first" else None]
            out[s] = {"bio": espn.bio(pid), "n": len(rows), "sum": [sum(c) for c in zip(*rows)]}
        return out
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502, "No quick look available")


if LIVE:
    from setup_data import missing_required
    missing = missing_required()
    if missing:
        raise RuntimeError("Missing live data: " + ", ".join(missing) + ". See docs/DATA.md.")
    app.include_router(live)


def single_file():
    """The page with every local stylesheet, font and script inlined."""
    page = re.sub(r'<link rel="stylesheet" href="static/([\w.]+)">', lambda m: f"<style>{(STATIC / m[1]).read_text()}</style>", PAGE.read_text())
    page = re.sub(r'url\("static/([\w.]+\.woff2)"\)', lambda m: f'url("data:font/woff2;base64,{base64.b64encode((STATIC / m[1]).read_bytes()).decode()}")', page)
    return re.sub(r'<script src="static/([\w.]+)"></script>', lambda m: f"<script>{(STATIC / m[1]).read_text()}</script>", page)


def snapshot(out, a, b, live, n=0, embed=False):
    """Write a self-contained copy of the page with the data baked in."""
    d = bref.finish(compare(a, b, "first", n))
    d["live"], d["embed"] = live, embed
    blob = json.dumps(d, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/")
    Path(out).write_text(single_file().replace("window.DATA=null", "window.DATA=" + blob))


if __name__ == "__main__":  # python app.py OUT A B LIVE_URL N [embed]
    snapshot(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]), "embed" in sys.argv)
