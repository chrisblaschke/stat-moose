"""Seasons before 2002-03 and career honors, from shipped box scores and Basketball-Reference player pages.

Player ids: an ESPN number for anyone ESPN has play-by-play for (2002-03 on), a Basketball-Reference id
such as "birdla01" for everyone who retired earlier. Either kind works in a link; `slug` maps between them.
Every page is cached on disk, and all copies of the app on this machine share one queue to the site.
"""
import contextvars, hashlib, datetime, fcntl, gzip, json, re, tempfile, time, unicodedata, urllib.error, urllib.request
from functools import lru_cache
from pathlib import Path
import bs4
import pyarrow.parquet as pq
from fastapi import APIRouter, HTTPException
import engine, espn

router = APIRouter()
ROOT = "https://www.basketball-reference.com/"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
SEED = Path(__file__).parent / "data"
PBP = 2003  # first season with ESPN play-by-play
GAP = 3.2  # seconds between page requests
VERSION = 3  # raise it when the parsing of a page changes
KEYS = ["fg", "fga", "fg3", "fg3a", "ft", "fta", "orb", "drb", "ast", "stl", "blk", "tov", "pf", "pts"]
# What is known about a game, one bit for each thing recorded. static/old.js uses the same bits. LINE: there was a three-point line.
BITS = {k: 1 << i for i, k in enumerate("MIN REB ORB DRB AST STL BLK TOV PF FG FGA FG3 FG3A FT FTA LINE TEAM POSS PLAYS BPM DD ZONE TD".split())}
SHAPE = hashlib.sha256(",".join([*BITS, "pm may be None"]).encode()).hexdigest()[:8]  # part of the name of every saved answer, so one made with other flags is never shown
SINCE = {"mp": 1952, "trb": 1951, "orb": 1974, "drb": 1974, "stl": 1974, "blk": 1974, "tov": 1978, "fg3": 1980, "fg3a": 1980}
TIEBREAKERS = {("1950-03-21", "ROC"), ("1950-03-21", "MNL"), ("1956-03-15", "NYK"), ("1956-03-15", "SYR"), ("1956-03-16", "STL"), ("1956-03-16", "MNL"), ("1957-03-14", "STL"), ("1957-03-14", "FTW"), ("1957-03-16", "STL"), ("1957-03-16", "MNL")}  # the league counts these in neither the season nor the playoffs
ALLSTAR = "All-Star"
NEVER = 1e12
until = contextvars.ContextVar("until", default=NEVER)  # when this request should hand back to the page. Commands and exports have no limit


# ---------- fetching ----------
class Later(HTTPException):
    """The request has run long enough for a phone to give up. The page asks again and carries on from the cache."""
    def __init__(self):
        super().__init__(425, "Still loading")


def start(seconds=30):
    until.set(time.time() + seconds)


def fetch(path):
    """One page, for whoever asked. Every program on this computer shares the queue. Nothing in the web app fetches ahead of time."""
    with open(Path(tempfile.gettempdir()) / "bref-queue.lock", "a+") as f:
        while True:
            if time.time() > until.get():
                raise Later()
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(0.03)  # commands that read many pages leave a longer gap between them, so a waiting reader gets in
        f.seek(0)
        wait = float(f.read() or 0) - time.time()
        if wait > 60 or time.time() + wait > until.get():
            fcntl.flock(f, fcntl.LOCK_UN)
            if wait <= 60:
                time.sleep(max(0, min(wait, until.get() - time.time())))  # so the page doesn't ask again at once
                raise Later()
            raise HTTPException(503, f"Basketball-Reference, the source for older seasons, is limiting requests. Try again in {round(wait / 60) + 1} minutes.")
        time.sleep(max(0, wait))
        pause = GAP
        try:
            req = urllib.request.Request(ROOT + path, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read()
                return (gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw).decode()
        except urllib.error.HTTPError as e:
            if e.code == 429:
                pause = float(e.headers.get("Retry-After") or 900)
            if e.code != 404:
                raise
            return ""
        finally:
            f.seek(0)
            f.truncate()
            f.write(str(time.time() + pause))
            f.flush()
            fcntl.flock(f, fcntl.LOCK_UN)  # closing is not enough: a worker process forked meanwhile holds a copy


def page(path, ttl=None):
    asked = espn.CACHE / "ask/br" / (path.removesuffix(".html").strip("/").replace("leagues/", "").replace("playoffs/NBA_", "PO_").replace("/", "_") + ".html.gz")  # the question box keeps the same game logs
    if ttl is None and asked.exists():
        return gzip.decompress(asked.read_bytes()).decode()
    return espn.cached("br/pages/" + re.sub(r"\W+", "_", path) + ".gz", ttl, lambda: fetch(path))


def soup(path, ttl=None):
    return bs4.BeautifulSoup(page(path, ttl).replace("<!--", "").replace("-->", ""), "lxml")  # half the tables sit inside comments


def table(s, tid):
    out = []
    for tr in s.select(f"table#{tid} tbody tr"):
        d = {}
        for c in tr.find_all(["td", "th"]):
            if c.get("data-stat"):
                d[c["data-stat"]] = c.get_text().strip()
                a = c.find("a")
                if a and a.get("href"):
                    d["@" + c["data-stat"]] = a["href"]
        out.append(d)
    return out


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# ---------- local historical indexes: `python bref.py seed` builds them ----------
@lru_cache
def seed(name):
    return json.loads(gzip.decompress((SEED / name).read_bytes()))


def team_table(year, ty=2):
    """{team: [games, minutes, own 14 totals, opponents' 14 totals, pace]} for one season; None where nobody kept count."""
    s = soup(f"{'playoffs' if ty == 3 else 'leagues'}/{'BAA' if year < 1950 else 'NBA'}_{year}.html", None if year < espn.current_season() else 86400)
    abbr = lambda d: (re.search(r"/teams/(\w+)/", d.get("@team", "")) or [None, None])[1]
    out = {}
    for d in table(s, "totals-team"):
        if abbr(d):
            out[abbr(d)] = [num(d.get("g")), num(d.get("mp")), [num(d.get(k)) for k in KEYS], [None] * 14, None]
    for d in table(s, "totals-opponent"):
        if abbr(d) in out:
            out[abbr(d)][3] = [num(d.get("opp_" + k)) for k in KEYS]
    for d in table(s, "advanced-team"):
        if abbr(d) in out:
            out[abbr(d)][4] = num(d.get("pace"))
    return out


def teams(year, ty):
    old, k = seed("teams.json.gz"), f"{year}-{ty}"
    return old[k] if k in old else espn.cached(f"br/teams-{k}.gz", None if year < espn.current_season() else 86400, lambda: team_table(year, ty))


def leagues():
    """League averages per team game for every season, older ones included."""
    return {**seed("league.json.gz"), **espn.league()}


def index_letter(c, ttl):
    out = []
    for d in table(soup(f"players/{c}/", ttl), "players"):
        m = re.search(r"/(\w+)\.html", d.get("@player", ""))
        if m:
            try:
                dob = datetime.datetime.strptime(d.get("birth_date", ""), "%B %d, %Y").strftime("%Y-%m-%d")
            except ValueError:
                dob = ""
            out.append([m[1], d["player"].rstrip("*"), int(d["year_min"]), int(d["year_max"]), dob, d["player"].endswith("*")])
    return out


def newcomers():
    """[slug, name] of everyone who has played this season, from one page, so rookies are found the day after they debut."""
    y = espn.current_season()
    d = table(soup(f"leagues/NBA_{y}_totals.html", 86400), "totals_stats")
    return [[m[1], r["name_display"]] for r in d if (m := re.search(r"/players/./(\w+)\.html", r.get("@name_display", "")))]


def index():
    """Every player ever: {slug: [slug, name, first season, last season, born, Hall of Fame]}."""
    p = espn.CACHE / "br/newcomers.gz"
    return _index(p.stat().st_mtime if p.exists() else 0)


def refresh():
    """Add this season's rookies to the index. The nightly prewarm.py runs it; until then they have their ESPN page without the full honors."""
    espn.cached("br/newcomers.gz", 86400, newcomers)


@lru_cache(1)
def _index(_):
    rows = {r[0]: list(r) for r in seed("players.json.gz")}
    p = espn.CACHE / "br/newcomers.gz"
    if p.exists():
        y = espn.current_season()
        for s, name in json.loads(gzip.decompress(p.read_bytes())):
            rows.setdefault(s, [s, name, y, y, "", False])[3] = y
    return rows


def fold(s):
    s = "".join(c for c in unicodedata.normalize("NFKD", s.lower().replace("ø", "o").replace("đ", "d").replace("ı", "i")) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", re.sub(r"[^a-z0-9 ]", "", s.replace("-", " ")))).strip()


named = [None, {}]


def names():
    """{plain name: [index rows]}, rebuilt when the index changes."""
    ix = index()
    if named[0] is not ix:
        out = {}
        for r in ix.values():
            out.setdefault(fold(r[1]), []).append(r)
        named[:] = [ix, out]
    return named[1]


# ---------- ids ----------
def valid(pid):
    return bool(re.fullmatch(r"\d{1,9}|[a-z'.]{2,9}\d\d", pid))


def iso(dob):  # ESPN writes day/month/year
    m = re.match(r"(\d+)/(\d+)/(\d+)", dob or "")
    return f"{m[3]}-{int(m[2]):02}-{int(m[1]):02}" if m else ""


def slug(pid):
    """The Basketball-Reference id for any player id, or None."""
    if not pid.isdigit():
        return pid if pid in index() else None

    def find(b):
        born, debut = iso(b["dob"]), b.get("debut") or 0
        same = names().get(fold(b["name"]), [])
        exact = [r for r in same if born and r[4] == born]
        if not exact and born:  # nicknames and name changes: same birthday and a shared word
            words = set(fold(b["name"]).split())
            exact = [r for r in index().values() if r[4] == born and words & set(fold(r[1]).split())]
        if not exact:
            exact = [r for r in same if len(same) == 1 and (not born or not r[4] or abs(int(born[:4]) - int(r[4][:4])) <= 1) and (not debut or abs(r[2] - debut) <= 2)]
        return exact[0][0] if len(exact) == 1 else None

    def make():
        return find(espn.bio(pid))
    s = espn.cached(f"br/map/{pid}.gz", None, make)
    return s or espn.cached(f"br/map/{pid}.gz", 86400, make)


def espn_id(pid):
    """The ESPN number for any player id, or None when ESPN has no games for him."""
    if pid.isdigit():
        return pid
    r = index().get(pid)
    if not r or r[3] < PBP:
        return None

    def make():
        for h in espn.search(fold(r[1])):
            if iso(espn.bio(h["id"])["dob"]) == r[4]:
                return h["id"]
    return espn.cached(f"br/map/{pid}.gz", 7 * 86400, make)


def search(q):
    """ESPN ids for players ESPN has games for, Basketball-Reference ids for the rest."""
    want = fold(q).split()
    if not want:
        return []

    def score(r):
        have = fold(r[1]).split()
        if not all(any(h.startswith(w) for h in have) for w in want):
            return None
        whole = sum(w in have for w in want) == len(want)
        return (whole, r[5], min(r[3] - r[2], 12) + (4 if r[3] >= espn.current_season() - 1 else 0))
    local_hits = sorted(((s, r) for r in index().values() if (s := score(r))), key=lambda x: x[0], reverse=True)
    try:
        hits = espn.search(q)
    except Exception:
        hits = []
    by_name = {}
    for h in hits:
        by_name.setdefault(fold(h["name"]), []).append(h)
    out, used = [], set()
    span = lambda r: f"{r[2] - 1}–{r[3]}" if r[3] < espn.current_season() - 1 else f"since {r[2] - 1}"
    for s, r in local_hits[:12]:
        pid = r[0]
        if r[3] >= PBP:
            twins, same = by_name.get(fold(r[1]), []), names()[fold(r[1])]
            if len(twins) == 1 and len(same) == 1:
                pid = twins[0]["id"]
            else:
                pid = next((h["id"] for h in twins if slug(h["id"]) == r[0]), pid)
        used.add(fold(r[1]))
        out.append((s, {"id": pid, "name": r[1], "years": span(r)}))
    order = {h["id"]: i for i, h in enumerate(hits)}
    out.sort(key=lambda x: (not x[0][0], not x[0][1], order.get(x[1]["id"], 99), -x[0][2]))
    rest = [h for n, hs in by_name.items() if n not in used for h in hs]
    return ([x[1] for x in out] + rest)[:8]


# ---------- the player page: seasons, published numbers, honors, background ----------
HONORS = [("Hall of Fame", "Hall of Fame"), ("MVP", "MVP"), ("Finals MVP", "Finals MVP"), ("NBA Champ", "Championships"), ("BAA/NBA Champ", "Championships"), ("BAA Champ", "Championships"), ("All Star", ALLSTAR),
          ("All-NBA", "All-NBA"), ("All-BAA/NBA", "All-NBA"), ("All-BAA", "All-NBA"), ("All-Defensive", "All-Defensive"), ("Def. POY", "Defensive Player of the Year"), ("ROY", "Rookie of the Year"), ("All-Rookie", "All-Rookie"),
          ("Sixth Man", "Sixth Man of the Year"), ("6MOY", "Sixth Man of the Year"), ("Most Improved", "Most Improved Player"), ("MIP", "Most Improved Player"), ("CPOY", "Clutch Player of the Year"), ("Clutch POY", "Clutch Player of the Year"),
          ("WCF MVP", "Conference finals MVP"), ("ECF MVP", "Conference finals MVP"), ("AS MVP", "All-Star Game MVP"), ("IST MVP", "NBA Cup MVP"), ("NBA Cup MVP", "NBA Cup MVP"), ("Scoring Champ", "Scoring titles"), ("TRB Champ", "Rebounding titles"),
          ("AST Champ", "Assist titles"), ("STL Champ", "Steals titles"), ("BLK Champ", "Blocks titles"), ("NBA 75th Anniv. Team", "NBA 75th Anniversary Team")]


def year(d):
    m = re.match(r"(\d{4})-\d\d", d.get("year_id", ""))
    return int(m[1]) + 1 if m else None


def profile_file(s):
    return f"br/player/{s}-v{VERSION}.gz"


def renewed(s):
    """How many seconds a player page lasts: a day while he plays, forever once he has retired."""
    return None if index()[s][3] < espn.current_season() - 1 else 86400


def known(s):
    p, ttl = espn.CACHE / profile_file(s), renewed(s)
    return p.exists() and (ttl is None or time.time() - p.stat().st_mtime < ttl)


def profile(s, fresh=False):
    """Everything used from one player page. An old copy will do unless fresh, which only the honors request and exports ask for."""
    ttl = renewed(s)
    make = lambda: _profile(s, ttl)
    try:
        return espn.cached(profile_file(s), ttl if fresh else None, make)
    except Later:
        raise
    except Exception:
        if not (espn.CACHE / profile_file(s)).exists():
            raise
        return espn.cached(profile_file(s), None, make)


def _profile(s, ttl):
    d = soup(f"players/{s[0]}/{s}.html", ttl)
    if not d.select_one("#meta"):
        raise HTTPException(404, "That player isn’t on Basketball-Reference.")
    seasons, aba, aba_awards = {}, [], {}
    for ty, end in ((2, ""), (3, "_post")):
        for name in ("totals_stats", "advanced", "pbp_stats", "shooting"):
            for r in table(d, name + end):
                y = year(r)
                if y and r.get("comp_name_abbr") == "ABA":
                    aba.append(y)
                    if name == "totals_stats":
                        aba_awards[f"{y}-{ty}"] = r.get("awards", "")
                if not y or r.get("comp_name_abbr") not in ("NBA", "BAA") or not num(r.get("games")):
                    continue
                o = seasons.setdefault(f"{y}-{ty}", {})
                if name in o:
                    continue  # traded players: the combined row comes first
                o[name] = {k: v for k, v in ((k, num(v)) for k, v in r.items() if k[0] != "@") if v is not None}
                if name == "totals_stats":
                    o["pos"], o["awards"] = r.get("pos", ""), r.get("awards", "")
    meta = d.select_one("#meta")
    text = re.sub(r"\s+", " ", meta.get_text(" ", strip=True))
    get = lambda rx: (re.search(rx, text) or [None, ""])[1]
    born = meta.select_one("#necro-birth")
    drafted = re.search(r"Draft: (.+?) , (\d+)\w\w round \((?:\d+\w\w pick, )?(\d+)\w\w overall\), (\d{4})", text)
    img = meta.select_one(".media-item img")
    h, w = re.search(r"\b(\d)-(\d+) , ", text), get(r"(\d+)lb")
    name = d.select_one("#meta h1").get_text(strip=True)
    bling = []
    for li in d.select("#bling li"):
        t = li.get_text(" ", strip=True)
        m = re.match(r"(\d+)x (.+)|\d{4}(?:-\d\d)? (.+)", t)
        bling.append([m[2] or m[3], int(m[1] or 1)] if m else [t, 1])
    stars = [r.get("lg_id") for r in table(d, "all_star")]
    return {"name": name, "born": born["data-birth"] if born and born.get("data-birth") else "", "height": f"{h[1]}' {h[2]}\"" if h else "", "weight": f"{w} lbs" if w else "",
            "draft": f"{drafted[4]}: Rd {drafted[2]}, Pk {drafted[3]}" if drafted else "Undrafted" if "Draft:" not in text else "", "img": img["src"] if img else "",
            "bling": bling, "aba": sorted(set(aba)), "aba_stars": stars.count("ABA"), "aba_awards": aba_awards, "seasons": seasons}


def honors(s, fresh=False):
    """[[honor, count, detail], ...], most important first."""
    p = profile(s, fresh)
    got = {}
    for name, n in p["bling"]:
        if "ABA" in name.split("/")[0].split(" ")[0].replace("All-", "") and "BAA" not in name:
            got[name.replace("Champ", "championships")] = n
            continue
        label = next((v for k, v in HONORS if k == name), None)
        if label:
            got[label] = got.get(label, 0) + n
    tally = {}
    for k, o in p["seasons"].items():
        if k.endswith("-2"):
            for a in o.get("awards", "").split(","):
                tally[a] = tally.get(a, 0) + 1
    detail = {}
    for lab, code in (("All-NBA", "NBA"), ("All-Defensive", "DEF")):
        parts = [f"{tally[code + str(i)]} {w} team" for i, w in ((1, "first"), (2, "second"), (3, "third")) if tally.get(code + str(i))]
        if parts and sum(tally.get(code + str(i), 0) for i in (1, 2, 3)) == got.get(lab):
            detail[lab] = ", ".join(parts)
    early = [a for v in p["aba_awards"].values() for a in v.split(",")]
    for lab, n in ((ALLSTAR, p["aba_stars"]), ("MVP", early.count("MVP-1")), ("Rookie of the Year", early.count("ROY-1")), ("All-Defensive", early.count("DEF1"))):
        if n and got.get(lab):
            detail[lab] = f"{n} in the ABA"
    order = [v for _, v in HONORS]
    return [[k, got[k], detail.get(k, "")] for k in sorted(got, key=lambda k: order.index(k) if k in order else 99)]


def bio(pid):
    """ESPN's background when it has the player, Basketball-Reference's otherwise, always with full honors."""
    s, e = slug(pid), pid if pid.isdigit() else None
    b = dict(espn.bio(e)) if e else {}
    old = s and index()[s][3] < PBP
    if s and (old or not e):
        p, r = profile(s), index()[s]
        y, m, d = (p["born"] or r[4] or "--").split("-")
        last = [w for w in p["name"].split() if fold(w)][-1]
        pos = [o["pos"] for o in p["seasons"].values() if o.get("pos")]
        b = {"id": s, "name": p["name"], "last": last, "debut": r[2] - 1, "pos": max(set(pos), key=pos.count).split("-")[0] if pos else "", "team": "",
             "dob": f"{int(d)}/{int(m)}/{y}" if y else "", "height": p["height"], "weight": p["weight"], "draft": p["draft"], "img": p["img"], "awards": {}}
    if not b:
        raise HTTPException(404, "No such player.")
    if s and (old or not e or known(s)):
        b["honors"], b["aba"] = honors(s), profile(s)["aba"]
        b["img2"] = profile(s)["img"]
        b["img"] = b["img"] or b["img2"]
    elif s:
        b["honors_later"] = True  # not worth holding the page for
    return b


# ---------- seasons and games ----------
def canon(pid):
    """The one id used inside: the ESPN number if he has played since play-by-play began, else the Basketball-Reference id."""
    s = slug(pid)
    if not s:
        return pid
    return s if index()[s][3] < PBP else espn_id(pid) or s


def first(pid):
    """First season to take from ESPN. Everything before it comes from Basketball-Reference."""
    return PBP if pid.isdigit() else 9999


def seasons(pid):
    """Every NBA season he played, oldest first."""
    ys = {int(k[:4]) for k in profile(slug(pid))["seasons"]} if has_old(pid) else espn.seasons(pid)  # ESPN's list fails for some retired players
    return sorted(y for y in ys if y <= espn.current_season())


def has_old(pid):
    s = slug(pid)
    return bool(s) and (index()[s][2] <= PBP or not pid.isdigit())


def count(pid, ty):
    """Games played in the older seasons, without loading any."""
    if not has_old(pid):
        return 0
    return sum(int(o["totals_stats"]["games"]) for k, o in profile(slug(pid))["seasons"].items() if k.endswith(f"-{ty}") and "totals_stats" in o and int(k[:4]) < first(pid))


@lru_cache(64)
def shipped(s):
    """{season: rows} for one player from data/games.parquet, which old_games.py builds from a public-domain data set."""
    out = {}
    for r in pq.read_table(SEED / "games.parquet", filters=[("slug", "=", s)]).to_pylist():
        r["sc"] = [r["us"], r["them"]]
        out.setdefault(r["s"], []).append(r)
    return out


def gaps(s, y):
    """{2: [...], 3: [...]}: what in the shipped games doesn't add up to the published season, worked out by old_games.py. "games" means some are missing."""
    mine = seed("gaps.json.gz").get(s, {})
    return {ty: mine.get(f"{y}-{ty}", []) for ty in (2, 3)}


def refused(s, y):
    """{type: stats that don't add up} for parts of the season where his own page was read and is further from the published totals than the shipped games."""
    mine = seed("refused.json.gz").get(s, {})
    return {ty: mine[f"{y}-{ty}"] for ty in (2, 3) if f"{y}-{ty}" in mine}


def needs_page(s, y):
    """Whether the season can't be shown at all without his Basketball-Reference page. Any other gap shows a dash, or the published season number for the whole season."""
    return y not in shipped(s) or any(k in ("games", "pts") for g in gaps(s, y).values() for k in g)


def log_file(s, y):
    return f"br/log/{s}-{y}-v{VERSION}.gz"


def log(s, y, wait=True):
    """One season of game rows, both regular season (2) and playoffs (3): the shipped ones, else his Basketball-Reference page.
    Without wait, stats that don't add up are left blank unless the page has been read before."""
    mine, bad, no = shipped(s).get(y, []), gaps(s, y), refused(s, y)
    keep, mine = [{**r, **dict.fromkeys(no[r["ty"]])} for r in mine if r["ty"] in no], [r for r in mine if r["ty"] not in no]
    if (mine or keep) and not any(bad.values()):
        return mine + keep
    if not needs_page(s, y) and not wait and not (espn.CACHE / log_file(s, y)).exists():
        return keep + [{**r, **dict.fromkeys(bad[r["ty"]])} for r in mine]
    return keep + adopt([r for r in page_log(s, y) if r["ty"] not in no and r["tm"] in teams(y, 2)], mine)  # his page can include ABA games


def adopt(rows, mine):
    """Basketball-Reference's rows with what only the shipped ones have: plus/minus, and the game's date and id, so links, checkboxes and meetings agree
    for everyone who played in it. Dates can be a day apart, so then the score has to match too."""
    day, left, own = lambda d: datetime.date.fromisoformat(d).toordinal(), list(mine), {}
    for gap in (0, 1):
        for i, r in enumerate(rows):
            o = None if i in own else next((o for o in left if o["opp"] == r["opp"] and abs(day(o["d"]) - day(r["d"])) == gap and (gap == 0 or [o["us"], o["them"], o["pts"]] == [*r["sc"], r["pts"]])), None)
            if o:
                own[i] = o
                left.remove(o)
    return [{**r, **{k: own[i][k] for k in ("id", "d", "h", "pm")}} if i in own else {**r, "h": r["h"] and r["id"][9:] == r["tm"], "d": f"{r['id'][:4]}-{r['id'][4:6]}-{r['id'][6:8]}"} for i, r in enumerate(rows)]


def trim(rows, games):
    """Some logs list a game he sat out. If there are exactly as many empty lines as games too many, they go."""
    empty = [r for r in rows if not any(r[k] for k in ("mp", "trb", *KEYS))]
    return [r for r in rows if r not in empty] if games and empty and len(rows) - len(empty) == games else rows


def page_log(s, y):
    return [r for r in _page_log(s, y) if (r["d"], r["tm"]) not in TIEBREAKERS]


def _page_log(s, y):
    ttl = None if y < espn.current_season() else 21600

    def make():
        d = soup(f"players/{s[0]}/{s}/gamelog/{y}", ttl)
        out = []
        for ty, name in ((2, "player_game_log_reg"), (3, "player_game_log_post")):
            for r in table(d, name):
                m = re.match(r"([WLT]), (\d+)-(\d+)(?: \((\d*)OT\))?", r.get("game_result", ""))
                if not r.get("date") or num(r.get("pts")) is None or not m:
                    continue
                mp = r.get("mp", "")
                mins = int(mp.split(":")[0]) + int(mp.split(":")[1]) / 60 if ":" in mp else num(mp)
                gid = re.search(r"boxscores/(\w+)\.html", r.get("@date", ""))
                out.append({"id": gid[1] if gid else r["date"].replace("-", "") + "0" + min(r["team_name_abbr"], r["opp_name_abbr"]), "d": r["date"], "ty": ty, "tm": r["team_name_abbr"], "opp": r["opp_name_abbr"], "h": r.get("game_location") != "@",
                            "sc": [int(m[2]), int(m[3])], "ot": int(m[4] or 1) if "OT" in r["game_result"] else 0, "mp": mins, "trb": num(r.get("trb")), **{k: num(r.get(k)) for k in KEYS}})
        return out
    return espn.cached(log_file(s, y), ttl, make)


def adv_file(s, y):
    return f"br/adv/{s}-{y}-v{VERSION}.gz"


def game_bpm(s, y, wait=True):
    """{date: Box Plus/Minus} from the advanced game log, which starts in 1984-85. Without wait, only a page read before counts:
    the published season number already gives the right answer for a whole season."""
    if y < 1985:
        return {}
    if not wait and not (espn.CACHE / adv_file(s, y)).exists():
        return {}

    def make():
        d = soup(f"players/{s[0]}/{s}/gamelog-advanced/{y}")
        return {r["date"]: num(r.get("bpm")) for t in ("reg", "post") for r in table(d, "player_game_log_adv_" + t) if r.get("date") and num(r.get("bpm")) is not None}
    return espn.cached(adv_file(s, y), None if y < espn.current_season() else 21600, make)


def tidy(r, y):
    """One line of a box score, or a season's totals. `known` says which stats were recorded; before the three-point line, no threes is a fact."""
    r = {**r, **{k: 0 if k in ("fg3", "fg3a") else None for k in ("mp", "trb", *KEYS) if y < SINCE.get(k, 0)}}
    if y >= 1974 and sum(r[k] is None for k in ("trb", "orb", "drb")) == 1:  # two of them give the third
        if r["trb"] is None:
            r["trb"] = r["orb"] + r["drb"]
        else:
            k, other = ("orb", "drb") if r["orb"] is None else ("drb", "orb")
            r[k] = r["trb"] - r[other] if r["trb"] >= r[other] else None
    r["known"] = {k for k in ("mp", "trb", *KEYS) if r[k] is not None}
    return r


def shape(r, y, T, secs, poss, side, info):
    """The part of a row that engine.build also makes, from a game's box score or from a season's totals. secs, poss and side: what his teams played."""
    adv, on, shot = (info.get(k, {}) for k in ("advanced", "pbp_stats", "shooting"))
    ok = lambda *k: set(k) <= r["known"]
    p = [r[k] or 0 for k in KEYS]
    if ok("trb") and not ok("orb", "drb"):
        p[6:8] = [0, r["trb"]]  # the page adds the two up for rebounds; without both there is no split to show
    tens = sum(x >= 10 for x in (p[13], p[6] + p[7], *p[8:11]))
    could = sum(not ok(k) and r.get("most", {}).get(k, 10) >= 10 for k in ("trb", "ast", *(("stl", "blk") if y >= 1974 else ())))
    settled = lambda n: tens >= n or tens + could < n  # a double- or triple-double is certain, or what is missing can't make it one
    names = {"MIN": "mp", "REB": "trb", **{k.upper(): k for k in KEYS if k != "pts"}}
    have = {b for b, k in names.items() if ok(k)}
    have |= {b for b, yes in (("LINE", y >= 1980), ("TEAM", T), ("POSS", T and poss), ("BPM", r["bpm"] is not None), ("DD", settled(2)), ("TD", settled(3)), ("ZONE", "pct_fga_00_03" in shot and ok("fg3", "fg3a", "fga"))) if yes}
    if ok("trb") and not ok("orb", "drb"):
        have -= {"ORB", "DRB"}
    sec = round((r["mp"] or 0) * 60)
    share = min(1, sec / secs)
    cut = lambda v, f: [round(x * f, 3) for x in v]
    z, zm = [0] * 4, [0] * 4
    if "ZONE" in have:
        twos = p[1] - p[3]  # his own twos, spread by where he took them that season
        season = sum(shot.get("pct_fga_" + k, 0) for k in ("00_03", "03_10", "10_16", "16_xx")) or 1
        for i, ks in enumerate((["00_03"], ["03_10"], ["10_16", "16_xx"])):
            for k in ks:
                n = twos * shot.get("pct_fga_" + k, 0) / season
                z[i] += n
                zm[i] += n * shot.get("fg_pct_" + k, 0)
        z[3], zm[3] = p[3], p[2]
    empty = {"p": [0] * 14, "sec": 0, "tsec": 0, "on": [[0] * 14, [0] * 14, [0, 0]], "off": [[0] * 14, [0] * 14, [0, 0]], "z": [0] * 4, "zm": [0] * 4, "a": [0] * 3, "m": [0] * 4, "c": [0] * 9, "sh": []}
    seg = {**empty, "p": p, "sec": sec, "tsec": secs if sec else 0, "on": [cut(side[0], share), cut(side[1], share), [round(poss * share, 3)] * 2], "off": [cut(side[0], 1 - share), cut(side[1], 1 - share), [round(poss * (1 - share), 3)] * 2], "z": [round(x, 3) for x in z], "zm": [round(x, 3) for x in zm]}
    return {"s": y, "seg": [seg, empty], "bpm": [round(r["bpm"] or 0, 2)] * 2, "has": sum(BITS[b] for b in have), "pub": [adv.get("per"), adv.get("ws_per_48"), on.get("plus_minus_on"), on.get("plus_minus_net")]}


def season_rows(s, y, ty, wait=True):
    """Games in the same shape engine.build makes, with everything unknown left out of the `has` bits. Nothing is estimated for a single game.
    When a stat's games don't add up to the published season, the first row carries the season itself as `tot`, for whoever uses all of it."""
    info = profile(s)["seasons"].get(f"{y}-{ty}", {})
    tot = info.get("totals_stats", {})
    if not tot and y <= PBP:
        return []  # he didn't play then, so there is no page to read
    rows = [tidy(r, y) for r in trim([r for r in log(s, y, wait) if r["ty"] == ty], tot.get("games"))]
    if not rows:
        return []
    line = tidy({k: tot.get(k) for k in ("mp", "trb", *KEYS)}, y)
    most = {k: line[k] - sum(r[k] or 0 for r in rows) for k in ("trb", "ast", "stl", "blk") if k in line["known"]}  # all that the games with a blank can share
    most = {k: n for k, n in most.items() if n >= 0}  # more in the games than in the season proves nothing
    bpms, tm = game_bpm(s, y, wait), teams(y, ty)
    published = info.get("advanced", {}).get("bpm")
    known = [(bpms[r["d"]], r["mp"]) for r in rows if r["d"] in bpms and r["mp"]]
    shift = published - sum(b * m for b, m in known) / sum(m for _, m in known) if known and published is not None else 0  # game grades average to the published season
    out, played = [], [0, 0, [[0] * 14, [0] * 14], True]
    for r in rows:
        T, secs = tm.get(r["tm"]), 2880 + 300 * r["ot"]
        poss, side = 0, [[0] * 14, [0] * 14]
        if T:
            per = secs / 60 * 5 / (T[1] or T[0] * 241)
            side = [[(v or 0) * per for v in T[2]], [(v or 0) * per for v in T[3]]]
            poss = T[4] * secs / 2880 if T[4] and y >= 1974 else 0
        played = [played[0] + secs, played[1] + poss, [[a + b for a, b in zip(*x)] for x in zip(played[2], side)], played[3] and T]
        b = bpms.get(r["d"])
        r["bpm"], r["most"] = b + shift if b is not None else published, most
        row = {"id": r["id"], "d": r["d"], "ty": ty, "opp": r["opp"], "h": r["h"], "sc": r["sc"], "tm": r["tm"], "pm": r.get("pm"), "min": round(r["mp"]) if r["mp"] is not None else None, "pbp": False, "x": [0, 0, 0], **shape(r, y, T, secs, poss, side, info)}
        if y >= 1985 and not bpms:
            row["sb"] = 1  # season Box Plus/Minus
        gap = [k for k in ("mp", "trb", *KEYS) if y >= SINCE.get(k, 0) and k not in r["known"]]
        if gap:
            row["gap"] = gap
        out.append(row)
    off = [k for k in line["known"] if (any(r[k] is None for r in rows) or abs(sum(r[k] for r in rows) - line[k]) > 1e-6)]
    games = tot.get("games") or 0
    if games and (off or len(rows) != games):  # also when a log lacks a game, or lists one the league didn't count
        for k in line:  # a total nobody published: his games, if they all have it
            if k != "known" and line[k] is None and all(k in r["known"] for r in rows):
                line[k] = sum(r[k] for r in rows)
                line["known"].add(k)
        out[0]["tot"] = {"n": len(rows), "g": int(games), "off": len(rows) != games or off != ["mp"], **shape({**line, "bpm": published}, y, played[3], *played[:3], info)}
    return out


def games(pid, mode, val, ty, tell):
    """The part of a selection that comes before play-by-play."""
    if not has_old(pid):
        return []
    s, ys = slug(pid), seasons(pid)
    if mode == "season":
        ys = [val] if val in ys else ys[-1:]
    ys = [y for y in ys if y < first(pid)]
    out, left = [], val
    for i, y in enumerate(ys):
        tell(f"{index()[s][1]}: season {i + 1} of {len(ys)}")
        if mode != "first":
            out += season_rows(s, y, ty, wait=until.get() == NEVER)
            continue
        # The first so many games: each season uses up as many as were played, even when some have no box score, and every number is a game's own.
        rows = [{k: v for k, v in r.items() if k != "tot"} for r in season_rows(s, y, ty)]
        played = int(count_in(s, y, ty)) or len(rows)
        out += rows[:played] if left >= played else rows[:max(0, left - max(0, played - len(rows)))]  # only games that must be among the first `left`, wherever the missing ones were
        left -= played
        if left <= 0:
            break
    return out


def count_in(s, y, ty):
    return profile(s)["seasons"].get(f"{y}-{ty}", {}).get("totals_stats", {}).get("games", 0)


def due(pid, mode, val, ty):
    """How many games before play-by-play the selection should have, by the published count."""
    if not has_old(pid):
        return 0
    if mode == "first":
        return min(val, count(pid, ty))
    ys = seasons(pid)
    return int(sum(count_in(slug(pid), y, ty) for y in ([val] if mode == "season" and val in ys else ys[-1:] if mode == "season" else ys) if y < first(pid)))


def join(pid, old, new, ty, whole=True, late=False):
    """The older games and ESPN's. A whole 2002-03 carries its published totals, because ESPN's minutes for it are short."""
    if not has_old(pid) or first(pid) != PBP:
        return old + new
    s, new = slug(pid), repair(slug(pid), new, ty)
    if late and PBP in seasons(pid) and not any(g["s"] == PBP for g in new):  # ESPN lists none of his games that season
        new = [{k: v for k, v in r.items() if k != "tot"} for r in season_rows(s, PBP, ty)] + new
    mine, info = [g for g in new if g["s"] == PBP], profile(s)["seasons"].get(f"{PBP}-{ty}", {})
    if whole and mine and info.get("totals_stats", {}).get("games"):
        t = info["totals_stats"]
        line = tidy({k: t.get(k) for k in ("mp", "trb", *KEYS)}, PBP)
        mine[0]["tot"] = {"n": len(mine), "g": int(t["games"]), "off": True, "box": True, **shape({**line, "bpm": None}, PBP, None, 1, 0, [[0] * 14, [0] * 14], {})}
    return old + new


def nothing(pid, mode, val, ty):
    """Why there is nothing to compare."""
    b, ys = bio(pid), seasons(pid)
    if not ys and b.get("aba"):
        return f"{b['name']} played only in the ABA, which NBA records leave out."
    if count(pid, ty) and mode == "first":
        return f"There are no box scores for the first {val} games of {b['name']}. Try more games."
    return f"No {'playoff ' if ty == 3 else ''}games found for {b['name']}" + (f" in {val - 1}-{val % 100:02}." if mode == "season" and val in ys else ".")


def finish(d):
    """A saved copy of the page can't ask for anything later, so fetch what a live page would."""
    for s in ("a", "b"):
        if d[s]["bio"].pop("honors_later", None):
            try:
                d[s]["bio"]["honors"] = honors(slug(d[s]["bio"]["id"]), fresh=True)
            except Exception as e:  # the page falls back to ESPN's shorter list and says so
                print("honors left out of the saved copy", repr(e))
    if not d["h2h_ready"]:
        try:
            d["h2h"], d["h2h_ready"] = h2h(d["a"]["bio"]["id"], d["b"]["bio"]["id"]) + d["h2h"], True
        except Exception as e:
            print("older meetings left out of the saved copy", repr(e))
            d["h2h_ready"] = "failed"
    return d


def state(a, b):
    """What the finished page depends on here, beyond bios and season lists."""
    now = espn.current_season()
    graded = [(espn.CACHE / f(slug(p), y)).exists() for p in (a, b) if has_old(p) for y in seasons(p) if y <= 2012 for f in (adv_file, log_file)]
    return [h2h(a, b, cached_only=True) is not None, graded, [log(slug(p), now) for p in (a, b) if not p.isdigit() and now in seasons(p)]]


def repair(s, games, ty):
    """Swap ESPN games that have no play-by-play for the Basketball-Reference version, and add 2002-03 games ESPN never listed."""
    for y in sorted({g["s"] for g in games if g["s"] <= 2012 and (g["s"] == PBP or not g["pbp"])}):
        better = {r["d"]: {k: v for k, v in r.items() if k != "tot"} for r in season_rows(s, y, ty)}  # a few games out of the season, so they need their own numbers
        mine = {g["d"] for g in games if g["s"] == y and g["pbp"]}
        games = [g for g in games if g["s"] != y or g["pbp"] or g["d"] not in better] + [r for d, r in better.items() if d not in mine and (y == PBP or any(g["d"] == d for g in games))]
    return sorted(games, key=lambda g: g["d"])


# ---------- head to head before play-by-play ----------
def h2h(a, b, cached_only=False):
    """Games against each other before 2002-03, or None when the logs still have to be fetched."""
    a, b = canon(a), canon(b)
    sa, sb = slug(a), slug(b)
    if not sa or not sb:
        return []
    ys = [y for y in set(seasons(a)) & set(seasons(b)) if y < max(first(a), first(b))]
    if cached_only and any(needs_page(s, y) and not (espn.CACHE / log_file(s, y)).exists() for s in (sa, sb) for y in ys):
        return None
    out = []
    for y in sorted(ys):
        wait = until.get() == NEVER
        theirs = {}
        for r in log(sb, y, wait):
            theirs.setdefault((r["d"], r["opp"], r["tm"]), []).append(r)
        for r in log(sa, y, wait):
            same = theirs.get((r["d"], r["tm"], r["opp"]))
            if same:
                # Same game, or the same score where the two sources number a game differently. Milwaukee and Baltimore played twice on 1954-03-08.
                o = next((x for x in same if x["id"] == r["id"]), None) or next((x for x in same if list(x["sc"]) == list(r["sc"])[::-1]), None)
                if not o:
                    continue
                box = lambda r: [r["mp"], r.get("pm"), *[None if y < SINCE.get(k, 0) else r[k] for k in KEYS], r["trb"]]
                out.append({"d": r["d"], "ty": r["ty"], "a": box(r), "b": box(o), "sc": r["sc"], "t": [r["tm"], o["tm"]]})
    return out


@router.get("/api/honors")
def api_honors(p: str):
    s = slug(p) if valid(p) else None
    if not s:
        raise HTTPException(404, "No such player")
    start()
    return honors(s, fresh=True)


@router.get("/api/h2h")
def api_h2h(a: str, b: str):
    if not (valid(a) and valid(b)):
        raise HTTPException(422, "Bad request")
    start()
    return h2h(a, b)


# ---------- command line ----------
def write_seed():
    import string
    SEED.mkdir(exist_ok=True)
    put = lambda n, v: (SEED / n).write_bytes(gzip.compress(json.dumps(v, separators=(",", ":"), ensure_ascii=False).encode(), mtime=0))
    put("players.json.gz", [r for c in string.ascii_lowercase for r in index_letter(c, 7 * 86400)])
    put("teams.json.gz", {f"{y}-{ty}": team_table(y, ty) for y in range(1947, 2004) for ty in (2, 3)})
    lg = {}
    for d in table(soup("leagues/NBA_stats_per_game.html", 86400), "stats-Regular-Season"):
        if d.get("lg_id") in ("NBA", "BAA") and int(d["season"][:4]) + 1 < PBP:
            lg[str(int(d["season"][:4]) + 1)] = [num(d.get(k + "_per_g")) or 0 for k in KEYS] + [num(d.get(k)) or 0 for k in ("pace", "ts_pct", "off_rtg", "efg_pct")]
    put("league.json.gz", lg)


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["seed"]:
        write_seed()
    elif sys.argv[1:2] == ["warm"]:
        # python bref.py warm [ids]: read the game logs of seasons that don't add up, so old_games.py can ship them. Without ids: seasons since
        # 1954-55 with games missing or points wrong, then everything the 200 best-known players lack, then the years before (hours).
        best = {r[0] for r in [r for r in sorted(index().values(), key=lambda r: (not r[5], r[2] - r[3])) if r[2] <= PBP][:200]}
        only, todo = {slug(p) for p in sys.argv[2:]}, set()
        for s, o in seed("gaps.json.gz").items():
            for k, v in o.items():
                y, broken = int(k[:4]), bool({"games", "pts"} & set(v))
                urgent = broken and y >= 1955
                if (s in only if only else broken or s in best) and not (espn.CACHE / log_file(s, y)).exists():
                    todo.add((s, y, 0 if urgent else 1 if s in best else 2))
        todo = sorted({(s, y): n for s, y, n in sorted(todo, reverse=True)}.items(), key=lambda t: (t[1], t[0][1], t[0][0]))
        todo = [t for t, _ in todo]
        for i, (s, y) in enumerate(todo):
            try:
                page_log(s, y)
            except Exception as e:
                print("skipped", s, y, repr(e), flush=True)
            if i % 25 == 0:
                print(i, "of", len(todo), index()[s][1], flush=True)
            time.sleep(0.1)  # let a waiting reader into the queue
        print("done", flush=True)
