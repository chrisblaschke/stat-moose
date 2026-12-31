"""Every NBA player's every game, stored so any question can be answered in milliseconds.

Box scores (1993-94 on) and play-by-play (2002-03 on) come from sportsdataverse (ESPN data),
last night's games straight from ESPN. Before 1993-94, box scores come from data/games.parquet and season totals from Basketball-Reference.
Play-by-play goes through espn.compact() and engine.py unchanged, so these rows are the same ones the comparison page uses.

  uv run python setup_data.py check   # first time: read docs/DATA.md before downloading
  uv run python ask_data.py build     # rebuild question tables, not the full set of required seeds
  uv run python ask_data.py refresh   # new games only; the server also runs this by itself
"""
import math, collections, concurrent.futures as cf, datetime, gzip, json, os, re, statistics, sys, tempfile, time, unicodedata, urllib.error, urllib.request, zlib
from pathlib import Path
import duckdb, numpy as np, pyarrow as pa, pyarrow.parquet as pq
import engine, espn

DIR = espn.CACHE / "ask"
REL = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download"
BR = "https://www.basketball-reference.com/"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
FIRST, FIRST_PBP = 1994, 2003
OLD_V = 2  # the same for the season totals before 1993-94
PBP_V = 7  # raise this when engine.py or the play-by-play tables change, so seasons already on disk are built again
STATS = espn.STATS
NS = len(STATS)
SOLID = 2009  # from this season on nearly every game has play-by-play that adds up; before it some teams miss many
SEG = 100  # numbers per half of a row (normal time, garbage time); see LAYOUT
QCOLS = ["gid", "pid", "q", "left", "garb", "clutch", *STATS, "sec", "tp", "op", "np", "nop"]
MCOLS = [*QCOLS[:6], "mg", *QCOLS[6:]]  # the same pieces cut once more, by how far his team was ahead (or behind, below 0) at that moment
SHOT = {"gid": pa.int32(), "pid": pa.int32(), "q": pa.int8(), "t": pa.float32(), "made": pa.int8(), "three": pa.int8(), "ast": pa.int8(), "d": pa.int16(), "x": pa.float32(), "y": pa.float32(), "kind": pa.string(), "clutch": pa.int8(), "garb": pa.int8()}


def fold(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", s.replace("-", " "))).strip()


def dec(x, n=1):
    """A number to n places, halves away from zero: 33 of 80 is 41.3%, not 41.2%. The page's own R() in static/app.js does the same, tolerance included."""
    p = 10 ** n
    r = math.floor(abs(x) * p + .5 + 1e-9) / p
    return f"{-r if x < 0 and r else r:.{n}f}"


# ---------- downloads ----------
def download(kind, prefix, y, ttl=None):
    """Yearly parquet file. ttl: seconds before asking again whether a newer one exists."""
    p = DIR / "raw" / f"{prefix}_{y}.parquet"
    if p.exists() and (ttl is None or time.time() - p.stat().st_mtime < ttl):
        return p
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".{os.getpid()}.tmp")
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{REL}/{kind}/{prefix}_{y}.parquet", headers={"User-Agent": UA}), timeout=60) as r, open(tmp, "wb") as f:
            while b := r.read(1 << 20):
                f.write(b)
        pq.ParquetFile(tmp)
        tmp.replace(p)
    except Exception as e:
        tmp.unlink(missing_ok=True)
        if not p.exists():
            raise RuntimeError(f"couldn't download {p.name}: {e!r}")
    return p


def bref(path, ttl=None):
    """One Basketball-Reference page, cached on disk, never faster than one every 3 seconds across processes."""
    import fcntl
    name = {"leagues/NBA_": "NBA_", "leagues/BAA_": "BAA_", "playoffs/NBA_": "PO_"}
    for k, v in name.items():
        if path.startswith(k):
            f = DIR / "br" / (v + path[len(k):] + ".gz")
            break
    else:
        f = DIR / "br" / (path.strip("/").replace("/", "_") + ".html.gz")
    if f.exists() and (ttl is None or time.time() - f.stat().st_mtime < ttl):
        return gzip.decompress(f.read_bytes()).decode()
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(Path(tempfile.gettempdir()) / "bref-queue.lock", "a+") as lk:  # the same queue bref.py waits in; the file holds when the next request may go
        fcntl.flock(lk, fcntl.LOCK_EX)
        lk.seek(0)
        wait = float(lk.read() or 0) - time.time()
        if wait > 60:
            raise RuntimeError(f"Basketball-Reference is limiting requests for another {round(wait / 60) + 1} minutes")
        time.sleep(max(0, wait))
        pause = 3.1
        try:
            h = urllib.request.urlopen(urllib.request.Request(BR + path, headers={"User-Agent": UA}), timeout=30).read()
        except urllib.error.HTTPError as e:
            if e.code == 429:
                pause = float(e.headers.get("Retry-After") or 900)
            raise
        finally:
            lk.seek(0)
            lk.truncate()
            lk.write(str(time.time() + pause))
            lk.flush()
    time.sleep(0.1)  # lets whoever else is waiting go next, such as someone looking at a page
    tmp = f.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(h))
    tmp.replace(f)
    return h.decode()


# ---------- box scores ----------
BOX = """select game_id gid, season::smallint s, season_type::tinyint ty, game_date d, athlete_id pid, athlete_display_name n, athlete_position_abbreviation pos,
 team_id tid, team_abbreviation tm, home_away='home' h, opponent_team_id oid, opponent_team_abbreviation opp, team_score sc, opponent_team_score osc, minutes::smallint m, starter st,
 field_goals_made fg, field_goals_attempted fga, three_point_field_goals_made f3, three_point_field_goals_attempted f3a, free_throws_made ft, free_throws_attempted fta,
 offensive_rebounds orb, defensive_rebounds drb, assists ast, steals stl, blocks blk, turnovers tov, fouls pf, points pts,
 case when season>=2002 then try_cast(replace(plus_minus,'+','') as smallint) end pm
 from read_parquet('{f}') where athlete_id is not null and points is not null and minutes is not null and not coalesce(did_not_play,false) and team_id<=30 and opponent_team_id<=30
 and (minutes>0 or points+field_goals_attempted+free_throws_attempted+rebounds+assists+steals+blocks+turnovers+fouls>0)"""


def box_score(g):
    """The players' lines of one game ({} if we don't have it), in the shape espn.compact makes."""
    if not (DIR / "box.parquet").exists():
        return {}
    k = "fg fga f3 f3a ft fta orb drb ast stl blk tov pf pts".split()
    rows = duckdb.connect().execute(f"select pid,n,tid,st,m,pos,pm,{','.join(k)} from read_parquet('{DIR / 'box.parquet'}') where gid=? and pid>0", [int(g["id"])]).fetchall()
    return {str(r[0]): {"n": r[1], "t": str(r[2]), "st": bool(r[3]), "min": r[4] or 0, "ej": False, "pos": r[5] or "", "pm": r[6] or 0, "b": [x or 0 for x in r[7:]]} for r in rows if str(r[2]) in g["teams"]}


def cup_finals():
    """NBA Cup championship games: ESPN files them under the regular season, but the league doesn't count them."""
    known = {401607495: "2023-12-09", 401734908: "2024-12-17", 401809839: "2025-12-16"}
    f = DIR / "cup.json"
    if f.exists():
        known |= {int(k): v for k, v in json.loads(f.read_text()).items()}
    return known


def live_games():
    """Finished games from the last few days that the daily file may not have yet. Also spots this season's NBA Cup final."""
    out, cups = {}, cup_finals()
    today = datetime.date.today()
    for back in range(3):
        d = (today - datetime.timedelta(back)).strftime("%Y%m%d")
        for e in espn.get(f"{espn.SITE}/scoreboard?dates={d}").get("events", []):
            if e["season"]["type"] in (2, 3) and e["status"]["type"].get("completed"):
                out[int(e["id"])] = (e["season"]["year"], e["season"]["type"])
                if any("championship" in (n.get("headline") or "").lower() and re.search("cup|tournament", n["headline"], re.I) for n in e["competitions"][0].get("notes", [])):
                    cups[int(e["id"])] = d
    (DIR / "cup.json").write_text(json.dumps(cups))
    return out


def box_rows(g, s, ty):
    """A game straight from ESPN in the shape of the BOX query."""
    out = []
    for p, v in g["players"].items():
        o = next(t for t in g["teams"] if t != v["t"])
        a, b = g["teams"][v["t"]], g["teams"][o]
        if v["min"] or any(v["b"]):
            out.append((int(g["id"]), s, ty, datetime.date.fromisoformat(g["date"]), int(p), v["n"], v["pos"], int(v["t"]), a["abbr"], a["home"], int(o), b["abbr"], a["pts"], b["pts"], v["min"], v["st"], *v["b"], v["pm"]))
    return out


def build_box(refresh_ttl=1800):
    cur = espn.current_season()
    c = duckdb.connect()
    c.execute("create table box as " + BOX.format(f=download("espn_nba_player_boxscores", "player_box", FIRST)) + " and false")
    for y in range(FIRST, cur + 1):
        try:
            f = download("espn_nba_player_boxscores", "player_box", y, refresh_ttl if y == cur else None)
        except RuntimeError as e:
            if y != cur:  # Never publish a table silently missing a past season.
                raise
            print(e, file=sys.stderr)
            continue
        c.execute("insert into box " + BOX.format(f=f))
    have = {r[0] for r in c.execute("select distinct gid from box where s>=?", [cur - 1]).fetchall()}
    try:
        for e, (s, ty) in live_games().items():
            if e not in have:
                g = espn.game(str(e))
                if g["final"] and all(int(t) <= 30 for t in g["teams"]):
                    c.executemany(f"insert into box values ({','.join('?' * 31)})", box_rows(g, s, ty))
    except Exception as e:
        print("live games skipped:", repr(e), file=sys.stderr)
    if GAPS.exists():
        c.execute(f"insert into box select * from read_parquet('{GAPS}') z where not exists(select 1 from box where box.gid=z.gid and box.pid=z.pid)")
    c.execute(f"update box set ty=4 where gid in ({','.join(map(str, cup_finals()))})")
    tmp = DIR / "box.tmp"
    c.execute(f"copy (select * from box order by pid,d,gid) to '{tmp}' (format parquet, compression zstd)")
    tmp.replace(DIR / "box.parquet")


# ---------- what the yearly files leave out ----------
GAPS = Path(__file__).parent / "ask_gaps.parquet"  # optional: missing games and appearances under a minute
ABBR = dict(ATL=1, BOS=2, NOH=3, NOK=3, NOP=3, CHI=4, CLE=5, DAL=6, DEN=7, DET=8, GSW=9, HOU=10, IND=11, LAC=12, LAL=13, MIA=14, MIL=15, MIN=16, NJN=17, BRK=17, NYK=18, ORL=19, PHI=20, PHO=21, POR=22, SAC=23, SAS=24, SEA=25, OKC=25, UTA=26, WSB=27, WAS=27, TOR=28, VAN=29, MEM=29, CHA=30, CHO=30, CHH=3)

# names ESPN spells differently
ALIAS = {"armen gilliam": "armon gilliam", "hot rod williams": "john hotrod williams", "charles jones": "charles j jones", "doug edwards": "douglas edwards", "eddie johnson": "eddie a johnson", "larry johnson": "larry d johnson", "kiwane lemorris garris": "kiwane garris", "mark davis": "mark g davis", "mike sweetney": "michael sweetney", "jeff taylor": "jeffery taylor"}


def missing_games(y, c):
    """Games on Basketball-Reference's schedule that aren't in the box table, as rows for it."""
    have = set(c.execute("select distinct d,tid,oid from box where s=? and h", [y]).fetchall())
    who = {}
    for n, pid, tid in c.execute("select n,pid,tid from box where s between ? and ? order by d", [y - 1, y + 1]).fetchall():
        who[fold(n)] = who[fold(n), tid] = pid
    short = dict(c.execute("select tid,arg_max(tm,d) from box where s=? group by 1", [y]).fetchall())
    months = re.findall(rf'href="/(leagues/NBA_{y}_games-[a-z0-9-]+\.html)"', bref(f"leagues/NBA_{y}_games.html"))
    out = []
    for m in dict.fromkeys(months):
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", bref(m), re.S):
            link = re.search(r'href="/(boxscores/(\d{4})(\d\d)(\d\d)0([A-Z]{3})\.html)"', tr)
            vis = re.search(r'csk="([A-Z]{3})[^"]*"[^>]*data-stat="visitor_team_name"|data-stat="visitor_team_name"[^>]*csk="([A-Z]{3})', tr)
            if not link or not vis:
                continue
            d, home, away = datetime.date(int(link[2]), int(link[3]), int(link[4])), link[5], vis[1] or vis[2]
            if any((d + datetime.timedelta(k), ABBR[home], ABBR[away]) in have for k in (-1, 0, 1)):
                continue
            b = bref(link[1]).replace("<!--", "").replace("-->", "")
            title = re.search(r"<title>(.*?)</title>", b, re.S)[1]
            if "Play-In" in title:
                continue
            ty = 3 if re.search(r"Game \d|Finals|First Round|Semifinals", title) else 2
            pts = dict(zip((away, home), (int(x) for x in re.findall(r'<div class="score">(\d+)</div>', b))))
            gid = -(int(link[2]) * 1000000 + int(link[3]) * 10000 + int(link[4]) * 100 + ABBR[home])
            print(y, d, away, "at", home, title[:60], flush=True)
            for t, o in ((home, away), (away, home)):
                i, st = b.find(f'id="box-{t}-game-basic"'), True
                for row in re.findall(r"<tr[^>]*>(.*?)</tr>", b[i:b.find("</table>", i)], re.S):
                    st = st and "Reserves" not in row
                    x = dict(re.findall(r'data-stat="([^"]+)"[^>]*>(?:<[^>]+>)*([^<]*)', row))
                    if not re.match(r"\d+:\d\d", x.get("mp", "")) or "data-append-csv" not in row:
                        continue
                    name = fold(x["player"])
                    slug = re.search(r'data-append-csv="([^"]+)"', row)[1]
                    names = [name, ALIAS.get(name), name + " sr", name + " ii", name + " jr"]
                    pid = next((p for p in (who.get((z, ABBR[t])) for z in names) if p), None) or next((p for p in map(who.get, names) if p), None) or br_id(slug)
                    mm, pm = x["mp"].split(":"), x.get("plus_minus", "")
                    out.append((gid, y, ty, d, pid, x["player"], "", ABBR[t], short.get(ABBR[t], t), t == home, ABBR[o], short.get(ABBR[o], o), pts[t], pts[o], round(int(mm[0]) + int(mm[1]) / 60), st, *(int(x.get({"f3": "fg3", "f3a": "fg3a"}.get(k, k)) or 0) for k in STATS), int(pm.replace("+", "")) if y >= 2002 and re.fullmatch(r"[+-]?\d+", pm) else None))
    return out


def shorts(y, c):
    """Appearances under a minute: play-by-play shows the substitution, but the box score left the minutes blank."""
    q = BOX.format(f=download("espn_nba_player_boxscores", "player_box", y))
    f = download("espn_nba_pbp", "play_by_play", y)
    return c.execute(q[:q.index(" where athlete_id is not null")].replace("minutes::smallint m", "0::smallint m") + f""" where minutes is null and team_id<=30 and opponent_team_id<=30 and (game_id,athlete_id) in
      (select distinct game_id,try_cast(athlete_id_1 as bigint) from read_parquet('{f}') where text ilike '%enters the game%')
      and exists(select 1 from box b where b.pid=athlete_id and b.s={y} and b.tid=team_id and b.m>0)""").fetchall()  # the play-by-play mixes up namesakes, so he has to have really played for that team that season


def build_gaps():
    c = duckdb.connect()
    c.execute(f"create table box as select * from read_parquet('{DIR / 'box.parquet'}') where gid>0 and (m>0 or pts+fga+fta+orb+drb+ast+stl+blk+tov+pf>0)")
    c.execute("create table gap as select * from box where false")
    put = lambda rows: rows and c.executemany(f"insert into gap values ({','.join('?' * 31)})", rows)
    for y in range(FIRST_PBP, espn.current_season()):
        rows = [tuple(0 if v is None and 16 <= i < 30 else v for i, v in enumerate(r)) for r in shorts(y, c)]
        put(rows)
        (DIR / "raw" / f"play_by_play_{y}.parquet").unlink(missing_ok=True)
        print(y, len(rows), "short appearances", flush=True)
    for y in (1994, 1995, 1996, 1997, 1998, 2000, 2001, 2005, 2006, 2007, 2011, 2013, 2014, 2017, 2018, 2019):  # the seasons whose totals came up short
        rows = missing_games(y, c)
        put(rows)
        print(y, len({r[0] for r in rows}), "missing games", flush=True)
    c.execute(f"copy (select * from gap order by s,d,gid,pid) to '{GAPS}' (format parquet, compression zstd)")
    print("saved")


# ---------- play-by-play ----------
PLAYS = ["type_text", "text", "clock_display_value", "period_number", "team_id", "athlete_id_1", "athlete_id_2", "home_score", "away_score", "scoring_play", "shooting_play", "coordinate_x_raw", "coordinate_y_raw", "points_attempted", "score_value"]


def events(rows):
    """Rebuild ESPN's own play list and shrink it with the same code the comparison page uses."""
    plays = [{"type": {"text": r[0] or ""}, "text": r[1], "clock": {"displayValue": r[2] or "0:00"}, "period": {"number": r[3]}, "team": {"id": str(r[4])} if r[4] else {}, "participants": [{"athlete": {"id": str(a)}} for a in r[5:7] if a],
              "homeScore": r[7] or 0, "awayScore": r[8] or 0, "scoringPlay": r[9], "shootingPlay": r[10], "coordinate": {"x": r[11], "y": r[12]} if r[11] is not None and r[12] is not None else {}, "pointsAttempted": r[13], "scoreValue": r[14]} for r in rows if r[3]]
    return espn.compact({"header": {"id": "0", "competitions": [{"competitors": [], "date": "2020-01-01T00:00", "status": {"type": {}}}]}, "boxscore": {}, "plays": plays})["ev"]


LAYOUT = [("p", 14), ("sec", 0), ("tsec", 0), ("on", (14, 14, 2)), ("off", (14, 14, 2)), ("z", 4), ("zm", 4), ("a", 3), ("m", 4), ("c", 9)]


def flat(seg):
    out = []
    for k, n in LAYOUT:
        out += [seg[k]] if n == 0 else [x for part in seg[k] for x in part] if isinstance(n, tuple) else seg[k]
    return out


def unflat(v):
    """The reverse of flat(): one segment as the page expects it, without the shot list."""
    v, i, seg = [int(x) for x in v], 0, {"sh": []}
    for k, n in LAYOUT:
        if n == 0:
            seg[k] = v[i]
            i += 1
        elif isinstance(n, tuple):
            seg[k] = []
            for m in n:
                seg[k].append(v[i:i + m])
                i += m
        else:
            seg[k] = v[i:i + n]
            i += n
    return seg


def splits(g, r):
    """Every player's line cut into pieces of the game, plus every shot. A piece is (quarter, minutes left, garbage time, clutch):
    quarter 5 is overtime; minutes left counts down 6..1 at the end of the fourth quarter or an overtime, 7 is earlier in it, 0 is quarters 1 to 3.
    With each piece goes the home team's lead at that moment, turned into the player's own team's lead at the end.
    The last four numbers are the team's and the opponent's points and possessions while he was on the floor. Rows with a minus sign are whole teams."""
    q = collections.defaultdict(lambda: [0] * (NS + 5))
    shots = []
    I = engine.S
    where = lambda p: g["players"][p]["t"] if p in g["players"] else None
    end = lambda qq: 2880 + 300 * (qq - 4) if qq > 4 else 720 * qq
    left = lambda qq, t: 0 if qq < 4 else min(7, max(1, math.ceil((end(qq) - t) / 60)))
    for t0, t1, qq, m, _, snap in r["spans"]:
        cuts = sorted({t0, t1, *(x for x in ((end(qq) - 60 * i) for i in range(1, 7)) if qq >= 4 and t0 < x < t1), *([r["gs"]] if r["gs"] is not None and t0 < r["gs"] < t1 else [])})
        for a, b in zip(cuts, cuts[1:]):
            late = qq > 4 or (qq == 4 and 2880 - a <= 300)
            k = (min(qq, 5), 0 if qq < 4 else min(7, max(1, math.ceil((end(qq) - a) / 60))), r["seg"](a), int(late and abs(m) <= 5), m)
            for t in snap:
                for p in snap[t]:
                    if p in g["players"]:
                        q[p, k][NS] += b - a
    ball = bq = None
    for e, snap, t in r["steps"]:
        kind, qq, a, b = e[0], e[2], e[4], e[5]
        if kind == "sub":
            continue
        sc = e[6] - e[7]
        if kind in ("shot", "ft") and e[8]:
            worth = (3 if e[9] else 2) if kind == "shot" else 1
            sc -= worth if (where(a) or e[3]) == r["home"] else -worth
        clutch = int((qq > 4 or (qq == 4 and 2880 - t <= 300)) and abs(sc) <= 5)
        key = (min(qq, 5), left(qq, t), r["seg"](t, True), clutch, sc)
        add, pts, offense = [], 0, None
        if kind == "shot":
            made, three = e[8], e[9]
            offense, pts = where(a) or e[3], made * (3 if three else 2)
            if a and (e[15] != "heave" or made):
                add += [(a, "fga", 1), (a, "f3a", three), (a, "fg", made), (a, "f3", made and three), (a, "pts", pts)]
                if where(a):
                    shots.append((int(g["id"]), int(a), qq, t, made, three, e[10], e[14], e[12], e[13], e[15], clutch, r["seg"](t, True)))
            if b and e[10]:
                add.append((b, "ast", 1))
            if b and e[11]:
                add.append((b, "blk", 1))
        elif kind == "ft":
            offense, pts = None if e[9] else e[3], int(bool(e[8]))
            add += [(a, "fta", 1), (a, "ft", e[8]), (a, "pts", e[8])]
        elif kind == "reb":
            add.append((a, "orb" if e[8] else "drb", 1))
        elif kind == "tov":
            offense = e[3]
            add.append((a, "tov", 1))
            if where(b) and where(b) != e[3]:
                add.append((b, "stl", 1))
        elif kind == "pf":
            add.append((a, "pf", 1))
        for p, k, n in add:
            if n and where(p):
                q[p, key][I[k]] += n
        if e[3] not in g["teams"]:
            continue
        scorer = (where(a) or e[3]) if kind == "shot" else e[3]
        new = offense in g["teams"] and (offense != ball or qq != bq)
        if new:
            ball, bq = offense, qq
        if pts or new:
            for tm in snap:
                for p in [*(x for x in snap[tm] if x in g["players"]), "-" + tm]:
                    v = q[p, key]
                    v[NS + (1 if tm == scorer else 2)] += pts
                    v[NS + (3 if tm == offense else 4)] += int(new)
    own = lambda p, k: (*k[:4], max(-99, min(99, k[4] if (p[1:] if p[0] == "-" else where(p)) == r["home"] else -k[4])))
    return [(int(g["id"]), int(p), *own(p, k), *v[:NS], v[NS], *v[NS + 1:]) for (p, k), v in q.items() if any(v)], shots


def whole(rows):
    """Pieces cut by score, added back together into the ones every other question uses."""
    out = {}
    for r in rows:
        v = out.setdefault((*r[:6],), [0] * (NS + 5))
        for i, x in enumerate(r[7:]):
            v[i] += x
    return [(*k, *v[:NS], round(v[NS]), *v[NS + 1:]) for k, v in out.items()]


def save_margins(rows, y):
    rows = sorted(((*r[:7 + NS], round(r[7 + NS]), *r[8 + NS:]) for r in rows), key=lambda r: (r[1], r[0], *r[2:7]))
    if not rows:  # no games played yet
        return
    (DIR / "pbp").mkdir(parents=True, exist_ok=True)
    tmp = DIR / "pbp" / f"{y}.marg.tmp"
    pq.write_table(pa.table([pa.array(col, pa.int32() if j < 2 else pa.int16()) for j, col in enumerate(zip(*rows))], names=MCOLS), tmp, compression="zstd")
    tmp.replace(tmp.with_suffix(".parquet"))


LEADS = Path(__file__).parent / "data" / "leads.parquet"  # finished seasons; the current one is rebuilt next to its play-by-play


def build_leads(y, ttl=None):
    """How far ahead and behind the home team was at any time, and its margin after each of the first three quarters. A score that later goes back down, or jumps past what follows, is a typo in the feed."""
    f = download("espn_nba_pbp", "play_by_play", y, ttl)
    c = duckdb.connect()
    c.execute("set threads=2")
    return c.execute(f"""with p as (select game_id::int gid,game_play_number n,period_number q,home_score::int a,away_score::int b from read_parquet('{f}') where home_score is not null and away_score is not null and period_number>0),
      z as (select *,max(a) over (partition by gid order by n) a0,min(a) over (partition by gid order by n rows between current row and unbounded following) a1,max(b) over (partition by gid order by n) b0,min(b) over (partition by gid order by n rows between current row and unbounded following) b1 from p),
      k as (select gid,n,q,a-b m,a,b from z where a=a0 and a=a1 and b=b0 and b=b1),
      g as (select gid,greatest(max(m),0) up,greatest(-min(m),0) dn,{','.join(f'arg_max(m,n) filter (q<={i}) m{i}' for i in (1, 2, 3))},max(a) a,max(b) b,max(q) q from k group by 1)
      select g.gid,{y} s,up,dn,m1,m2,m3 from g join (select distinct gid,sc,osc from read_parquet('{DIR / 'box.parquet'}') where s={y} and h and ty in (2,3)) x on x.gid=g.gid and x.sc=g.a and x.osc=g.b where g.q>=4 order by 1""").fetchall()


def save_leads(rows, out):
    if not rows:
        print("No usable leads for", out.name, file=sys.stderr)
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    t = pa.table([pa.array(col, pa.int32() if j == 0 else pa.int16()) for j, col in enumerate(zip(*rows))], names=["gid", "s", "up", "dn", "m1", "m2", "m3"])
    pq.write_table(t, out.with_suffix(".tmp"), compression="zstd")
    out.with_suffix(".tmp").replace(out)


def all_leads():
    """Every finished season, once: python ask_data.py leads"""
    rows = []
    for y in range(FIRST_PBP, espn.current_season()):
        had = (DIR / "raw" / f"play_by_play_{y}.parquet").exists()
        rows += (z := build_leads(y))
        if not had:
            (DIR / "raw" / f"play_by_play_{y}.parquet").unlink(missing_ok=True)
        print(y, len(z), "games", flush=True)
    save_leads(rows, LEADS)
    print("saved", len(rows))


def build_pbp(y, ttl=None, margins=False):
    """margins: only write the lines by score, for a season built before there were any. One season: page-identical rows for every player, his lines by quarter and in the clutch, and every shot."""
    f = download("espn_nba_pbp", "play_by_play", y, ttl)
    c = duckdb.connect()
    c.execute("set threads=2")
    names = {r[0] for r in c.execute(f"describe select * from read_parquet('{f}')").fetchall()}
    cols = ",".join(k if k in names else f"null {k}" for k in PLAYS)
    raw = collections.defaultdict(list)
    cur = c.execute(f"select game_id,{cols} from read_parquet('{f}') where game_id is not null order by game_id,game_play_number")
    while chunk := cur.fetchmany(50000):
        for r in chunk:
            raw[r[0]].append(r[1:])
    games, meta = {}, {}
    for r in c.execute(f"select * from read_parquet('{DIR / 'box.parquet'}') where s={y} and ty in (2,3) order by d,gid").fetchall():
        gid, tid, oid = str(r[0]), str(r[7]), str(r[10])
        if gid not in games:
            games[gid] = {"id": gid, "date": r[3].isoformat(), "final": True, "teams": {t: {"abbr": ab, "home": hm, "pts": pt} for t, ab, hm, pt in sorted([(tid, r[8], r[9], r[12]), (oid, r[11], not r[9], r[13])], key=lambda x: not x[2])}, "players": {}}
            meta[gid] = r[2]
        games[gid]["players"][str(r[4])] = {"n": r[5], "t": tid, "st": bool(r[15]), "min": r[14], "ej": False, "pos": r[6] or "", "pm": r[30] or 0, "b": list(r[16:30])}
    if not games:
        return 0 if margins else f"{y}: no games yet"
    replays = {}
    for gid, g in games.items():
        p = espn.CACHE / f"games/{gid}.gz"  # a game the comparison page already fetched: use that exact copy
        try:
            g["ev"] = json.loads(gzip.decompress(p.read_bytes()))["ev"] if p.exists() else events(raw.get(int(gid), []))
            engine.label_threes(g)
            replays[gid] = engine.replay(g)
        except Exception as e:
            g["ev"] = []
            replays[gid] = engine.replay(g)
            print("replay failed", y, gid, repr(e), file=sys.stderr)
    del raw
    qs, shots, keys, mat, bpm = [], [], [], [], []
    net = espn.team_net(y)
    lg = espn.league()
    pace = lg.get(str(y), lg[max(lg)])[14]
    by = collections.defaultdict(list)
    for gid, g in games.items():
        if replays[gid]["spans"] and len(g["ev"]) > 150:
            a, b = splits(g, replays[gid])
            qs += a
            shots += b
        if margins:
            continue
        for p, v in g["players"].items():
            by[p, v["t"], meta[gid]].append(gid)
    save_margins(qs, y)
    if margins:
        return len(games)
    qs = whole(qs)
    for (p, tid, ty), ids in by.items():
        role = engine.roles([games[i] for i in ids], tid)
        for i in ids:
            g, r = games[i], replays[i]
            v = g["players"][p]
            full = bool(r["spans"]) and len(g["ev"]) > 150
            segs = engine.facts(g, r, p)
            if not full:
                segs[0]["p"], segs[0]["sec"], segs[1]["p"], segs[1]["sec"] = v["b"], v["min"] * 60, [0] * NS, 0
            keys.append((int(i), int(p)))
            mat.append(flat(segs[0]) + flat(segs[1]) + [int(full)])
            args = (g, r, tid, p, role, net, pace)
            bpm.append((engine.bpm(*args, None), engine.bpm(*args, 0)) if full else (0.0, 0.0))
    out = DIR / "pbp"
    out.mkdir(exist_ok=True)
    k = np.array(keys, dtype=np.int64)
    o = np.lexsort((k[:, 0], k[:, 1]))
    for name, arr in (("keys", k[o].astype(np.int32)), ("rows", np.array(mat, dtype=np.int32)[o].clip(-32768, 32767).astype(np.int16)), ("bpm", np.array(bpm, dtype=np.float32)[o])):
        with open(out / f"{y}.{name}.tmp", "wb") as h:
            np.save(h, arr)
    qs.sort(key=lambda r: (r[1], r[0], *r[2:6]))
    shots.sort(key=lambda r: (r[1], r[0]))
    if qs:
        pq.write_table(pa.table([pa.array(col, pa.int32() if j < 2 else pa.int16()) for j, col in enumerate(zip(*qs))], names=QCOLS), out / f"{y}.seg.tmp", compression="zstd")
        pq.write_table(pa.table([pa.array(col, ty) for col, ty in zip(zip(*shots), SHOT.values())], names=list(SHOT)), out / f"{y}.shots.tmp", compression="zstd")
    for name, ext in (("keys", "npy"), ("rows", "npy"), ("bpm", "npy"), ("seg", "parquet"), ("shots", "parquet")):
        if (out / f"{y}.{name}.tmp").exists():
            (out / f"{y}.{name}.tmp").replace(out / f"{y}.{name}.{ext}")
    # On a clean checkout, save leads before discarding each raw season.
    # The query engine accepts these yearly files instead of data/leads.parquet.
    if y == espn.current_season() or not LEADS.exists():
        save_leads(build_leads(y), out / f"{y}.lead.parquet")
    (out / f"{y}.v").write_text(str(PBP_V))
    if y < espn.current_season():
        f.unlink()  # 25 MB each and fully digested
    return f"{y}: {len(games)} games, {sum(m[-1] for m in mat)} of {len(mat)} rows with play-by-play, {len(shots)} shots"


# ---------- before 1993-94 ----------
def br_id(slug):
    return 1_000_000_000 + zlib.crc32(slug.encode()) % 1_000_000_000


SAME = {"boguemu01": 73, "smithch01": 3491, "smithch02": 3492, "smithmi01": 3495, "willijo02": 3537}  # one man, but ESPN's name for him doesn't lead there


def build_old():
    """Season totals before box scores start, one row per player, team and season. Missing stats stay missing."""
    import bref as reference  # reads both the history cache and old_games.py's cached totals
    keys = ["games", "games_started", "mp", "fg", "fga", "fg3", "fg3a", "ft", "fta", "orb", "drb", "trb", "ast", "stl", "blk", "tov", "pf", "pts"]
    alt = {"games": "g", "games_started": "gs"}
    out = []
    for y in range(1950, FIRST):
        for ty, path in ((2, f"leagues/NBA_{y}_totals.html"), (3, f"playoffs/NBA_{y}_totals.html")):
            h = reference.page(path).replace("<!--", "").replace("-->", "")
            i = h.find('id="totals_stats"')
            rows = []
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", h[i:h.find("</table>", i)], re.S):
                slug = re.search(r'data-append-csv="([^"]+)"', tr)
                if not slug:
                    continue
                d = dict(re.findall(r'data-stat="([^"]+)"[^>]*>(?:<[^>]+>)*([^<]*)', tr))
                num = lambda k: int(x) if (x := d.get(k) or d.get(alt.get(k, k)) or "").isdigit() else None
                rows.append((slug[1], (d.get("name_display") or d.get("player") or "").rstrip("*"), y, ty, d.get("team_name_abbr") or d.get("team_id") or "", d.get("pos", ""), *map(num, keys)))
            if not rows:
                raise RuntimeError(f"Missing season totals: {path}")
            seen = collections.Counter(r[0] for r in rows)
            out += [r for r in rows if not (seen[r[0]] > 1 and re.fullmatch(r"TOT|\dTM", r[4]))]
    c = duckdb.connect()
    recent = {fold(n): (p, a) for p, n, a in c.execute(f"select pid,arg_max(n,d),min(s) from read_parquet('{DIR / 'box.parquet'}') group by 1 having min(s)<=1999 order by sum(m)").fetchall()}
    last = {}
    for r in out:
        last[r[0]] = max(last.get(r[0], 0), r[2])
    ids, best = {}, {}
    recent = {k: v for k, v in recent.items() if v[0] not in SAME.values()}
    for r in out:  # the same man on both sides of 1993-94 gets his ESPN id; of two namesakes, the one whose seasons sit closest
        for m in filter(None, (recent.get(fold(r[1])), recent.get(ALIAS.get(fold(r[1]))))):
            gap = m[1] - last[r[0]]
            if 0 < gap <= 6 and gap < best.get(m[0], (99,))[0] and gap < best.get(r[0], (99,))[0]:
                best[m[0]] = best[r[0]] = (gap, r[0], m[0])
    for r in out:
        b = best.get(r[0]) if r[0] not in SAME else None
        ids[r[0]] = SAME[r[0]] if r[0] in SAME else b[2] if b and best[b[2]][1] == r[0] else br_id(r[0])
    rows = [(ids[r[0]], *r) for r in out]
    names = ["pid", "slug", "n", "s", "ty", "tm", "pos", "g", "gs", "m", "fg", "fga", "f3", "f3a", "ft", "fta", "orb", "drb", "trb", "ast", "stl", "blk", "tov", "pf", "pts"]
    pq.write_table(pa.table(dict(zip(names, map(list, zip(*rows))))), DIR / "old.tmp")
    (DIR / "old.tmp").replace(DIR / "old.parquet")
    (DIR / "old.v").write_text(str(OLD_V))
    return f"{len(rows)} old season rows"


HISTORY = Path(__file__).parent / "ask_history.json.gz"  # local playoff series, champions and awards since 1946-47
FRANCHISE = {"ATL": 1, "STL": 1, "MLH": 1, "TRI": 1, "BOS": 2, "NOP": 3, "NOH": 3, "NOK": 3, "CHI": 4, "CLE": 5, "DAL": 6, "DEN": 7, "DET": 8, "FTW": 8, "GSW": 9, "SFW": 9, "PHW": 9, "HOU": 10, "SDR": 10, "IND": 11, "LAC": 12, "SDC": 12, "BUF": 12, "LAL": 13, "MNL": 13, "MIA": 14, "MIL": 15, "MIN": 16,
             "BRK": 17, "NJN": 17, "NYN": 17, "NYK": 18, "ORL": 19, "PHI": 20, "SYR": 20, "PHO": 21, "POR": 22, "SAC": 23, "KCK": 23, "KCO": 23, "CIN": 23, "ROC": 23, "SAS": 24, "OKC": 25, "SEA": 25, "UTA": 26, "NOJ": 26, "WAS": 27, "WSB": 27, "CAP": 27, "BAL": 27, "CHZ": 27, "CHP": 27, "TOR": 28, "MEM": 29, "VAN": 29, "CHO": 30, "CHA": 30, "CHH": 30}
AWARDS = {"MVP-1": "mvp", "DPOY-1": "dpoy", "ROY-1": "roy", "6MOY-1": "smoy", "MIP-1": "mip", "CPOY-1": "cpoy", "BAA1": "allnba1", "BAA2": "allnba2", "AS": "allstar", "NBA1": "allnba1", "NBA2": "allnba2", "NBA3": "allnba3", "DEF1": "alldef1", "DEF2": "alldef2"}


def build_history():
    """Two Basketball-Reference pages a season: playoff series with their games, and the awards column of the season totals."""
    last = espn.current_season()
    series, champs, fmvp, awards = [], {}, {}, {}
    for y in range(1947, last + 1):
        lg = "BAA" if y < 1950 else "NBA"
        ttl = 86400 if y == last else None
        try:
            h = bref(f"leagues/{lg}_{y}_totals.html", ttl).replace("<!--", "").replace("-->", "")
        except urllib.error.HTTPError as exc:
            if y == last and exc.code == 404:
                continue
            raise
        i = h.find('id="totals_stats"')
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", h[i:h.find("</table>", i)], re.S):
            slug, aw = re.search(r'data-append-csv="([^"]+)"', tr), re.search(r'data-stat="awards"[^>]*>(.*?)</td>', tr, re.S)
            if not slug or not aw or not aw[1]:
                continue
            name = re.search(r'data-stat="(?:name_display|player)"[^>]*>(?:<[^>]+>)*([^<]*)', tr)[1].rstrip("*")
            team = re.search(r'data-stat="(?:team_name_abbr|team_id)"[^>]*>(?:<[^>]+>)*([^<]*)', tr)
            for a in re.sub(r"<[^>]+>", "", aw[1]).split(","):
                if a in AWARDS and (a != "ROY-1" or y >= 1953) and f"{slug[1]}|{y}|{AWARDS[a]}" not in awards:  # a traded player's combined row comes first
                    awards[f"{slug[1]}|{y}|{AWARDS[a]}"] = [slug[1], name, y, team[1] if team else "", AWARDS[a]]
        try:
            h = bref(f"playoffs/{lg}_{y}.html", ttl)
        except urllib.error.HTTPError as exc:
            if y == last and exc.code == 404:
                continue
            raise
        h = h.replace("<!--", "").replace("-->", "")
        if m := re.search(r"League Champion</strong>: <a href='/teams/(\w+)/", h):
            champs[y] = m[1]
        if m := re.search(r"Finals MVP</strong>: <a href='/players/./(\w+)\.html'>([^<]+)", h):
            fmvp[y] = [m[1], m[2]]
        i = h.find('id="all_playoffs"')
        body = h[i:]
        for name, w, l, z, inner in re.findall(r"<strong>([^<]+)</strong></span></td>\s*<td><a href='/teams/(\w+)/\d+\.html'>[^<]+</a>\s*over\s*<a href='/teams/(\w+)/\d+\.html'>[^<]+</a>\s*&nbsp;\((\d-\d)\)(.*?)</table>", body, re.S):
            rnd = 4 if name == "Finals" else 3 if name.endswith(("Conference Finals", "Division Finals")) else 2 if "Semifinals" in name else 1
            games = [[f"{g[0][:4]}-{g[0][4:6]}-{g[0][6:8]}", int(g[1]), int(g[2])] for g in re.findall(r'/boxscores/(\d{8})\w+\.html">Game \d+</a></td>\s*<td>[^<]*</td>\s*<td>[^<]*</td>\s*<td>(\d+)</td>\s*<td>[^<]*</td>\s*<td>(\d+)</td>', inner)]
            series.append([y, rnd, name, w, l, z, games])
        print(y, champs.get(y), fmvp.get(y, ["", ""])[1], len([z for z in series if z[0] == y]), "series", flush=True)
    if not awards or not champs or not fmvp or not any(row[0] < FIRST and row[6] for row in series):
        raise RuntimeError("Missing awards or playoff history; check source data before retrying.")
    HISTORY.write_bytes(gzip.compress(json.dumps({"series": series, "champs": champs, "fmvp": fmvp, "awards": sorted(awards.values(), key=lambda a: (a[2], a[4], a[1]))}, separators=(",", ":")).encode(), 9, mtime=0))
    print("saved", len(series), "series", len(awards), "awards")


GAMES = Path(__file__).parent / "data" / "games.parquet"  # historical box scores; see old_games.py and docs/DATA.md


def early_sql(cols):
    """Box scores from before 1993-94 in the shape of the box table."""
    fr = "map(" + str(list(FRANCHISE)) + "," + str(list(FRANCHISE.values())) + ")"
    ren = {"f3": "fg3", "f3a": "fg3a"}
    line = ",".join(f"{ren.get(k, k)} {k}" for k in [*STATS, "trb"])
    return f"""select {cols} from (select -(1+hash(id)%2000000000)::int gid,s,ty,d::date d,pid,n,'' pos,coalesce({fr}[tm],0) tid,tm,h,coalesce({fr}[opp],0) oid,opp,us sc,them osc,mp m,null::boolean st,{line},null::smallint pm
      from (select * from read_parquet('{GAMES}') where s<{FIRST})
      join (select slug,any_value(pid) pid,any_value(n) n from read_parquet('{DIR / 'old.parquet'}') group by 1) using(slug))"""


# ---------- running it ----------
def stale(y):
    """True when that season's play-by-play tables are missing or were made by an older version."""
    f = DIR / "pbp" / f"{y}.v"
    return not f.exists() or f.read_text() != str(PBP_V)


def build_seeds():
    """Each season's order in its conference as the league settled it, ties included (ESPN, from 1984-85)."""
    f, now = DIR / "seeds.json", espn.current_season()
    old = json.loads(f.read_text()) if f.exists() else {}
    new = dict(old)
    for y in range(1985, now + 1):
        if str(y) in old and y < now - 1:
            continue
        try:
            r = espn.get(f"https://site.api.espn.com/apis/v2/sports/basketball/nba/standings?season={y}")
        except Exception as e:
            print("standings", y, e, file=sys.stderr)
            continue
        name = lambda t: "30" if t == "3" and y <= 2002 else t  # the first Charlotte Hornets, kept under New Orleans there
        new[str(y)] = {name(e["team"]["id"]): n for c in r.get("children", []) for e in c["standings"]["entries"] if (n := int(next((x.get("value") or 0 for x in e["stats"] if x["name"] == "playoffSeed"), 0)))}
    # Wrong or missing there; these are the first-round pairings
    for y, z in {"1985": {"26": 6}, "1987": {"17": 0}, "1988": {"15": 5, "5": 6, "27": 7}, "1995": {"1": 7}}.items():
        new[y] = {t: n for t, n in {**new.get(y, {}), **z}.items() if n}
    if new != old:
        f.with_suffix(".tmp").write_text(json.dumps(new))
        f.with_suffix(".tmp").replace(f)


def refresh():
    y = espn.current_season()
    build_box()
    build_seeds()
    if not (DIR / "old.v").exists() or (DIR / "old.v").read_text() != str(OLD_V):
        build_old()
    c = duckdb.connect()
    now = c.execute(f"select count(*) from read_parquet('{DIR / 'box.parquet'}') where s={y} and ty in (2,3)").fetchone()[0]
    k = DIR / "pbp" / f"{y}.keys.npy"
    if now and (not k.exists() or not all(k.with_name(f"{y}.{z}.parquet").exists() for z in ("seg", "marg")) or len(np.load(k)) != now or time.time() - k.stat().st_mtime > 86400):
        try:
            return build_pbp(y, 1800)
        except RuntimeError as e:
            print(e, file=sys.stderr)
    if now and not k.with_name(f"{y}.lead.parquet").exists():
        save_leads(build_leads(y, 1800), k.with_name(f"{y}.lead.parquet"))
    for y in range(FIRST_PBP, y):  # seasons made by an older version, all of them now: until then questions that need them are refused
        if stale(y):
            print(build_pbp(y), flush=True)
    all_margins()
    return "up to date"


def one_margin(y):
    n = build_pbp(y, None, margins=True)
    if y < espn.current_season():
        (DIR / "raw" / f"play_by_play_{y}.parquet").unlink(missing_ok=True)
    return y, n


def all_margins():
    """Lines by score for every season that lacks them: about 40 seconds with eight workers once the plays are downloaded."""
    todo = [y for y in range(FIRST_PBP, espn.current_season() + 1) if not (DIR / "pbp" / f"{y}.marg.parquet").exists()]
    with cf.ProcessPoolExecutor(8) as ex:
        for r in ex.map(one_margin, todo):
            print(*r, "games", flush=True)


def build():
    t = time.time()
    DIR.mkdir(parents=True, exist_ok=True)
    espn.league()
    build_box()
    print("box scores", round(time.time() - t), "s", flush=True)
    todo = [y for y in range(FIRST_PBP, espn.current_season() + 1) if y == espn.current_season() or stale(y)]
    with cf.ProcessPoolExecutor(6) as ex:
        for f in cf.as_completed([ex.submit(build_pbp, y) for y in todo]):
            try:
                print(f.result(), round(time.time() - t), "s", flush=True)
            except Exception as e:
                print("season failed", repr(e), flush=True)
    print(build_old(), round(time.time() - t), "s", flush=True)


if __name__ == "__main__":
    print({"build": build, "refresh": refresh, "old": build_old, "gaps": build_gaps, "box": build_box, "history": build_history, "seeds": build_seeds, "leads": all_leads, "margins": all_margins}[sys.argv[1]]() or "done")
