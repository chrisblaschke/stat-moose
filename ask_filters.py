"""Facts about a player or a game that pick games: number, position, height, college, draft, weekday, overtime, arena and so on.
One table drives everything: how a value is checked, its SQL, its chip and its words. ask.where() joins the SQL of all of them with AND, so any mix works.
Every test is true, false or unknown (NULL). Unknown never counts, and ask.left_out() says how many that were."""
import datetime, difflib, re
from ask_data import fold
from ask_parse import Unsure

PLAYER = ("posn", "hand", "num", "conf", "ht", "wt", "born", "college", "country", "state", "town", "hs", "undrafted", "dy", "dr", "dp")
WORN = {"posn", "num", "conf"}  # true for one season with one team; the rest of PLAYER is one published value per player
GAME = ("dow", "mday", "bday", "ot", "tip", "et", "att", "arena", "city", "any", "not")
KEYS = (*PLAYER, *GAME)
NAMED = {"college": ", ", "hs": "; ", "country": None, "state": None, "town": None, "arena": None, "city": None}  # and what goes between two of them
COLUMN = {"posn": "lp", "num": "nums", "conf": "tid", "bday": "born", "dow": "d", "mday": "d"}  # where the name of the fact isn't its column
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
SPOTS = {"guard": ("PG", "SG", "G"), "forward": ("SF", "PF", "F"), "center": ("C",), "PG": ("PG",), "SG": ("SG",), "SF": ("SF",), "PF": ("PF",), "C": ("C",)}
SPOT = {"PG": "point guard", "SG": "shooting guard", "SF": "small forward", "PF": "power forward", "C": "center"}
RANGE = {"ht": 99, "wt": 500, "dy": 2100, "dr": 30, "dp": 400, "ot": 9, "att": 200000}
NAME = {"hand": "shooting hand", "conf": "conference", "state": "home state", "town": "birthplace", "hs": "high school", "et": "start time", "any": "fact for either one", "not": "fact to leave out", "posn": "position", "num": "jersey number", "ht": "height", "wt": "weight", "born": "birth date", "college": "college", "country": "country", "undrafted": "draft details", "dy": "draft details", "dr": "draft details", "dp": "draft details", "dow": "weekday", "mday": "day of the month", "bday": "birth date", "ot": "overtime count", "tip": "start time", "att": "attendance", "arena": "arena", "city": "city"}
HEAD = {"hand": "Hand", "conf": "Conf", "state": "Born in", "town": "Born in", "hs": "High school", "posn": "Pos", "num": "No.", "ht": "Height", "wt": "Weight", "born": "Born", "college": "College", "country": "Country", "dy": "Draft", "dr": "Round", "dp": "Pick"}
ALIAS = {"country": {**dict.fromkeys(("united states", "us", "america", "united states of america"), "usa"), **dict.fromkeys(("england", "great britain", "uk", "britain"), "united kingdom"), **dict.fromkeys(("congo", "dr congo", "drc"), "democratic republic congo"), "bosnia": "bosnia and herzegovina", "virgin islands": "us virgin islands", "cape verde": "cabo verde", "czechia": "czech republic"},
         "college": {"north carolina": "unc", "connecticut": "uconn", "southern california": "usc", "southern cal": "usc", "louisiana state": "lsu", "north carolina state": "nc state", "brigham young": "byu", "nevada las vegas": "unlv", "texas christian": "tcu", "southern methodist": "smu", "virginia commonwealth": "vcu", "alabama birmingham": "uab", "massachusetts": "umass", "mississippi": "ole miss", "pennsylvania": "penn", "pittsburgh": "pitt", "cal": "california", "utep": "texas el paso", "texas western": "texas el paso", "miami": "miami fl", "miami florida": "miami fl", "miami ohio": "miami university", "miami oh": "miami university", "howard": "howard university", "long beach state": "cal state long beach", "charlotte": "unc charlotte", "new york university": "nyu", "loyola": "loyola chicago", "seattle": "seattle university", "ucsb": "uc santa barbara"}}  # as asked: as filed
lit = lambda xs: "[" + ",".join("'" + str(x).replace("'", "''") + "'" for x in xs) + "]"
ordinal = lambda n: f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
either = lambda x: x[0] if len(x) == 1 else ", ".join(x[:-1]) + " or " + x[-1]


METRO = {"los angeles": ["Los Angeles", "Inglewood"], "new york": ["New York", "Brooklyn"], "detroit": ["Detroit", "Pontiac"], "cleveland": ["Cleveland", "Richfield"], "washington": ["Washington", "Landover"], "san francisco": ["San Francisco", "Daly City"]}
OTHER = ("seasons", "dates", "months", "xmas", "team", "home", "start", "win", "margin", "mins", "rest", "opp")  # settings of ask.py that a part of an "or" or "except" can have besides these facts
WORDS = None  # ask.py puts its own function here: a part of an "or" in words


def setting(k, v):
    """SQL for a setting that isn't a fact from the tables here."""
    if k == "opp":
        return f"oconf='{v}'" if v in ("east", "west") else f"oid in ({','.join(map(str, v))})"
    if k == "dates":
        return "(" + " and ".join(f"d{op}'{x}'" for op, x in zip((">=", "<="), v) if x) + ")"
    if k in ("seasons", "margin", "mins", "rest"):
        return f"{ {'seasons': 's', 'margin': 'abs(sc-osc)', 'mins': 'm'}.get(k, k)} between {v[0]} and {v[1]}"
    return {"months": lambda: f"month(d) in ({','.join(map(str, v))})", "xmas": lambda: "(month(d)=12 and day(d)=25)", "team": lambda: f"tid={v}", "home": lambda: "h" if v else "not h", "win": lambda: "win" if v else "not win", "start": lambda: ("st" if v else "not st") + " and s>=1994"}[k]()


def part(a):
    """SQL for one part of an "or"."""
    return "(" + " and ".join([*(test(k, a[k]) for k in used(a)), *(setting(k, a[k]) for k in OTHER if a.get(k) not in (None, []))]) + ")"


def used(q, among=KEYS):
    return [k for k in among if q.get(k) not in (None, [], "")]


def clean(k, v, known):
    """The value as the SQL wants it, or a plain refusal. known: {college, country, arena, city...: every name in the data}."""
    bad = Unsure(f"I couldn’t read that {NAME[k]}.", [NAME[k]])
    if k in ("undrafted", "bday"):
        if v not in (0, 1):
            raise bad
        return v
    v = v if isinstance(v, list) else [v]
    if k in ("hand", "conf"):
        ok = ("Left", "Right") if k == "hand" else ("east", "west")
        v = [next((z for z in ok if str(x).lower()[:4] == z.lower()[:4]), None) for x in v]
        if len(set(v)) != 1 or not v[0]:
            raise bad
        return v[:1]
    if k in ("tip", "et"):  # an hour, 19, or "19:30"
        def at(x, end):
            m = re.fullmatch(r"(\d{1,2})(?::([0-5]\d))?", str(x))
            if isinstance(x, bool) or not m or int(m[1]) > 23:
                raise bad
            return f"{int(m[1]):02}:{m[2] or ('59' if end else '00')}"
        if len(v) != 2:
            raise bad
        a, b = at(0 if v[0] is None else v[0], 0), at(23 if v[1] is None else v[1], 1)
        if a > b:
            raise bad
        return [a, b]
    if k in RANGE:
        if len(v) != 2 or not all(x is None or isinstance(x, int) and not isinstance(x, bool) for x in v):
            raise bad
        a, b = max(0, v[0] or 0), min(RANGE[k], RANGE[k] if v[1] is None else v[1])
        if a > b:
            raise bad
        return [a, b]
    if not 1 <= len(v) <= 80:
        raise bad
    if k in ("dow", "mday"):
        if not all(isinstance(x, int) and 1 <= x <= (7 if k == "dow" else 31) for x in v):
            raise bad
        return sorted(set(v))
    if k == "born":
        try:
            if len(v) != 2 or not any(v):
                raise ValueError
            return [x and datetime.date.fromisoformat(x).isoformat() for x in v]
        except (ValueError, TypeError):
            raise bad
    v = [str(x).strip()[:60] for x in v if str(x).strip()]
    if k == "num":
        v = [re.sub(r"\s*[-–]\s*", "-", x.lstrip("#")) for x in v]
        if not v or not all(re.fullmatch(r"\d{1,2}(-\d{1,2})?", x) and ("-" not in x or int(x.split("-")[0]) <= int(x.split("-")[1])) for x in v):
            raise Unsure("Jersey numbers go from 00 and 0 to 99.", ["jersey number"])
        return list(dict.fromkeys(v))
    if k == "posn":
        v = [x.upper() if x.upper() in SPOTS else x.lower().rstrip("s") for x in v]
        if not v or not all(x in SPOTS for x in v):
            raise Unsure("Positions are guard, forward, center, or PG, SG, SF, PF and C.", ["position"])
        return list(dict.fromkeys(v))
    if k == "college" and [x.lower() for x in v] in (["none"], ["not none"]):
        return [v[0].lower()]
    out = []
    for x in v:
        no, name = ("not ", x[4:]) if x.lower().startswith("not ") else ("", x)
        try:
            out += [no + z for z in find(k, name, known[k])]
        except Unsure:
            if len(v) < 6 or no:  # in a long list ("European") a country nobody came from doesn't matter
                raise
    if len({z.startswith("not ") for z in out}) != 1:
        raise bad
    return list(dict.fromkeys(out))


def find(k, name, names):
    if not names:
        raise Unsure(f"I don’t have the {NAME[k]} on file yet.", [NAME[k]])
    if k == "city" and fold(name) in METRO:
        return [z for z in METRO[fold(name)] if z in names]
    cut = (lambda x: x.split(" in ")[0]) if k == "hs" else (lambda x: x.split(", ")[0]) if k == "town" and ", " not in name else str  # "Oak Hill Academy in Mouth of Wilson, Virginia"
    words = lambda x: re.sub(r"[^a-z0-9&]+", " ", fold(cut(x)).replace("'", "").replace(".", "")).strip()
    short = lambda x: " ".join(w for w in words(x).split() if w not in ("university", "college", "of", "the", "at", *(("high", "school", "hs", "academy", "prep") if k == "hs" else ())))
    f = ALIAS.get(k, {}).get(short(name), words(name))
    for how in (words, short):  # the full name first: Boston College and Boston University are two schools
        if hit := [n for n in names if how(n) == how(f)]:
            if k != "hs" or len(hit) == 1:
                return hit
            if " in " in name and (one := [n for n in hit if fold(name.split(" in ")[1]).split(",")[0] in fold(n)]):
                return one[:1]
            raise Unsure(f"There is more than one high school called {name}: {either(hit[:4])}. Add the town.", [name])
    f = short(f)
    hit = [n for n in names if f and re.search(rf"\b{re.escape(f)}\b", short(n))]
    if len(hit) == 1 or hit and k == "arena":
        return hit
    near = hit[:4] or difflib.get_close_matches(name, list(names), 3, .7)
    raise Unsure(f"I have no {NAME[k]} called {name} in the records." + (f" Did you mean {either(near)}?" if near else ""), [name])


def numbers(v):
    """Every number meant, as worn. 00 is its own number, never part of a range."""
    return [n for x in v for n in (map(str, range(int(x.split("-")[0]), int(x.split("-")[1]) + 1)) if "-" in x else [x])]


def test(k, v):
    """SQL that is true, false or NULL when the fact isn't known."""
    if k == "num":  # two numbers in one season and only one of them asked about: nobody knows which games, so NULL
        n = lit(numbers(v))
        return f"(case when list_has_all({n},nums) then true when not list_has_any(nums,{n}) then false end)"
    if k == "posn":
        return f"list_has_any(string_split(lp,'-'),{lit(sorted({z for x in v for z in SPOTS[x]}))})"
    if k == "undrafted":
        return "undrafted" if v else "not undrafted"
    if k == "any":
        return "(" + " or ".join(map(part, v)) + ")"
    if k == "not":  # a part that isn't known can't be left out
        return "(" + " and ".join(f"not {part(a)}" for a in v) + ")"
    if k in ("hand", "conf"):
        return f"{k}='{v[0]}'"
    if k in ("tip", "et"):
        a, b = (int(x[:2]) * 60 + int(x[3:]) for x in v)
        return f"({k} between {a} and {b})"
    if k in ("dy", "dr", "dp"):
        return f"(case when undrafted then false else {k} between {v[0]} and {v[1]} end)"
    if k in RANGE:
        return f"({k} between {v[0]} and {v[1]})"
    if k == "born":
        return "(" + " and ".join(f"born{op}'{d}'" for op, d in zip((">=", "<="), v) if d) + ")"
    if k == "dow":
        return f"isodow(d) in ({','.join(map(str, v))})"
    if k == "mday":
        return f"day(d) in ({','.join(map(str, v))})"
    if k == "bday":
        return ("" if v else "not ") + "(month(d)=month(born) and day(d)=day(born))"
    if k == "college" and v[0] in ("none", "not none"):
        return f"college{'=' if v[0] == 'none' else '<>'}''"
    no = v[0].startswith("not ")
    names = lit(x[4:] if no else x for x in v)
    return f"{'not ' if no else ''}" + (f"list_has_any(string_split({k},'{NAMED[k]}'),{names})" if NAMED[k] else f"list_contains({names},{k})")


def sql(q, among=KEYS):
    t = [test(k, q[k]) for k in used(q, among)]
    return [f"({' and '.join(t)}) is null"] if t and q.get("_unknown") else t


def feet(n):
    return f"{n // 12}'{n % 12}\""


def span(v, top, show, up, down):
    a, b = v
    return show(a) if a == b else f"{show(a)} {up}" if b >= top else f"{show(b)} {down}" if not a else f"{show(a)} to {show(b)}"


def clock(x):
    h, m = int(x[:2]), x[3:]
    return "midnight" if x == "00:00" else "noon" if x == "12:00" else f"{h % 12 or 12}{'' if m == '00' else ':' + m} {'a.m.' if h < 12 else 'p.m.'}"


def times(v, et):
    """A range of start times in words. 19:01 on is "after 7 p.m."."""
    a, b = v
    move = lambda x, by: f"{(z := int(x[:2]) * 60 + int(x[3:]) + by) // 60 % 24:02}:{z % 60:02}"
    late, zone = a[3:] == "01", " Eastern" if et else ""
    lo = clock(move(a, -1) if late else a)
    if a == b:
        return f"at {lo}{zone}"
    if a == "00:00":
        return f"before {clock(move(b, 1))}{zone}" if b[3:] in ("59", "29") else f"by {clock(b)}{zone}"
    if b == "23:59":
        return f"after {lo}{zone}" if late else f"at {lo}{zone} or later"
    return f"{'after' if late else 'from'} {lo} {'and before' if late else 'to'} {clock(move(b, 1) if b[3:] in ('59', '29') else b)}{zone}"


def nums_text(v):
    return either([x.replace("-", "–") for x in v])


def days_text(v):
    return {(6, 7): "weekends", (1, 2, 3, 4, 5): "weekdays"}.get(tuple(v)) or " and ".join(filter(None, [", ".join(DAYS[x - 1] + "s" for x in v[:-1]), DAYS[v[-1] - 1] + "s"]))


def spots_text(v, one=False):
    s = [SPOT.get(x, x) for x in v]
    return "a " + either(s) if one else " and ".join(x + "s" for x in s)


def phrase(k, v, named):
    """(chip, words in a sentence). named: about a named player rather than the league."""
    if k in ("any", "not"):
        ps = [WORDS(a) for a in v]
        all_ = all(set(a) <= {*PLAYER} for a in v)  # facts about the men themselves
        if k == "any":
            t = " or ".join(ps)
            return "Either " + t, ("" if named or not all_ else "among players ") + t
        t = "except " + ("players " if all_ and not named else "") + " or ".join(ps)
        return t[0].upper() + t[1:], t
    if k == "hand":
        return v[0] + "-handed", "shooting " + v[0].lower() + "-handed" if named else f"who shoot {v[0].lower()}-handed"
    if k == "conf":
        return v[0].title(), f"on {'an Eastern' if v[0] == 'east' else 'a Western'} Conference team"
    if k == "posn":
        t = spots_text(v)
        return t[0].upper() + t[1:], f"listed as {spots_text(v, True)}" if named else f"among {t}"
    if k == "num":
        t = nums_text(v)
        return "No. " + t, f"wearing {'number ' if len(v) == 1 and '-' not in v[0] else ''}{t}"
    if k == "ht":
        t = span(v, 99, feet, "or taller", "or shorter")
        return t, t
    if k == "wt":
        t = span(v, 500, lambda n: f"{n} lbs", "or more", "or less")
        return t, "weighing " + t.replace(" lbs to", " to")
    if k == "born":
        a, b = (x and datetime.date.fromisoformat(x) for x in v)
        d = lambda x: f"{x:%b} {x.day}, {x.year}"
        t = f"in {a.year}" if a and b and str(a)[5:] == "01-01" and str(b) == f"{a.year}-12-31" else f"from {d(a)} to {d(b)}" if a and b else f"since {d(a)}" if a else f"up to {d(b)}"
        return "Born " + t, "born " + t
    if k == "college" and v[0] in ("none", "not none"):
        return ("No college", "who didn’t go to college") if v[0] == "none" else ("Went to college", "who went to college")
    if k in NAMED:
        no = v[0].startswith("not ")
        bare = [re.sub(r" \([IVX]+\)$", "", x.removeprefix("not ")) for x in v]
        t = either(list(dict.fromkeys(("the " if x.startswith("U") and x != "Ukraine" and x != "Uruguay" else "") * (k == "country") + x.replace("USA", "US") for x in bare)))
        t = t if len(v) < 5 else f"{v[0].removeprefix('not ')} and {len(v) - 1} more"
        w = {"college": "who didn’t go to " if no else "who went to ", "hs": "who didn’t go to " if no else "who went to ", **dict.fromkeys(("state", "town"), "not born in " if no else "born in "), "country": "from outside " if no else "from ", "arena": "not at " if no else "at ", "city": "outside " if no else "in "}[k]
        return ("Not " if no else "") + t.removeprefix("the "), w + t
    if k == "undrafted":
        return ("Undrafted", "who went undrafted") if v else ("Drafted", "who were drafted")
    if k == "dy":
        t = span(v, 2100, str, "or later", "or earlier")
        return "Draft " + t, "drafted in " + t
    if k == "dr":
        t = span(v, 30, str, "or later", "or earlier")
        return "Round " + t, "picked in round " + t
    if k == "dp":
        t = "in the top " + str(v[1]) if v[0] <= 1 < v[1] else span(v, 400, ordinal, "or later", "or earlier") + (" overall" if v[0] == v[1] else "")
        return "Picked " + t, "picked " + t
    if k == "dow":
        t = days_text(v)
        return t[0].upper() + t[1:], "on " + t
    if k == "mday":
        t = "the " + (f"{ordinal(v[0])} to the {ordinal(v[-1])}" if len(v) > 2 and v[-1] - v[0] == len(v) - 1 else either([ordinal(x) for x in v]))
        return "On " + t, f"on {t} of the month"
    if k == "bday":
        return ("On a birthday", f"on {'his' if named else 'their'} birthday") if v else ("Not on a birthday", "on other days than a birthday")
    if k == "ot":
        t = "games without overtime" if v[1] == 0 else "overtime games" if v == [1, 9] else {1: "single", 2: "double", 3: "triple", 4: "quadruple"}.get(v[0], f"{v[0]}x") + "-overtime games" if v[0] == v[1] else "games with " + span(v, 9, str, "or more", "or fewer") + " overtimes"
        return t[0].upper() + t[1:], "in " + t
    if k in ("tip", "et"):
        t = times(v, k == "et")
        return "Start " + t, "in games starting " + t
    t = span(v, 200000, lambda n: f"{n:,}", "or more", "or fewer")
    return t + " fans", f"with {t} fans in the building"


def parts(q, named):
    """(key, chip, words) for ask.parts(). The first fact about players starts with "among"."""
    out = [(k, *phrase(k, q[k], named)) for k in used(q) if not (k == "undrafted" and not q[k] and used(q, ("dy", "dr", "dp")))]  # a pick was drafted
    if not named and out and out[0][0] in PLAYER and out[0][0] != "posn":
        k, chip, t = out[0]
        out[0] = (k, chip, "among players " + t)
    if len(out) > 1 and out[0][0] in PLAYER:
        out = [(k, chip, t.replace("among players ", "") if i else t) for i, (k, chip, t) in enumerate(out)]
    return out


def notes(q):
    out = []
    if q.get("posn"):
        out.append(f"Position is the one he was listed at that season with that team. A mix counts for each part, so an SF-PF is a forward{', a small forward and a power forward' if set(q['posn']) & {'SF', 'PF'} else ''}.")
    if q.get("num"):
        out.append("The number is the one he wore that season for that team." + (" 00 and 0 are different numbers." if {"0", "00"} & set(numbers(q["num"])) else ""))
    if q.get("ht") or q.get("wt"):
        out.append(f"{'Height and weight are' if q.get('ht') and q.get('wt') else 'Height is' if q.get('ht') else 'Weight is'} one published figure per player, not what he measured that season.")
    if q.get("tip"):
        out.append("Start times are local to the arena. Add “Eastern” for Eastern time.")
    if q.get("hand"):
        out.append("The hand is the one Basketball-Reference lists him as shooting with.")
    if q.get("conf"):
        out.append("The conference is the one his team was in that season. The two began in 1970-71.")
    if (q.get("college") or [""])[0] in ("none", "not none"):
        out.append("No college means Basketball-Reference lists none.")
    if q.get("country"):
        out.append("Country is the one listed for the player, usually where he was born.")
    return out


def choices(q, k):
    """Ready-made changes for a chip."""
    o = {"dow": [("Weekends", [6, 7]), *((d + "s", [i + 1]) for i, d in enumerate(DAYS)), ("Weekdays", [1, 2, 3, 4, 5])], "posn": [("Guards", ["guard"]), ("Forwards", ["forward"]), ("Centers", ["center"]), *((SPOT[x].capitalize() + "s", [x]) for x in ("PG", "SG", "SF", "PF"))],
         "ht": [("7'0\" or taller", [84, 99]), ("6'10\" or taller", [82, 99]), ("6'6\" to 6'9\"", [78, 81]), ("6'3\" or shorter", [0, 75]), ("6'0\" or shorter", [0, 72])], "wt": [("250 lbs or more", [250, 500]), ("200 lbs or less", [0, 200])], "dr": [("Round 1", [1, 1]), ("Round 2", [2, 2])],
         "dp": [("First overall", [1, 1]), ("Top 3", [1, 3]), ("Top 14", [1, 14]), ("Later than 30th", [31, 400])], "ot": [("Any overtime", [1, 9]), ("Double overtime or longer", [2, 9]), ("No overtime", [0, 0])], "hand": [("Left-handed", ["Left"]), ("Right-handed", ["Right"])], "conf": [("East", ["east"]), ("West", ["west"])], "et": [("Before 5 p.m. Eastern", ["00:00", "16:59"]), ("10 p.m. Eastern or later", ["22:00", "23:59"])],
         "tip": [("Before 5 p.m.", ["00:00", "16:59"]), ("7 p.m. or later", [19, 23]), ("9 p.m. or later", [21, 23])],
         "att": [("20,000 or more", [20000, 200000]), ("Under 10,000", [0, 9999])], "undrafted": [("Drafted", 0), ("Undrafted", 1)], "dy": [(f"Draft {y}", [y, y]) for y in range(q["dy"][0] - 2, q["dy"][0] + 3)] if q.get("dy") else []}.get(k, [])
    return [(t, v) for t, v in o if v != q.get(k)]
