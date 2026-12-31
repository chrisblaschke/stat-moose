"""Compare old seasons, as the page computes them, with the published Basketball-Reference season lines. Needs node."""
import json, pickle, subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch
import bref

SEASONS = ["fulksjo01:1947", "mikange01:1950", "cousybo01:1957", "russebi01:1965", "chambwi01:1962", "roberos01:1962", "westje01:1970", "abdulka01:1972", "ervinju01:1981", "abdulka01:1974", "maravpe01:1977", "malonmo01:1979",
           "birdla01:1986", "johnsma02:1987", "jordami01:1988", "jordami01:1996", "olajuha01:1994", "stockjo01:1991", "onealsh01:2000", "garneke01:2002", "bryanko01:2001", "russebi01:1962:3", "abdulka01:1980:3", "jordami01:1993:3"]
JS = """
const window={DATA:null},el=new Proxy(function(){},{get:(t,k)=>k==='classList'?{add(){}}:k===Symbol.iterator?[][Symbol.iterator]:el,apply:()=>el,set:()=>true});
const document={querySelector:()=>el,querySelectorAll:()=>[],body:{dataset:{},classList:{add(){}}},getElementById:()=>null},location={hash:'#x=1'},history={replaceState(){}},addEventListener=()=>{},fetch=()=>new Promise(()=>{}),setInterval=()=>0;
%s
D={lg:DATA.lg};console.log(JSON.stringify(DATA.sets.map(x=>{cache.clear();const g=x.pick?x.pick.map(i=>DATA.pool[x.of][i]):x;const m=calc(g,{garb:0,basis:'game'});delete m.vs;return m})));
"""


def page_numbers(sets, years=None, pool=()):
    src = "".join((Path("static") / f).read_text() + "\n" for f in ("old.js", "app.js"))
    src = src[: src.rindex("\nif(window.DATA)")] + "\n"  # everything but the line that starts the page
    code = "const DATA=JSON.parse(require('fs').readFileSync(0,'utf8'));" + JS % src
    r = subprocess.run(["node", "-e", code], input=json.dumps({"lg": {y: v for y, v in bref.leagues().items() if not years or int(y) in years}, "sets": sets, "pool": list(pool)}), capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stderr[-2000:])
    return json.loads(r.stdout)


# ---------- every player-season ----------
PUB = {}  # {(year, type): {player: published row}}


def ready(file, empty):
    """In each worker: published totals from the league tables, the same numbers as on 2,900 player pages. empty: as on a computer that has no logs saved."""
    PUB.update(pickle.loads(Path(file).read_bytes()))
    seasons = {}
    for (y, ty), rows in sorted(PUB.items()):
        for s, t in rows.items():
            seasons.setdefault(s, {})[f"{y}-{ty}"] = {"totals_stats": {k: v for k, v in t.items() if v is not None}}
    bref.profile = lambda s, fresh=False: {"seasons": seasons.get(s, {})}
    rows, grades = bref.season_rows, bref.game_bpm
    bref.bio = lambda pid: {"name": pid}
    bref.season_rows = lambda s, y, ty, wait=True: rows(s, y, ty, wait=False)  # what is here now, dashes included
    bref.game_bpm = lambda s, y, wait=True: grades(s, y, wait=False)  # not compared here, and each one unread is a page to fetch
    if empty:
        bref.log_file = lambda s, y: "br/log/none"  # never there, and never written: reading a page is an error in this run
        bref.page_log = lambda s, y: sys.exit(f"{s} {y} asked for a page")


def lacks_page(s, y):
    return bref.needs_page(s, y) and not (bref.espn.CACHE / bref.log_file(s, y)).exists()


def judge(y, ty, s, m):
    """What is wrong with the page's numbers for a whole season."""
    t, wrong = PUB[y, ty][s], []
    say = lambda what, ours, theirs: wrong.append((what, s, y, ty, ours, theirs))
    if m["n"] != t["games"]:
        say("games", m["n"], t["games"])
    for k, stat in (("pts", "pts"), ("reb", "trb"), ("ast", "ast"), ("stl", "stl"), ("blk", "blk"), ("tov", "tov"), ("f3", "fg3"), ("fta", "fta"), ("min", "mp")):
        if m[k] is not None and t[stat] is not None and abs(m[k] - t[stat] / t["games"]) > 1e-6 * (1 + m[k]):
            say(k, m[k], t[stat] / t["games"])
    three = [0, 0] if y < 1980 else [t["fg3"], t["fg3a"]]
    for k, made, tried in (("fgp", t["fg"], t["fga"]), ("f3p", *three), ("ftp", t["ft"], t["fta"]), ("f2p", *(None if None in x else x[0] - x[1] for x in ((t["fg"], three[0]), (t["fga"], three[1])))), ("ts", t["pts"] / 2, None if None in (t["fga"], t["fta"]) else t["fga"] + 0.44 * t["fta"])):
        if m[k] is not None and None not in (made, tried) and (not tried or abs(m[k] - made / tried) > 1e-6):
            say(k, m[k], tried and made / tried)
    for k, top in [(k, 1) for k in ("p20", "p30", "p40", "dd", "td", "win", "fgp", "f2p", "f3p", "ftp", "rim", "short", "mid", "tpar", "usg", "astp", "drbp", "orbp", "stlp", "blkp", "tovp")] + [("efg", 1.5), ("ts", 1.5)]:  # 150%: all threes, all made
        if m[k] is not None and not 0 <= m[k] <= top:
            say(k + " outside its range", m[k], top)
    return wrong


def one_year(y):
    """Whole seasons and playoffs of everyone in one year who hasn't played on ESPN's side of 2002-03."""
    sets, waiting = {}, 0
    for ty in (2, 3):
        for s in PUB[y, ty]:
            if lacks_page(s, y):
                waiting += 1  # the page would fetch his log first
            elif y < bref.PBP or bref.canon(s) == s:
                sets[s, ty] = bref.season_rows(s, y, ty, wait=False)
    keys = [k for k in sets if sets[k]]
    out = page_numbers([sets[k] for k in keys], [y]) if keys else []
    return len(keys), waiting, len(sets) - len(keys), [w for (s, ty), m in zip(keys, out) for w in judge(y, ty, s, m)]


def espn_side(s):
    """2002-03 as the page builds it from ESPN, and a first-N selection that runs from the older games into it."""
    import app, fast
    y, pid, sets, wrong, down = bref.PBP, bref.canon(s), [], [], 0
    if pid == s:
        return 0, 0, 0, []
    for ty in (2, 3):
        if s not in PUB[y, ty] or lacks_page(s, y):
            continue
        before, n = bref.count(pid, ty), app.count(pid, ty)
        if n != before + PUB[y, ty][s]["games"]:
            wrong.append(("number of games", s, y, ty, n, before + PUB[y, ty][s]["games"]))
        for mode, val in (("season", y), ("season", 0), ("first", before + 5), ("first", max(1, min(n, 400))), ("first", 10)):  # careers end here in this check, so no season given means this one
            if mode == "first" and any(lacks_page(s, z) for z in bref.seasons(pid) if z < y):
                continue
            picks = app.picks_of(pid, mode, val, ty)
            got, failed = fast.pieces({(z, e): [pid] for z, e, _ in picks}, lambda *_: None)
            if failed:
                down += 1  # ESPN didn't send every game
                continue
            used, rows = [], bref.season_rows
            bref.season_rows = lambda s, y, ty, wait=True: used.append(y) or rows(s, y, ty)
            try:
                p = app.player(pid, mode, val, ty, got, set(failed), bref.games(pid, mode, val, ty, lambda _: None))
            except Exception as e:
                wrong.append(("no games shown", s, y, ty, getattr(e, "detail", repr(e)), PUB[y, ty][s]["games"]))
                continue
            finally:
                bref.season_rows = rows
            g = p["games"]
            if mode == "first" and val <= before and y in used:
                wrong.append(("2002-03 loaded for nothing", s, y, ty, val, before))
            if mode == "season":
                sets.append((ty, g))
            elif not (len(g) <= p.get("of", len(g)) <= val and [x["d"] for x in g] == sorted(x["d"] for x in g) and sum(x["s"] == y for x in g) <= max(0, val - before) and not any("tot" in x for x in g)):
                wrong.append(("first games into 2002-03", s, y, ty, len(g), val))
    out = page_numbers([g for _, g in sets], [y]) if sets else []
    for (ty, g), m in zip(sets, out):  # what play-by-play counts belongs to the games that have it, and no others
        plays = [x for x in g if x["pbp"]]
        total = lambda k, i: sum(seg[k][i] for x in plays for seg in x["seg"])
        for k, a, b in (("astpts", total("a", 0), len(plays)), ("step", total("m", 2), len(plays)), ("dunk", total("m", 3), len(plays)), ("cpts", total("c", 0), len(plays)), ("self", total("m", 1), total("m", 0))):
            if (m[k] is None) != (not b) or b and abs(m[k] - a / b) > 1e-6:
                wrong.append((k + " from play-by-play", s, y, ty, m[k], b and a / b))
    return len(sets), down, 0, wrong + [w for (ty, _), m in zip(sets, out) for w in judge(y, ty, s, m)]


def parts(names):
    """First 1, 10, 60, 99 and 300 games, and the middle third of a career, for some players with games before 2002-03."""
    pool, todo, wrong, waiting = [], [], [], 0
    for s in names:
        for ty in (2, 3):
            ys = [y for y in bref.seasons(s) if f"{y}-{ty}" in bref.profile(s)["seasons"]]
            if not ys:
                continue
            if any(lacks_page(s, y) for y in ys):
                waiting += 1
                continue
            by = {y: bref.season_rows(s, y, ty, wait=False) for y in ys}
            rows = [r for y in ys for r in by[y]]
            at, before = {id_(r): i for i, r in enumerate(rows)}, {y: sum(bref.count_in(s, z, ty) for z in ys if z < y) for y in ys}
            for n in (1, 10, 60, 99, 300):
                got = bref.games(s, "first", n, ty, lambda _: None)
                used = [at[id_(r)] for r in got]
                fine = len(got) <= min(n, sum(bref.count_in(s, y, ty) for y in ys)) and used == sorted(set(used)) and not any("tot" in r for r in got)
                for y in ys:  # the earliest of each season, and none that could be past the n-th
                    mine = [r for r in got if r["s"] == y]
                    lost = max(0, bref.count_in(s, y, ty) - len(by[y]))
                    room = n - before[y]
                    fine &= [id_(r) for r in mine] == [id_(r) for r in by[y][: len(mine)]] and (not mine or room > 0) and (not mine or len(mine) + lost <= room or len(mine) == min(len(by[y]), bref.count_in(s, y, ty)) <= bref.count_in(s, y, ty) <= room)
                    if room >= bref.count_in(s, y, ty):
                        fine &= len(mine) == min(len(by[y]), bref.count_in(s, y, ty))
                if not fine:
                    wrong.append((f"first {n}: which games", s, ys[0], ty, len(got), n))
                if got:
                    todo.append((f"first {n}", s, ys[0], ty, len(pool), used, False))
            if len(rows) > 5:
                todo.append(("middle", s, ys[0], ty, len(pool), list(range(len(rows) // 3, 2 * len(rows) // 3)), True))
            pool.append(rows)
    plain = [[{k: v for k, v in r.items() if k != "tot"} for r in rows] for rows in pool]
    out = page_numbers([{"pick": t[5], "of": 2 * t[4] + t[6]} for t in todo], pool=[x for pair in zip(plain, pool) for x in pair]) if todo else []
    P = {k: i for i, k in enumerate(bref.KEYS)}
    for (what, s, y, ty, at, used, middle), m in zip(todo, out):
        rows, part = pool[at], [pool[at][i] for i in used]
        whole = [r["tot"] for r in part if "tot" in r and middle and sum(x["s"] == r["s"] for x in part) == r["tot"]["n"]]  # a season that lies wholly inside uses its published totals
        own = [r for r in part if not any(r["s"] == t["s"] for t in whole)]
        for k, bit, val in (("pts", None, lambda p: p[13]), ("reb", "REB", lambda p: p[6] + p[7]), ("ast", "AST", lambda p: p[P["ast"]]), ("stl", "STL", lambda p: p[P["stl"]]), ("blk", "BLK", lambda p: p[P["blk"]]), ("tov", "TOV", lambda p: p[P["tov"]]), ("fta", "FTA", lambda p: p[P["fta"]]), ("min", "MIN", None)):
            have = [(x, n) for x, n in [*((r, 1) for r in own), *((t, t["g"]) for t in whole)] if bit is None or x["has"] & bref.BITS[bit]]
            total = sum(x["seg"][0]["sec"] / 60 if val is None else val(x["seg"][0]["p"]) for x, _ in have)
            games = sum(n for _, n in have)
            if (m[k] is None) != (not games) or games and abs(m[k] - total / games) > 1e-6 * (1 + m[k]):
                wrong.append((f"{what}: {k}", s, y, ty, m[k], games and total / games))
    return len(todo), waiting, 0, wrong


def id_(r):
    return r["id"], r["tm"], r["d"]


def every():
    """Run the page's own arithmetic over every player up to 2002-03: whole seasons against the published row, parts of careers against the sum of the games used.
    Each number must be right or a dash. Twice, because the page must be right with no logs saved and with all of them."""
    import old_games
    from collections import Counter
    from concurrent.futures import ProcessPoolExecutor
    ks = [(y, ty) for y in range(1947, bref.PBP + 1) for ty in (2, 3)]
    with ProcessPoolExecutor(10) as ex, tempfile.NamedTemporaryFile() as f:
        pub = dict(zip(ks, ex.map(old_games.published, *zip(*ks))))
        f.write(pickle.dumps(pub))
        f.flush()
        bad, names = 0, sorted({s for rows in pub.values() for s in rows})
        late = sorted({s for ty in (2, 3) for s in pub[bref.PBP, ty]})
        for empty in (True, False):
            print("With no logs saved:" if empty else "With the logs saved here:")
            with ProcessPoolExecutor(10, initializer=ready, initargs=(f.name, empty)) as ex:
                for what, got in (("whole seasons before 2002-03, and 2002-03 for players ESPN lacks", ex.map(one_year, range(1947, bref.PBP + 1))), ("2002-03 seasons built from ESPN", ex.map(espn_side, late)), ("parts of careers", ex.map(parts, [names[i::60] for i in range(60)]))):
                    got = list(got)
                    wrong = [w for g in got for w in g[3]]
                    bad += len(wrong)
                    print(f"  {what}: {sum(g[0] for g in got)} checked, {len({w[1:4] for w in wrong})} with a wrong number. {sum(g[1] for g in got)} need pages that aren't here, {sum(g[2] for g in got)} have no game records anywhere", flush=True)
                    for k, n in Counter(w[0] for w in wrong).most_common(14):
                        print(f"    {k}: {n}", [w[1:] for w in wrong if w[0] == k][:3])
    return bad


CAREERS = {"1035": (1072, 32292), "abdulka01": (1560, 38387), "malonka01": (1476, 36928), "chambwi01": (1045, 31419), "birdla01": (897, 21791), "johnsma02": (906, 17707), "ervinju01": (836, 18364), "russebi01": (963, 14522), "215": (1392, 26496), "261": (1462, 26071), "110": (1346, 33643), "614": (1207, 28596), "westje01": (932, 25192), "roberos01": (1040, 26710)}
HONORS = {"jamesle01": {"MVP": 4, "Championships": 4, "Finals MVP": 4}, "jordami01": {"All-Star": 14, "MVP": 5, "Championships": 6, "Finals MVP": 6, "All-NBA": 11, "All-Defensive": 9, "Scoring titles": 10}, "abdulka01": {"All-Star": 19, "MVP": 6, "Championships": 6, "Finals MVP": 2, "All-NBA": 15, "All-Defensive": 11},
          "russebi01": {"All-Star": 12, "MVP": 5, "Championships": 11, "All-NBA": 11}, "chambwi01": {"All-Star": 13, "MVP": 4, "Championships": 2, "All-NBA": 10, "Scoring titles": 7}, "birdla01": {"All-Star": 12, "MVP": 3, "Championships": 3, "Finals MVP": 2, "All-NBA": 10}, "johnsma02": {"All-Star": 12, "MVP": 3, "Championships": 5, "Finals MVP": 3, "All-NBA": 10},
          "duncati01": {"All-Star": 15, "MVP": 2, "Championships": 5, "Finals MVP": 3, "All-NBA": 15, "All-Defensive": 15}, "bryanko01": {"All-Star": 18, "MVP": 1, "Championships": 5, "Finals MVP": 2, "All-NBA": 15, "All-Defensive": 12}, "garneke01": {"All-Star": 15, "MVP": 1, "Championships": 1, "All-NBA": 9, "All-Defensive": 12}, "westje01": {"All-Star": 14, "Championships": 1, "Finals MVP": 1, "All-NBA": 12},
          "curryst01": {"MVP": 2, "Championships": 4, "Finals MVP": 1}, "doncilu01": {"Rookie of the Year": 1, "Conference finals MVP": 1}, "flaggco01": {"Rookie of the Year": 1, "All-Rookie": 1}}


def facts():
    """Career totals and honors against published ones, typed in by hand."""
    import app, unittest.mock as mock
    for pid, (g, pts) in CAREERS.items():
        rows = app.compare(pid, pid, "career")["a"]["games"]
        n = round(page_numbers([rows])[0]["pts"] * len(rows))
        print("ok  " if (len(rows), n) == (g, pts) else "DIFF", bref.bio(bref.canon(pid))["name"], f"{len(rows)} games {n:.0f} points, published {g} and {pts}")
    for s, want in HONORS.items():
        got = {k: n for k, n, _ in bref.honors(s)}
        print("ok  " if all(got.get(k) == n for k, n in want.items()) else "DIFF", s, {k: (got.get(k), n) for k, n in want.items() if got.get(k) != n} or "honors match")
    with mock.patch.object(bref, "honors", side_effect=OSError), mock.patch.object(bref, "h2h", side_effect=OSError):
        d = bref.finish({"a": {"bio": {"id": "1966", "honors_later": True}}, "b": {"bio": {"id": "110"}}, "h2h": [], "h2h_ready": False})
        print("ok  " if d["h2h_ready"] == "failed" and "honors_later" not in d["a"]["bio"] else "DIFF", "a saved copy survives failed lookups")
        say = lambda ok, *t: print("ok  " if ok else "DIFF", *t)
    def shown(s, y, k, n=None):  # what the page says for a season, or for its first n games
        m = page_numbers([bref.season_rows(s, y, 2, wait=False)[:n]])[0]
        return m[k] and m[k] * m["n"]
    for s, y, k, want in (("roberos01", 1972, "ast", 491), ("chambwi01", 1962, "reb", 2052), ("cousybo01", 1962, "reb", 261)):
        say(abs(shown(s, y, k) - want) < 0.01, s, y, k, round(shown(s, y, k), 1), "published", want)
    with patch.object(bref, "shipped", lambda s, f=bref.shipped: {y: [{**r, "ast": 1} for r in rs] for y, rs in f(s).items()}), patch.object(bref, "gaps", lambda s, y: {2: ["ast"], 3: []}), patch.object(bref, "log_file", lambda s, y: "none"):
        say(abs(shown("roberos01", 1972, "ast") - 491) < 0.01 and shown("roberos01", 1972, "ast", 20) is None, "a stat that doesn't add up uses the published total for the season, and a dash for part of it")
    def one(s, y, d):
        return next(r for ty in (2, 3) for r in bref.season_rows(s, y, ty, wait=False) if r["d"] == d)
    r = one("abdulka01", 1974, "1974-03-29")
    say(all(r["has"] & bref.BITS[b] for b in ("STL", "BLK")) and r["seg"][0]["p"][9:11] == [4, 6], "Abdul-Jabbar's 4 steals and 6 blocks on 1974-03-29 show, though his rebounds have no split")
    m = page_numbers([[one("barryri01", 1980, "1980-01-13")]])[0]
    say(m["f2p"] is None and m["f3p"] is None and m["f3"] is not None and m["fgp"] is not None, "Barry's 1980-01-13: threes made and field goal % show, 2-point % is a dash without three-point attempts")
    rows = bref.season_rows("roberos01", 1971, 2, wait=False)
    dd, known = page_numbers([rows])[0]["dd"], sum(bool(r["has"] & bref.BITS["DD"]) for r in rows)
    say(dd is not None and abs(dd * known - round(dd * known)) < 1e-6, "Robertson's 1970-71 double-doubles:", round(dd * known), "in", known, "games with what they need, of", len(rows))
    r = one("johnsma02", 1982, "1982-03-14")
    say(r["has"] & bref.BITS["TD"] and page_numbers([[r]])[0]["td"] == 1, "Johnson's 13, 11 and 13 on 1982-03-14 is a triple-double, whatever his steals were")
    for s, y, ty, games, pts in (("schafbo01", 1956, 3, 4, 11), ("butleal01", 1962, 2, 59, 827), ("colemja01", 1956, 2, 75, 957)):
        m = page_numbers([bref.season_rows(s, y, ty, wait=False)])[0]
        say(m["n"] == games and abs(m["pts"] * games - pts) < 0.01, s, y, "averages use the published", games, "games and", pts, "points")
    m = page_numbers([bref.season_rows("watsobo01", 1955, 2, wait=False)])[0]
    say(m["n"] == 63 and abs(m["pts"] - 175 / 63) < 1e-6, "Bobby Watson's 1954-55:", round(m["pts"], 2), "points in", m["n"], "games")
    rows = bref.season_rows("colemja01", 1956, 2, wait=False)
    say(abs(page_numbers([rows])[0]["win"] - sum(r["sc"][0] > r["sc"][1] for r in rows) / len(rows)) < 1e-9, "wins are counted over the games listed")
    rows = bref.season_rows("abdulka01", 1983, 2, wait=False)
    say(not any(r["has"] & bref.BITS["DD"] for r in rows if "stl" in r.get("gap", []) and sum(x >= 10 for x in (r["seg"][0]["p"][13], sum(r["seg"][0]["p"][6:8]), *r["seg"][0]["p"][8:11])) == 1), "steals past the published total settle no double-double")
    made = [(r["d"], p) for s in ("johnsma02", "birdla01", "cousybo01", "chambwi01") for y in bref.shipped(s) for r in bref.season_rows(s, y, 2, wait=False) for p in [r["seg"][0]["p"]]]
    say(not [d for d, p in made if any(x != int(x) for x in p)], "no game has an estimated number, of", len(made))
    met = bref.h2h("chambwi01", "russebi01")
    say(len(met) == 143 and any(m["d"] == "1960-02-23" for m in met), "Chamberlain and Russell met", len(met), "times, published 143")
    pm = [m["a"][1:2] + m["b"][1:2] for m in bref.h2h("1035", "261") if m["d"] == "1997-01-15"]
    say(pm == [[15, -20]], "Jordan and Garnett's plus/minus on 1997-01-15:", pm)
    ot = {r["ot"] for s in ("stockjo01", "drexlcl01") for r in bref.log(s, 1993) if r["d"] == "1993-04-15"}
    say(len(ot) == 1, "both teams have the same overtime on 1993-04-15:", ot)
    first = bref.games(bref.canon("1035"), "first", 82, 2, lambda t: None)
    say(len({r["bpm"][0] for r in first}) > 40 and not any(r.get("sb") for r in first), "an export of Jordan's first 82 games has each game's own Box Plus/Minus")
    import contextvars, time
    def late():
        bref.start(1)
        t = time.time()
        try:
            bref.fetch("players/a/")
        except bref.Later:
            pass
        return time.time() - t
    q = open("/tmp/bref-queue.lock", "a+")
    import fcntl
    fcntl.flock(q, fcntl.LOCK_EX)
    took = contextvars.copy_context().run(late)
    fcntl.flock(q, fcntl.LOCK_UN)
    print("ok  " if took < 1.5 else "DIFF", f"a busy queue hands back after {took:.1f} s, limit 1")


if __name__ == "__main__" and sys.argv[1:] == ["every"]:
    sys.exit(bool(every()))
if __name__ == "__main__" and sys.argv[1:] == ["facts"]:
    facts()
elif __name__ == "__main__":
    want = [(a, int(b), int(t[0]) if t else 2) for a, b, *t in (x.split(":") for x in sys.argv[1:] or SEASONS)]
    got = page_numbers([bref.season_rows(*w) for w in want])
    PAIRS = [("pts", "pts_per_g"), ("reb", "trb_per_g"), ("ast", "ast_per_g"), ("stl", "stl_per_g"), ("blk", "blk_per_g"), ("tov", "tov_per_g"), ("fgp", "fg_pct"), ("ts", "ts_pct"), ("per", "per"), ("ws", "ws_per_48"), ("bpm", "bpm"), ("vorp", "vorp"), ("usg", "usg_pct"), ("astp", "ast_pct"), ("drbp", "drb_pct"), ("orbp", "orb_pct"), ("stlp", "stl_pct"), ("blkp", "blk_pct"), ("tovp", "tov_pct")]
    worst = {}
    for (s, y, ty), m in zip(want, got):
        i = bref.profile(s)["seasons"][f"{y}-{ty}"]
        pub = {**i.get("advanced", {}), **{f"{k}_per_g": v / i["totals_stats"]["games"] for k, v in i["totals_stats"].items() if k in ("pts", "trb", "ast", "stl", "blk", "tov")}, **{k: v for k, v in i["totals_stats"].items() if k.endswith("_pct")}}
        line = []
        for k, p in PAIRS:
            a, b = m.get(k), pub.get(p)
            if a is None and b is None:
                continue
            if k in ("usg", "astp", "drbp", "orbp", "stlp", "blkp", "tovp") and a is not None:
                a *= 100
            if k == "vorp" and a is not None:
                a *= m["n"] / 82
            line.append(f"{k} {'–' if a is None else round(a, 3)}/{'–' if b is None else round(b, 3)}")
            if a is not None and b is not None:
                worst.setdefault(k, []).append((abs(a - b), s, y))
        print(s, y, "playoffs" if ty == 3 else "", f"{m['n']}/{i['totals_stats']['games']:.0f} games |", ", ".join(line))
    print("\nLargest and average gap (ours / published):")
    for k, v in worst.items():
        print(f"  {k}: {max(v)[0]:.3f} ({max(v)[1]} {max(v)[2]}), average {sum(x[0] for x in v) / len(v):.3f} over {len(v)}")
