"""What was true about a player or a game on the day: number, position, height, college, draft, arena, overtime.
Anything that can change is dated. Run: ask_facts.py build. Writes who, bio, gameinfo and log parquet files next to the box scores."""
import collections, csv, datetime, html, json, re, sys
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb, pyarrow as pa, pyarrow.parquet as pq
import ask_data as data, espn

DIR = data.DIR
CITY = {"Atlanta": 1, "St. Louis": 1, "Milwaukee Hawks": 1, "Tri-Cities": 1, "Boston": 2, "New Orleans Jazz": 26, "New Orleans": 3, "Chicago Zephyrs": 27, "Chicago Packers": 27, "Chicago": 4, "Cleveland": 5, "Dallas": 6, "Denver": 7, "Detroit": 8, "Fort Wayne": 8, "Ft. Wayne": 8, "Golden State": 9, "San Francisco": 9, "Philadelphia Warriors": 9, "Houston": 10, "San Diego Rockets": 10, "Indiana": 11, "Los Angeles Clippers": 12, "San Diego Clippers": 12, "Buffalo": 12, "Los Angeles Lakers": 13, "Minneapolis": 13, "Miami": 14, "Milwaukee": 15, "Minnesota": 16, "Brooklyn": 17, "New Jersey": 17, "New York Nets": 17, "New York": 18, "Orlando": 19, "Philadelphia": 20, "Syracuse": 20, "Phoenix": 21, "Portland": 22, "Sacramento": 23, "Kansas City": 23, "Cincinnati": 23, "Rochester": 23, "San Antonio": 24, "Oklahoma City": 25, "Seattle": 25, "Utah": 26, "Washington": 27, "Capital": 27, "Baltimore": 27, "Toronto": 28, "Memphis": 29, "Vancouver": 29, "Charlotte": 30}
ZONE = {**dict.fromkeys((4, 3, 6, 10, 15, 16, 24, 25, 29), "America/Chicago"), **dict.fromkeys((7, 26), "America/Denver"), 21: "America/Phoenix", **dict.fromkeys((9, 12, 13, 22, 23), "America/Los_Angeles")}


def zone(t, s):
    return ZoneInfo("America/Los_Angeles" if t == 25 and s <= 2008 or t == 29 and s <= 2001 else ZONE.get(t, "America/New_York"))


def team(name):
    return next((CITY[k] for k in sorted(CITY, key=len, reverse=True) if name.startswith(k)), None)


def plain(x):
    return html.unescape(re.sub(r"<[^>]+>", "", x or "")).strip()


def table(path, tid, ttl=None):
    """The rows of one table: (player id, {column: text}, raw row)."""
    try:
        h = data.bref(path, ttl).replace("<!--", "").replace("-->", "")
    except Exception as e:
        if isinstance(e, RuntimeError) or getattr(e, "code", None) in (401, 403, 429):
            raise  # Do not continue requesting pages after denial or throttling.
        print("skipped", path, repr(e), file=sys.stderr)
        return
    i = h.find(f'id="{tid}"')
    rd = None
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", h[i:h.find("</table>", i)] if i >= 0 else "", re.S):
        rd = (re.search(r">\s*Round (\d+)\s*<", tr) or [0, rd])[1]  # the draft puts the round in a heading above its picks
        slug = re.search(r'data-append-csv="([^"]+)"', tr) or re.search(r"""href=["']/players/\w/(\w+)\.html""", tr)
        if slug:
            yield slug[1], {"round_num": rd} | {k: plain(v) for k, v in re.findall(r'data-stat="([^"]+)"[^>]*>(.*?)</t[hd]>', tr, re.S)}, tr


def stints(c):
    """Every player's first and last game with each team, each season."""
    c.execute(f"create table box as select gid,s,ty,d,pid,n,tid,oid,h,m,pts from read_parquet('{DIR / 'box.parquet'}')")
    c.execute("insert into box " + data.early_sql("gid,s,ty,d,pid,n,tid,oid,h,m::float,pts"))
    for t in ("tid", "oid"):
        c.execute(f"update box set {t}=30 where {t}=3 and s<=2002")
    c.execute("create table st as select pid,s,tid,any_value(n) n,min(d) d0,max(d) d1,count(*) filter(ty=2) g,coalesce(sum(pts) filter(ty=2),0) pts from box group by 1,2,3")


def totals(cur):
    for y in range(1950, cur + 1):
        for slug, r, _ in table(f"leagues/NBA_{y}_totals.html", "totals_stats", 86400 if y == cur else None):
            t = data.FRANCHISE.get(r.get("team_name_abbr") or r.get("team_id"))
            if t:
                yield slug, y, 30 if t == 3 and y <= 2002 else t, r.get("pos", ""), int(r.get("games") or r.get("g") or 0), int(r.get("pts") or 0), (r.get("name_display") or r.get("player") or "").rstrip("*")


def ids(c, rows):
    """Basketball-Reference's id to ours: whoever played as many games and scored as many points for that team that season, most seasons."""
    out = dict((s, p) for s, p in c.execute(f"select distinct slug,pid from read_parquet('{DIR / 'old.parquet'}')").fetchall())
    line = collections.defaultdict(list)
    for p, s, t, n, g, pts in c.execute("select pid,s,tid,n,g,pts from st").fetchall():
        line[s, t].append((p, g, pts, data.fold(n)))
    votes = collections.defaultdict(collections.Counter)
    for slug, y, t, _, g, pts, n in rows:
        if slug in out:
            continue
        for p, g2, pts2, n2 in line.get((y, t), []):
            same = data.fold(n).split()[-1:] == n2.split()[-1:]
            near = abs(g - g2) <= 2 and abs(pts - pts2) <= 12
            votes[slug][p] += 3 * (data.fold(n) == n2) + 2 * (same and near) + (same or g >= 15 and g == g2 and pts == pts2)
    taken = set(out.values())
    for slug, v in sorted(votes.items(), key=lambda kv: -max(kv[1].values(), default=0)):
        for p, k in v.most_common(2):
            if k and p not in taken:
                out[slug] = p
                taken.add(p)
                break
    return out


def build_who(c, cur):
    rows = list(totals(cur))
    pid = ids(c, rows)
    pos = {(pid[s], y, t): p for s, y, t, p, *_ in rows if s in pid and p.strip()}
    nums, seen = collections.defaultdict(list), set()
    page = re.sub(r"<[^>]+>", " ", data.bref("friv/numbers.fcgi?number=41", 30 * 86400)).split("Select number:")[1]
    known = re.match(r"(?:\s*\d{1,2}\b(?!\d*-))+", re.split(r"then\s+select", page)[0])[0].split()
    for n in known:
        for slug, r, tr in table(f"friv/numbers.fcgi?number={n}", "numbers", 7 * 86400):
            if slug not in pid:
                seen.add(slug)
                continue
            cell = re.search(r'data-stat="teams"[^>]*>(.*?)</td>', tr, re.S)[1]
            for name, years in re.findall(r"([^()]+?)\s*\(((?:[^()]|\n)*)\)", cell):
                t = team(plain(name).lstrip(", "))
                for y in map(int, re.findall(r"year=(\d{4})", years)):
                    tt = 30 if t == 3 and y <= 2002 else t
                    if n not in nums[pid[slug], y, tt]:
                        nums[pid[slug], y, tt].append(n)
    # this season is written down game by game as it happens, so a change gets its exact day
    f = DIR / "worn.parquet"
    now = c.execute(f"select game_id,athlete_id,team_id,game_date,athlete_jersey,current_date from read_parquet('{data.download('espn_nba_player_boxscores', 'player_box', cur, 1800)}') where minutes>0 and athlete_jersey<>'' and team_id<=30").fetchall()
    old = {(r[0], r[1]): r for r in (duckdb.sql(f"select * from read_parquet('{f}')").fetchall() if f.exists() else [])}
    for r in now:
        old.setdefault((r[0], r[1]), r)
    save(f, ["gid", "pid", "tid", "d", "num", "seen"], [pa.int64(), pa.int64(), pa.int32(), pa.date32(), pa.string(), pa.date32()], sorted(old.values()))
    for _, p, t, d, n, day in sorted(old.values(), key=lambda r: r[3]):  # what was written down months later may already be the new number
        k = nums[p, cur, t]
        if n not in k and (not k or (day - d).days <= 2):
            k.append(n)
    out = [(p, s, t, n, nums.get((p, s, t)) or None, pos.get((p, s, t)) or None, d0, d1) for p, s, t, n, d0, d1 in c.execute("select pid,s,tid,n,d0,d1 from st order by pid,s,d0").fetchall()]
    save(DIR / "who.parquet", ["pid", "s", "tid", "n", "nums", "pos", "d0", "d1"], [pa.int64(), pa.int16(), pa.int32(), pa.string(), pa.list_(pa.string()), pa.string(), pa.date32(), pa.date32()], out)
    print("who:", len(out), "rows, without a number:", sum(1 for r in out if not r[4]), "without a position:", sum(1 for r in out if not r[5]), "unmatched on number pages:", len(seen))
    return pid


HERE = Path(__file__).parent
STATES = "Alabama|Alaska|Arizona|Arkansas|California|Colorado|Connecticut|Delaware|District of Columbia|Florida|Georgia|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|New York|North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming".split("|")
PROVINCES = "Alberta|British Columbia|Manitoba|New Brunswick|Newfoundland and Labrador|Nova Scotia|Ontario|Prince Edward Island|Quebec|Saskatchewan".split("|")
# Basketball-Reference names the arena of every game but not its city, and ESPN's cities start in 2001-02. Names used in several places (Memorial Auditorium, Sports Arena) are left out.
ARENA = {a: city for city, z in {
    "Boston": "Boston Garden|Boston Arena", "Chicago": "Chicago Stadium|International Amphitheatre|Chicago Coliseum", "Philadelphia": "The Spectrum|CoreStates Spectrum|CoreStates Center|Convention Hall|Philadelphia Arena|The Palestra", "Oakland": "Oakland-Alameda County Coliseum Arena|Oakland Civic Auditorium",
    "Portland": "Memorial Coliseum", "Atlanta": "Omni Coliseum|Georgia Dome|Alexander Memorial Coliseum|Alexander Memorial Coliseum at McDonald's Center", "Phoenix": "Arizona Veterans Memorial Coliseum", "Houston": "The Summit|Compaq Center|Hofheinz Pavilion|Astrodome|Astrohall|Sam Houston Coliseum", "Inglewood": "The Forum|Great Western Forum",
    "Denver": "McNichols Sports Arena", "Indianapolis": "Market Square Arena|Indiana State Fair Coliseum", "Dallas": "Reunion Arena|Moody Coliseum|SMU Coliseum", "Los Angeles": "Los Angeles Memorial Sports Arena|Los Angeles State College|Los Angeles Shrine Auditorium", "Richfield": "Coliseum at Richfield", "Landover": "Capital Centre|USAir Arena|US Airways Arena",
    "Seattle": "Seattle Center Coliseum|Seattle Kingdome|Hec Edmunson Pavilion|Seattle Ice Arena", "San Antonio": "HemisFair Arena", "Detroit": "Cobo Arena|Detroit Olympia|Joe Louis Arena|Memorial Building - University of Detroit", "East Rutherford": "Brendan Byrne Arena", "Milwaukee": "MECCA Arena|Milwaukee Arena|Milwaukee Auditorium",
    "New York": "Madison Square Garden (III)|69th Regiment Armory", "Salt Lake City": "Salt Palace|University of Utah", "Cincinnati": "Cincinnati Gardens|Xavier University Fieldhouse", "St. Louis": "Kiel Auditorium|St. Louis Arena|Checkerdome|Washington University Fieldhouse", "Miami": "Miami Arena", "Syracuse": "Onondaga War Memorial|State Fair Coliseum", "Pontiac": "Pontiac Silverdome",
    "Orlando": "Orlando Arena", "San Diego": "San Diego Sports Arena|Peterson Gym", "Kansas City": "Kemper Arena", "Baltimore": "Baltimore Civic Center|Baltimore Coliseum|Baltimore Arena", "Buffalo": "Buffalo Memorial Auditorium", "Minneapolis": "Minneapolis Auditorium|Hubert H. Humphrey Metrodome|Minneapolis Armory", "Vancouver": "General Motors Place|Pacific Coliseum",
    "Rochester": "Edgerton Park Arena|Rochester Community War Memorial", "Cleveland": "Cleveland Arena", "Fort Wayne": "War Memorial Coliseum|North Side High School Gym|Concordia Fieldhouse", "Piscataway": "Rutgers Athletic Center", "New Orleans": "Louisiana Superdome|Loyola Field House|Lakefront Arena", "Daly City": "Cow Palace", "Memphis": "Pyramid Arena|Mid-South Coliseum",
    "Sacramento": "ARCO Arena (I)|Sacramento High School Pavilion", "Toronto": "SkyDome|Maple Leaf Gardens", "San Francisco": "San Francisco Civic Auditorium|University of San Francisco", "Moline": "Wharton Field House", "Hartford": "Hartford Civic Center", "Omaha": "Omaha Civic Auditorium", "Tacoma": "Tacoma Dome", "Providence": "Rhode Island Auditorium|Providence Civic Center",
    "Uniondale": "Nassau Veterans Memorial Coliseum", "San Jose": "San Jose Arena|San Jose Civic Auditorium", "Anaheim": "Arrowhead Pond|Anaheim Convention Center", "St. Paul": "St. Paul Auditorium|Hamline Fieldhouse", "College Park": "Cole Field House", "Dayton": "University of Dayton Fieldhouse", "Madison": "Dane County Veteran Memorial Coliseum|University of Wisconsin Fieldhouse",
    "Las Vegas": "Thomas & Mack Center|Las Vegas Convention Center", "Camden": "Camden Convention Hall", "New Haven": "New Haven Arena", "Hershey": "Hershey Sports Arena|Hersheypark Arena", "Pittsburgh": "Pittsburgh Civic Arena", "Miami Beach": "Miami Beach Auditorium", "Evansville": "Roberts Stadium", "Yokohama": "Yokohama Arena", "Tokyo": "Tokyo Dome|Tokyo Metropolitan Gymnasium", "Saitama": "Saitama Super Arena",
    "Washington": "Washington Coliseum", "Utica": "Utica Memorial Auditorium", "Hamilton": "Copps Coliseum", "Las Cruces": "Pan American Center", "White Plains": "Westchester County Center", "Springfield": "Springfield Civic Center", "Green Bay": "Brown County Veterans Memorial Arena", "Louisville": "Freedom Hall|Kentucky State Fairgrounds", "Eugene": "McArthur Court", "Columbia": "Carolina Coliseum",
    "Lansing": "Lansing Civic Center", "Elkhart": "Elkhart Auditorium|Elkhart High School", "Johnstown": "Cambria County War Memorial Arena", "Albany": "Washington Avenue Armory", "Long Beach": "Long Beach Arena", "Hibbing": "Hibbing Memorial Building", "Waco": "Heart O' Texas Coliseum", "Auburn": "Memorial Coliseum at Auburn University", "Baton Rouge": "Pete Maravich Assembly Center|LSU Assembly Center|Riverside Centroplex",
    "Tucson": "Catalina High School Gym", "Bangor": "Bangor Municipal Auditorium", "Biloxi": "Mississippi Coast Coliseum", "Iowa City": "University of Iowa Fieldhouse", "Troy": "Hobart Arena", "Montreal": "Montreal Forum", "Hammond": "Hammond Civic Center", "Mexico City": "Palacio de los Deportes", "Fresno": "Selland Arena", "Atlantic City": "Atlantic City Convention Hall", "Worcester": "Worcester Memorial Auditorium",
    "Minot": "Minot State College Fieldhouse", "Grand Rapids": "Grand Rapids Civic Auditorium", "Winnipeg": "Winnipeg Arena", "Huntingburg": "Huntingburg High School", "Princeton": "Jadwin Gymnasium", "Grosse Pointe": "Grosse Point High School", "Trenton": "Trenton Armory", "Carbondale": "SIU Arena", "Norman": "LLoyd Noble Center", "Lima": "Lima Senior High School", "Greensboro": "Greensboro Coliseum",
    "Muncie": "Ball State University Fieldhouse", "Raleigh": "Reynolds Coliseum", "Scranton": "Scranton Catholic Youth Center", "Huron": "Huron College"}.items() for a in z.split("|")}
LAND = {"México": "Mexico", "United States": "USA", "Scotland": "United Kingdom", "England": "United Kingdom", "FYR Macedonia": "North Macedonia", "Republic of the Congo": "Congo", "Islamic Republic of Iran": "Iran", "Czechia": "Czech Republic", "DRC": "Democratic Republic of the Congo", "Macedonia": "North Macedonia"}
AWAY = {"London": "Europe/London", "Paris": "Europe/Paris", "Berlin": "Europe/Berlin", "Mexico City": "America/Mexico_City", "Tokyo": "Asia/Tokyo", "Las Vegas": "America/Los_Angeles", "Austin": "America/Chicago", "Lake Buena Vista": "America/New_York", "Tampa": "America/New_York"}  # neutral floors keep their own clock


def extra_bios():
    """Optional licensed supplement. Never fetch thousands of individual pages to fill it."""
    path = HERE / "ask_bios.csv"
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as file:
        return {r["slug"]: (r["hand"], r["born"], r["hs"]) for r in csv.DictReader(file)}


def build_bio(c, pid):
    bio = {}
    for a in "abcdefghijklmnopqrstuvwxyz":
        for slug, r, tr in table(f"players/{a}/", "players", 30 * 86400):
            if slug in pid:
                h = re.fullmatch(r"(\d+)-(\d+)", r.get("height", ""))
                b = re.search(r'data-stat="birth_date"[^>]*csk="(\d{4})(\d\d)(\d\d)"|csk="(\d{4})(\d\d)(\d\d)"[^>]*data-stat="birth_date"', tr)
                born = datetime.date(*(int(x) for x in b.groups() if x)) if b else None
                bio[slug] = dict(ht=int(h[1]) * 12 + int(h[2]) if h else None, wt=int(r["weight"]) if r.get("weight", "").isdigit() else None, born=born, college=r.get("colleges") or None, name=r.get("player", "").rstrip("*"))
    land = {(data.fold(x["firstName"] + " " + x["lastName"]), x["birthDate"]): LAND.get(x["country"], x["country"]) for x in csv.DictReader(open(espn.CACHE / "source" / "Players.csv"))} if (espn.CACHE / "source" / "Players.csv").exists() else {}
    picks, years = {}, set()
    for y in range(1947, datetime.date.today().year + 1):
        got = 0
        for slug, r, _ in table(f"draft/{'NBA' if y > 1949 else 'BAA'}_{y}.html", "stats", None if y < datetime.date.today().year else 30 * 86400):
            n = r.get("pick_overall", "")
            picks[slug] = (y, int(n) if n.isdigit() else None, r["round_num"])  # territorial picks have no number; a later draft counts, as he signed out of it
            got += 1
        if got:
            years.add(y)
    more = extra_bios()
    out = []
    for slug, b in bio.items():
        y, pk, rd = picks.get(slug, (None, None, None))
        hand, place, hs = more.get(slug) or (None, None, None)
        place = re.sub(r",? U\.S\.$", "", place or "")
        at = place.split(", ")[-1]
        state = at if at in PROVINCES or at in STATES and place.split(",")[0] not in ("Tbilisi", "Rustavi", "Sighnaghi", "Sagarejo", "Sokhumi", "Sukhumi", "Kutaisi", "Batumi") else None  # the other Georgia
        where = land.get((data.fold(b["name"]), str(b["born"]))) or ("Canada" if state in PROVINCES else "USA" if state else LAND.get(at, at)) or None
        out.append((pid[slug], b["ht"], b["wt"], b["born"], where, b["college"] or ("" if slug in more else None), y, int(rd) if str(rd or "").isdigit() else None, pk,
                    {"L": "Left", "R": "Right"}.get((hand or "")[:1]), state or ("" if at else None), place if ", " in place else None, "; ".join(re.split(r", (?=[^,]+ in [^,]+, )", hs)) if hs else "" if slug in more else None))
    first = dict(c.execute("select pid,min(s) from box group by 1").fetchall())
    out = [(*r, False if r[6] else True if first.get(r[0], 0) > 1977 or 1950 < first.get(r[0], 0) < 1968 else None) for r in out]  # unknown before the drafts on file, and for men who may have come in by the ABA's draft (Moses Malone)
    save(DIR / "bio.parquet", ["pid", "ht", "wt", "born", "country", "college", "dy", "dr", "dp", "hand", "state", "town", "hs", "undrafted"], [pa.int64(), pa.int16(), pa.int16(), pa.date32(), pa.string(), pa.string(), pa.int16(), pa.int16(), pa.int16(), pa.string(), pa.string(), pa.string(), pa.string(), pa.bool_()], out)
    print("bio:", len(out), {k: sum(1 for r in out if r[i] is not None) for i, k in enumerate(["pid", "ht", "wt", "born", "country", "college", "dy", "dr", "dp", "hand", "state", "town", "hs"])}, "draft years", len(years))


ET = ZoneInfo("America/New_York")


def clock(t, z):
    """Minutes after midnight there."""
    return (z := t.astimezone(z)).hour * 60 + z.minute if t else None


def build_games(c, cur):
    ids_ = {(d, h): (g, s) for g, s, d, h in c.execute("select gid,any_value(s),any_value(d),any_value(case when h then tid else oid end) from box group by gid").fetchall()}
    season = {g: s for g, s in ids_.values()}
    home = {g: k[1] for k, (g, _) in ids_.items()}
    long = dict(c.execute("select gid,max(t) from (select gid,tid,sum(m) t from box group by 1,2) group by 1").fetchall())
    info = {}
    for y in range(2002, cur + 1):
        try:
            f = data.download("espn_nba_schedules", "nba_schedule", y, 1800 if y == cur else None)
        except Exception as e:
            print("schedule", y, e, file=sys.stderr)
            continue
        for g, d, a, city, per, ok in duckdb.sql(f"select game_id::bigint,start_date,attendance,venue_address_city,status_period,time_valid from read_parquet('{f}')").fetchall():
            if g in season:
                t = datetime.datetime.fromisoformat(d.replace("Z", "+00:00")) if ok and d else None
                info[g] = [int(per) - 4 if per and per >= 4 else None, clock(t, ZoneInfo(AWAY[city]) if city in AWAY else zone(home[g], season[g])), int(a) if a else None, None, city, clock(t, ET)]
    for f in sorted((DIR / "br").glob("NBA_*_games*.html.gz")):
        import gzip
        h = gzip.decompress(f.read_bytes()).decode()
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", h[h.find('id="schedule"'):], re.S):
            k = re.search(r'csk="(\d{4})(\d\d)(\d\d)0([A-Z]{3})"', tr)
            t = data.FRANCHISE.get(k[4]) if k else None
            if not t:
                continue
            d = datetime.date(int(k[1]), int(k[2]), int(k[3]))
            s = d.year + (d.month >= 9)
            t = 30 if t == 3 and s <= 2002 else t
            g = next((ids_[d + datetime.timedelta(z), t][0] for z in (0, 1, -1) if (d + datetime.timedelta(z), t) in ids_), None)
            if not g:
                continue
            r = {a: plain(b) for a, b in re.findall(r'data-stat="([^"]+)"[^>]*>(.*?)</t[hd]>', tr, re.S)}
            x = info.setdefault(g, [None] * 6)
            o = re.fullmatch(r"(\d*)OT", r.get("overtimes", ""))
            if r.get("home_pts"):
                x[0] = int(o[1] or 1) if o else 0
            w = re.fullmatch(r"(\d+):(\d\d)([ap])", r.get("game_start_time", ""))
            if w and x[1] is None:
                at = datetime.datetime(d.year, d.month, d.day, int(w[1]) % 12 + 12 * (w[3] == "p"), int(w[2]), tzinfo=ET)
                x[1], x[5] = clock(at, zone(t, s)), clock(at, ET)
            a = r.get("attendance", "").replace(",", "")
            x[2], x[3] = int(a) if a.isdigit() and int(a) else x[2], r.get("arena_name") or x[3]
    for g in season:  # five players for 48 minutes, and 25 minutes more for each overtime
        x = info.setdefault(g, [None] * 6)
        m = long.get(g) or 0
        if x[0] is None and m >= 235:
            x[0] = max(0, round((m - 240) / 25))
        if x[1] is not None and x[1] < 660 and x[4] not in ("London", "Paris", "Berlin", "Tokyo"):
            x[1] = x[5] = None  # the source has some West Coast matinees from 2002 to 2008 at 9 in the morning
    at = collections.defaultdict(collections.Counter)
    for x in info.values():
        if x[3] and x[4]:
            at[x[3]][x[4]] += 1
    for x in info.values():  # an arena stays in one city; ESPN has about 50 games of November 2010 in the wrong one
        if at.get(x[3]):
            x[4] = at[x[3]].most_common(1)[0][0]
    for g, x in info.items():
        x[4] = x[4] or ARENA.get(x[3]) or (x[3] == "Municipal Auditorium" and {23: "Kansas City", 26: "New Orleans"}.get(home.get(g))) or None
    save(DIR / "gameinfo.parquet", ["gid", "ot", "tip", "att", "arena", "city", "et"], [pa.int64(), pa.int8(), pa.int16(), pa.int32(), pa.string(), pa.string(), pa.int16()], [(g, *x) for g, x in info.items() if g in season])
    print("games:", len(season), {k: sum(1 for g in season if info[g][i] is not None) for i, k in enumerate(["ot", "tip", "att", "arena", "city", "et"])})


def log_rosters(cur):
    """Number, position, height and weight as ESPN lists them, a new line only when one of them changes. This is how later changes get a date."""
    f, today = DIR / "roster_log.parquet", datetime.date.today()
    rows = duckdb.sql(f"select * from read_parquet('{f}') order by d").fetchall() if f.exists() else []
    last = {r[1]: r[2:] for r in rows}
    for t in range(1, 31):
        try:
            r = espn.get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{t}/roster")
        except Exception as e:
            print("roster", t, e, file=sys.stderr)
            continue
        for a in r.get("athletes", []):
            v = (t, a.get("jersey"), (a.get("position") or {}).get("abbreviation"), int(a["height"]) if a.get("height") else None, int(a["weight"]) if a.get("weight") else None)
            if last.get(int(a["id"])) != v:
                rows.append((today, int(a["id"]), *v))
    save(f, ["d", "pid", "tid", "num", "pos", "ht", "wt"], [pa.date32(), pa.int64(), pa.int32(), pa.string(), pa.string(), pa.int16(), pa.int16()], rows)
    print("roster log:", len(rows))


def save(f, names, types, rows):
    tmp = f.with_suffix(".tmp")
    pq.write_table(pa.table([pa.array([r[i] for r in rows], t) for i, t in enumerate(types)], names=names), tmp, compression="zstd")
    tmp.replace(f)


def build():
    cur, c = espn.current_season(), duckdb.connect()
    stints(c)
    pid = build_who(c, cur)
    build_bio(c, pid)
    build_games(c, cur)
    log_rosters(cur)


if __name__ == "__main__":
    build()
