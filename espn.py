"""Fetch and shrink ESPN data. Every finished game is cached on disk forever."""
import concurrent.futures as cf, datetime, gzip, http.client, json, math, os, re, ssl, sys, threading, time, urllib.parse, urllib.request
from pathlib import Path

CACHE = Path(__file__).parent / "cache"
SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
WEB = "https://site.web.api.espn.com/apis/common/v3"
STATS = ["fg", "fga", "f3", "f3a", "ft", "fta", "orb", "drb", "ast", "stl", "blk", "tov", "pf", "pts"]
GAME_VERSION = 4
WEEK = 7 * 86400


class Gate:
    """How many requests may be open at once. Halves and pauses when ESPN pushes back, then creeps up again."""

    def __init__(self, limit):
        self.top = self.limit = limit
        self.open, self.good, self.until, self.cv = 0, 0, 0, threading.Condition()

    def __enter__(self):
        with self.cv:
            while self.open >= self.limit or time.time() < self.until:
                self.cv.wait(max(0.05, self.until - time.time()) if time.time() < self.until else None)
            self.open += 1

    def __exit__(self, *_):
        with self.cv:
            self.open -= 1
            self.cv.notify()

    def ok(self):
        with self.cv:
            self.good += 1
            if self.good % 50 == 0 and self.limit < self.top:
                self.limit += 1
                self.cv.notify()

    def pushback(self, wait):
        with self.cv:
            if time.time() >= self.until:  # one burst of refusals counts once
                self.limit = max(2, self.limit // 2)
            self.until = max(self.until, time.time() + min(wait, 30))


gate = Gate(24)
idle, idle_lock = {}, threading.Lock()  # host -> [(connection, last used)]
TLS = ssl.create_default_context()


class Refused(Exception):
    def __init__(self, status, url):
        super().__init__(f"HTTP {status} for {url}")
        self.status = status


def request(url):
    """One GET over a kept-open, compressed connection. Returns (status, headers, body)."""
    u = urllib.parse.urlsplit(url)
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    while True:
        conn = None
        with idle_lock:
            pool = idle.setdefault(u.netloc, [])
            while pool and conn is None:
                conn, used = pool.pop()
                if time.time() - used > 20:
                    conn.close()
                    conn = None
        reused = conn is not None
        conn = conn or http.client.HTTPSConnection(u.netloc, timeout=30, context=TLS)
        try:
            conn.request("GET", path, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"})
            r = conn.getresponse()
            body = r.read()
        except Exception as e:
            conn.close()
            if reused and isinstance(e, (http.client.RemoteDisconnected, BrokenPipeError, ConnectionResetError)):
                continue  # the server closed an idle connection: not a failure
            raise
        if r.will_close:
            conn.close()
        else:
            with idle_lock:
                idle[u.netloc].append((conn, time.time()))
        return r.status, r.headers, body


def fetch(url, tries=4):
    """The body of a page, still gzipped if it came that way. Backs off when refused; gives up at once on a missing page."""
    for i in range(tries):
        wait = 0.5 * 2**i
        try:
            with gate:
                status, head, body = request(url)
            if status == 200:
                gate.ok()
                return body
            if status in (301, 302, 303, 307, 308):
                url = urllib.parse.urljoin(url, head["Location"])
                continue
            if status in (403, 429, 503):
                after = head.get("Retry-After", "")
                wait = int(after) if after.isdigit() else 2 * wait
                gate.pushback(wait)
            raise Refused(status, url)
        except Exception as e:
            if i == tries - 1 or getattr(e, "status", 500) in (400, 404, 410):
                raise
            time.sleep(min(wait, 30))
    raise Refused("redirect loop", url)


def loads(body):
    return json.loads(gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body)


def get(url, tries=4):
    return loads(fetch(url, tries))


def save(p, data):
    """Write a file so that a reader never sees half of it."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(f".{os.getpid()}-{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(p)


busy, busy_lock = {}, threading.Lock()


def cached(name, ttl, make, stale=0, ok=lambda v: True):
    """make() at most once per ttl seconds, even when several requests want it together.
    stale: how many seconds past the ttl the old copy may still be shown while a new one is fetched behind the scenes."""
    p = CACHE / name

    def read(extra=0):
        try:
            if ttl is None or time.time() - p.stat().st_mtime < ttl + extra:
                v = json.loads(gzip.decompress(p.read_bytes()))
                return v if ok(v) else None
        except (FileNotFoundError, EOFError, ValueError):
            pass

    def refresh():
        with busy_lock:
            one = busy.setdefault(name, threading.Lock())
        with one:
            v = read()
            if v is None:
                v = make()
                save(p, gzip.compress(json.dumps(v, separators=(",", ":")).encode(), 1))
            return v

    def quietly():
        try:
            refresh()
        except Exception as e:
            print("refresh failed", name, repr(e), file=sys.stderr)

    v = read()
    if v is None and stale:
        v = read(stale)
        if v is not None:
            with busy_lock:
                running = name in busy and busy[name].locked()
            if not running:
                threading.Thread(target=quietly, daemon=True).start()
    return refresh() if v is None else v


def current_season():
    d = datetime.date.today()
    return d.year + (d.month >= 9)


def search(q):
    r = get(f"https://site.web.api.espn.com/apis/search/v2?query={urllib.parse.quote(q)}&type=player&limit=15")
    hits = [c for x in r.get("results", []) for c in x.get("contents", []) if "s:40~l:46~a:" in c.get("uid", "")]
    return [{"id": c["uid"].split("a:")[-1], "name": c["displayName"]} for c in hits][:8]


def bio(pid):
    def make():
        awards = {}
        core = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba"
        with cf.ThreadPoolExecutor(16) as ex:
            about, won = ex.submit(get, f"{WEB}/sports/basketball/nba/athletes/{pid}"), ex.submit(get, f"{core}/athletes/{pid}/awards?limit=60")
            a = about.result()["athlete"]
            try:
                for x in ex.map(get, [i["$ref"].replace("http:", "https:") for i in won.result()["items"]]):
                    awards[x["name"]] = awards.get(x["name"], 0) + 1
            except Exception:
                pass
        return {"id": str(pid), "name": a["displayName"], "last": a.get("lastName") or a["displayName"], "debut": a.get("debutYear"),
                "pos": (a.get("position") or {}).get("abbreviation", ""), "team": (a.get("team") or {}).get("displayName", ""),
                "dob": a.get("displayDOB", ""), "height": a.get("displayHeight", ""), "weight": a.get("displayWeight", ""),
                "draft": a.get("displayDraft", ""), "img": (a.get("headshot") or {}).get("href", ""), "awards": awards}
    return cached(f"bio/{pid}.gz", 86400, make, stale=WEEK)


LINE = ["minutes", "fieldGoalsMade-fieldGoalsAttempted", "threePointFieldGoalsMade-threePointFieldGoalsAttempted", "freeThrowsMade-freeThrowsAttempted", "totalRebounds", "assists", "steals", "blocks", "turnovers", "points"]


def line(v):
    """One season-log row as numbers: min fg fga f3 f3a ft fta reb ast stl blk tov pts. None if any are missing."""
    try:
        return [int(n) for k in LINE for n in v[k].split("-")]
    except (KeyError, ValueError):
        return None


def season_games(pid, year):
    """games: [[event id, 2 regular | 3 playoffs], ...] for one season, oldest first. box: his line in each, for the quick look."""
    def make():
        g = get(f"{WEB}/sports/basketball/nba/athletes/{pid}/gamelog?season={year}")
        out, box = [], {}
        for st in g.get("seasonTypes", []):
            n = st["displayName"].lower()
            ty = None if "play in" in n or "play-in" in n else 2 if "regular" in n else 3 if "postseason" in n else None  # the league counts play-in games in neither
            if ty:
                for c in st["categories"]:
                    for e in c.get("events", []):
                        out.append([g["events"][e["eventId"]]["gameDate"], e["eventId"], ty])
                        ev = g["events"][e["eventId"]]
                        real = all(int((ev.get(k) or {}).get("id") or 0) <= 30 for k in ("team", "opponent"))  # not an All-Star game
                        box[e["eventId"]] = line(dict(zip(g["names"], e.get("stats") or []))) if real else None
        seen, res = set(), []
        for d, i, ty in sorted(out):
            if i not in seen:
                seen.add(i)
                res.append([i, ty])
        return {"games": res, "box": box, "v": 2}
    return cached(f"log/{pid}-{year}.gz", None if year < current_season() else 900, make, ok=lambda v: v.get("v") == 2)


def seasons(pid):
    """Every season he played, oldest first. Asking for no season works for retired players too."""
    def make():
        g = get(f"{WEB}/sports/basketball/nba/athletes/{pid}/gamelog")
        return sorted(int(o["value"]) for f in g.get("filters", []) if f["name"] == "season" for o in f["options"])
    return cached(f"seasons/{pid}.gz", 43200, make, stale=86400)


TOV = re.compile(r"turnover|travel|palming|dribble|back ?court|(?<!defensive )(3|5|8|three|five|eight)[ -]sec|lane violation|inbound|basket from below", re.I)
KINDS = [("heave", "heave"), ("dunk", "dunk"), ("step ?back", "step"), ("float", "float"), ("fade", "fade"), ("hook", "hook"), ("pull-?up", "pull"), ("turnaround", "turn"), ("layup|tip|finger", "layup")]


def compact(x, quarter=720):
    """Reduce a 1-2 MB game summary to what the engine needs."""
    comp = x["header"]["competitions"][0]
    teams = {}
    for c in comp["competitors"]:
        teams[c["id"]] = {"abbr": c["team"].get("abbreviation", ""), "home": c["homeAway"] == "home", "pts": int(c.get("score") or 0)}
    players = {}
    for t in x["boxscore"].get("players", []):
        tid, s = t["team"]["id"], t["statistics"][0]
        for a in s["athletes"]:
            v = dict(zip(s["names"], a.get("stats") or []))
            if not v or not str(v.get("MIN", "0")).split(":")[0].isdigit():
                continue
            pair = lambda k: [int(z) for z in v[k].split("-")] if "-" in v.get(k, "") else [0, 0]
            i = lambda k: int(v[k]) if v.get(k, "").lstrip("+-").isdigit() else 0
            fg, f3, ft = pair("FG"), pair("3PT"), pair("FT")
            players[a["athlete"]["id"]] = {"n": a["athlete"]["displayName"], "t": tid, "st": bool(a["starter"]), "min": i("MIN"), "ej": bool(a.get("ejected")),
                "pos": (a["athlete"].get("position") or {}).get("abbreviation", ""), "pm": i("+/-"),
                "b": [*fg, *f3, *ft, i("OREB"), i("DREB"), i("AST"), i("STL"), i("BLK"), i("TO"), i("PF"), i("PTS")]}
    ev = []
    for p in x.get("plays") or []:
        text, ty = (p.get("text") or "").replace("\n", " "), p["type"]["text"].replace("\n", " ")
        low = f"{text} {ty}".lower()
        clock = p["clock"]["displayValue"].split(":")
        left = float(clock[0]) * 60 + float(clock[1]) if len(clock) > 1 else float(clock[0] or 0)
        q = p["period"]["number"]
        t = (q * quarter if q <= 4 else 4 * quarter + (q - 4) * 300) - left
        who = [i["athlete"]["id"] for i in p.get("participants") or []]
        a, b = (who + [None, None])[:2]
        base = [round(t, 1), q, (p.get("team") or {}).get("id"), a, b, p.get("homeScore", 0), p.get("awayScore", 0)]
        made = bool(p.get("scoringPlay"))
        if "substitution" in ty.lower() or "enters the game" in low:
            ev.append(["sub", *base])
        elif "free throw" in low and "violation" not in low:
            ev.append(["ft", *base, int(made), int("technical" in low)])
        elif p.get("shootingPlay") or re.search(r"\b(makes|misses|made|missed)\b.*(shot|jumper|layup|dunk|hook|three|tip)", low):
            co = p.get("coordinate") or {}
            cx, cy = co.get("x", -999), co.get("y", -999)
            m = re.search(r"(\d+)-foot", text)
            d = int(m[1]) if m else round(math.hypot(cx - 25, cy)) if 0 <= cx <= 50 and -5 <= cy < 90 else 0 if re.search("dunk|layup|tip", low) else -1
            three = p.get("pointsAttempted") == 3 or "three point" in low or (made and p.get("scoreValue") == 3)
            kind = next((k for rx, k in KINDS if re.search(rx, low)), "")
            ev.append(["shot", *base, int(made), int(three), int(made and b is not None and "assist" in low), int(not made and b is not None and "block" in low), cx, cy, d, kind])
        elif "rebound" in low:
            ev.append(["reb", *base, int("offensive" in low)])
        elif TOV.search(low) and "foul" not in ty.lower().replace("offensive foul turnover", ""):
            ev.append(["tov", *base])
        elif "foul" in low and "technical" not in low and "draws" not in ty.lower():
            ev.append(["pf", *base])
    date = (datetime.datetime.strptime(comp["date"][:16], "%Y-%m-%dT%H:%M") - datetime.timedelta(hours=6)).strftime("%Y-%m-%d")
    from reasons import report
    return {"v": GAME_VERSION, "report": report(x), "id": x["header"]["id"], "date": date, "final": comp["status"]["type"].get("completed", False), "teams": teams, "players": players, "ev": ev}


def game_file(eid):
    return CACHE / f"games/{eid}.gz"


def on_disk(eid):
    """Whether a finished game is saved in the current format. Reads only the first bytes."""
    try:
        with gzip.open(game_file(eid)) as f:
            return f.read(16).startswith(b'{"v":%d,' % GAME_VERSION)
    except (FileNotFoundError, EOFError, OSError):
        return False


def saved_game(eid):
    """A finished game from disk, or None."""
    try:
        g = json.loads(gzip.decompress(game_file(eid).read_bytes()))
        return g if g.get("v") == GAME_VERSION and g["final"] else None
    except (FileNotFoundError, EOFError, ValueError):
        return None


def raw_game(eid):
    return fetch(f"{SITE}/summary?event={eid}")


def keep_game(eid, body):
    """Shrink a fetched game and save it if it is over."""
    g = compact(loads(body))
    if g["final"]:
        save(game_file(eid), gzip.compress(json.dumps(g, separators=(",", ":")).encode(), 1))
    return g


def game(eid):
    return saved_game(eid) or keep_game(eid, raw_game(eid))


def many(fn, args, workers=32):
    args = list(args)
    with cf.ThreadPoolExecutor(max(1, min(workers, len(args)))) as ex:
        return list(ex.map(lambda a: fn(*a), args))


def team_net(year):
    """Point differential per game for every team, used to grade opponents."""
    def make():
        out = {}
        r = get(f"https://site.api.espn.com/apis/v2/sports/basketball/nba/standings?season={year}")
        for c in r.get("children", []):
            for e in c["standings"]["entries"]:
                s = {k["name"]: k.get("value", 0) for k in e["stats"]}
                out[e["team"]["id"]] = s.get("avgPointsFor", 0) - s.get("avgPointsAgainst", 0)
        return out
    return cached(f"net/{year}.gz", None if year < current_season() else 21600, make)


def league():
    """League averages per team game for every season, from Basketball-Reference."""
    def make():
        import bs4
        req = urllib.request.Request("https://www.basketball-reference.com/leagues/NBA_stats_per_game.html", headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"})
        soup = bs4.BeautifulSoup(urllib.request.urlopen(req, timeout=30).read().decode().replace("<!--", "").replace("-->", ""), "lxml")
        out = {}
        for tr in soup.select("table#stats-Regular-Season tbody tr"):
            d = {c["data-stat"]: c.get_text() for c in tr.find_all(["td", "th"]) if c.get("data-stat")}
            if d.get("lg_id") != "NBA" or not d.get("tov_per_g") or not d.get("fg3a_per_g"):
                continue
            f = lambda k: float(d.get(k) or 0)
            keys = ["fg", "fga", "fg3", "fg3a", "ft", "fta", "orb", "drb", "ast", "stl", "blk", "tov", "pf", "pts"]
            out[str(int(d["season"][:4]) + 1)] = [f(k + "_per_g") for k in keys] + [f("pace"), f("ts_pct"), f("off_rtg"), f("efg_pct")]
        if len(out) < 20:
            raise RuntimeError("league table changed shape")
        return out
    return cached("league.gz", 43200, make, stale=WEEK)
