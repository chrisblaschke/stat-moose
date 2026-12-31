"""Does the question box understand people? Runs ask_questions.txt and compares every structured query with the expected one, strictly:
any missing, wrong or extra setting is a miss. Then checks answers against published numbers.   uv run python ask_check.py
NBA_ONLY=1 leaves the other-sports hook out, to tell a wrong NBA answer from a question that was handed to another sport."""
import ast, os, sys, time
import ask
from ask_parse import ENGLISH
from ask_data import fold
if os.environ.get("NBA_ONLY"):
    ask.ask_sports = None

FREE = {"assumed", "limit", "bare", "pair", "guess", "text"}  # not part of the meaning, unless the expectation names them
PLAIN = {"agg": "avg", "career": 1, "now": 0, "ty": 2, "order": "last", "smetric": None, "basis": "game", "pre": 1}


def expected(line):
    q = ast.literal_eval("{" + line + "}")
    N = ask.S.names
    pid = lambda n: N.nick.get(fold(n)) or N.rank(N.full[fold(n)], fold(n))[0][0]
    for k in ("players",):
        q[k] = [pid(n) for n in q.pop("p", [])]
    for k in ("wi", "wo", "rankof", "mates"):
        if k in q:
            q[k] = pid(q[k])
    q["metrics"] = q.pop("m", [])
    if q.pop("sport", "") == "nba":
        q |= {"kind": "live"} | ({"team": next(t for t in ask.TEAM if ask.TEAM[t] in q["team"])} if "team" in q else {})
    q["conds"] = [{"k": k, "op": op, "v": v} for k, op, v in q.pop("c", [])]
    return q


def same(want, got):
    miss = []
    for k in {*want, *got} - {"assumed"}:
        if k in FREE and k not in want:
            continue
        a, b = want.get(k), got.get(k)
        if k == "kind" and a is None:  # the shared sport set names only the sport for some questions
            continue
        if a is None and k in PLAIN and (b == PLAIN[k] or k == "ty" and "ty" in got.get("assumed", []) or k == "now" and not b):
            continue
        if a is None and k == "seasons" and "seasons" in got.get("assumed", []):
            continue
        if k == "agg" and {a, b} == {None, "avg"} or a is None and b in (None, [], {}):
            continue
        if k == "conds":
            f = lambda cs: sorted((c["k"], c["op"], c["v"]) for c in cs or [])
            a, b = f(a), f(b)
        if a != b:
            miss.append(f"{k}: wanted {a}, got {b}")
    return miss


def questions(show=True, path="ask_questions.txt"):
    ok = n = 0
    slow, prev = [], None
    for line in open(path):
        line = line.rstrip()
        if not line or line.startswith("#") or '"sport":' in line and '"nba"' not in line and not (ask.ask_sports and ask.ask_route.OPEN):
            continue
        text, want = (x.strip() for x in line.split(" => "))
        n += 1
        r = ask.guarded(text=text.lstrip("> "), prev=prev if text.startswith(">") else None)
        slow.append((r.get("ms", 0), text))
        if want.startswith("NO"):
            word = want[2:].strip()
            miss = [] if not r["ok"] and (not word or word in r["sentence"].lower() or word in " ".join(s["t"].lower() for s in r["suggestions"])) else [f"should have refused ({word}), said: {r['sentence']}"]
        else:
            miss = same(expected(want), r["query"]) if r["ok"] else ["refused: " + r["sentence"]]
        prev = r.get("query") or prev
        ok += not miss
        if miss and show:
            print("MISS", text, "\n    ", "\n     ".join(miss))
    slow.sort(reverse=True)
    print(f"\nQuestions understood: {ok} of {n} ({ok / n:.1%}). Median {slow[n // 2][0]} ms, slowest {slow[0][0]} ms ({slow[0][1]}).")
    return ok == n


SWAPS = [("kobe", "kareem", "{} or {} more 20 point games without garbage time"), ("kobe", "michael jordan", "{} vs {} before january 2010 without garbage time"), ("kobe", "michael jordan", "{} vs {} career fourth quarter points"),
         ("shaq", "tim duncan", "{} vs {} career clutch points"), ("kevin garnett", "tim duncan", "{} vs {} usage rate career"), ("shaq", "kevin garnett", "{} vs {} career as a starter"), ("lebron", "luka", "{} vs {} without garbage time"),
         ("kobe", "luka", "{} vs {} career without garbage time"), ("kobe", "tim duncan", "{} or {} more 30 point games"), ("larry bird", "magic johnson", "{} vs {} career"), ("lebron", "kobe", "{} vs {} head to head"), ("michael jordan", "lebron", "{} vs {} first 100 games per 36"),
         ("kobe", "lebron", "{} vs {} from 2018 to 2020"), ("kobe", "shaq", "{} vs {} head to head fourth quarter")]


def swapped():
    """Naming two players the other way round must not change the answer, or what is offered instead."""
    n = 0
    for a, b, t in SWAPS:
        seen = []
        for z in ((a, b), (b, a)):
            r = ask.guarded(text=t.format(*z))
            offers = [{k: sorted(v, key=str) if k == "each" else v for k, v in s["q"].items() if k != "players"} for s in r.get("suggestions", []) if s.get("q")]
            v = r.get("value")
            seen.append((r["ok"], "error" in r, r.get("n"), v if isinstance(v, dict) else None, offers))
        n += seen[0] == seen[1] and not seen[0][1]
        if seen[0] != seen[1] or seen[0][1]:
            print("ORDER", t.format(a, b), *seen, sep="\n     ")
    print(f"Same answer with the names swapped: {n} of {len(SWAPS)}")
    return n == len(SWAPS)


def everyday(path="ask_everyday.txt"):
    """Weather, news, prices, recipes, other people: none of it may be answered with a player or a team."""
    qs = [q.strip() for q in open(path) if q.strip()]
    bad = [(q, r["sentence"]) for q in qs if (r := ask.guarded(text=q))["ok"] or "error" in r]
    for z in bad:
        print("ANSWERED", *z)
    N = ask.S.names
    named = []
    for w in ENGLISH:  # an everyday word on its own is never respelled
        p = ask.Parser(N)
        p.fixed, p.s = [], f" {w} "
        p.spell()
        named += p.fixed
    print(f"Everyday questions refused: {len(qs) - len(bad)} of {len(qs)}. Everyday words changed into something else: {len(named)} of {len(ENGLISH):,}")
    return not bad and not named


def reviewed(path="ask_reviewed.txt"):
    """Answers that were once wrong. The right words have to be in the answer now."""
    ok = n = 0
    prev = None
    n += 1
    r = ask.guarded(text="luka points", prev={"sport": "nfl", "kind": "stat", "text": "mahomes passing yards"})  # a question about another sport before this one
    ok += r["ok"] and "Luka Doncic" in r["sentence"]
    for line in open(path):
        if line.startswith("#") or not line.strip():
            continue
        text, want = (x.strip() for x in line.split(" => "))
        n += 1
        r = ask.guarded(text=text.lstrip("> "), prev=prev if text.startswith(">") else None)
        prev = r.get("query") or prev
        good = not r["ok"] and want[3:] in " | ".join([r["sentence"], *(z["t"] for z in r["suggestions"])]) if want[:3] in ("NO", "NO ") else r["ok"] and want in r["sentence"] + " ".join(r.get("notes", []))
        ok += good
        if not good:
            print("WRONG", text, "\n     wanted", want, "\n     got", r["sentence"])
    print(f"Once wrong, now right: {ok} of {n}")
    return ok == n


FACTS = [  # question, stat or None for the headline value, published number, tolerance; sources: Basketball-Reference and NBA.com
    ("michael jordan career ppg", "pts", 30.12, .005), ("michael jordan career high", None, 69, 0), ("michael jordan 1995-96 ppg", "pts", 30.4, .05), ("wilt chamberlain ppg 1961-62", "pts", 50.4, .05),
    ("stephen curry most threes in a game", None, 13, 0), ("klay thompson most threes in a game", None, 14, 0), ("kobe bryant career high", None, 81, 0), ("luka doncic career high", None, 73, 0), ("most points in a season", None, 4029, 0),
    ("russell westbrook triple doubles 2016-17", None, 42, 0), ("kobe bryant 50 point games", None, 25, 0), ("michael jordan 50 point games", None, 31, 0), ("most rebounds in a game by kevin love", None, 31, 0), ("james harden 2018-19 ppg", "pts", 36.1, .05), ("luka doncic rookie ppg", "pts", 21.2, .05),
    ("stephen curry 3 point percentage 2015-16", "f3p", .454, .0005), ("shaquille o'neal career fg%", "fgp", .582, .0005), ("steve nash career free throw percentage", "ftp", .904, .0005), ("lebron james total points 2017-18", "pts", 2251, 0), ("lebron james ppg 2023-24", "pts", 25.7, .05), ("nikola jokic true shooting 2022-23", "ts", .701, .0005),
    ("most assists in a game by john stockton", None, 28, 0), ("kareem abdul-jabbar total points", "pts", 38387, 0), ("karl malone total points", "pts", 36928, 0), ("magic johnson career apg", "ast", 11.2, .05), ("longest streak of 30 point games by james harden 2018-19", None, 32, 0), ("stephen curry threes made 2015-16", "f3", 402, 0),
    ("most rebounds per game in a season", None, 27.2, .05), ("tim duncan career games played", "gp", 1392, 0), ("dirk nowitzki playoffs ppg", "pts", 25.3, .05), ("michael jordan playoffs ppg", "pts", 33.4, .05), ("michael jordan playoff career high", None, 63, 0), ("tracy mcgrady 2002-03 ppg", "pts", 32.1, .05),
    ("isaiah thomas 4th quarter ppg 2016-17", "pts", 9.8, .05), ("4th quarter points per game leaders 2016-17", None, 10.0, .05), ("clutch points leaders 2023-24", None, 189, 0), ("kyrie irving points in game 7 of the 2016 finals", "pts", 26, 0), ("michael jordan points in game 5 of the 1997 finals", "pts", 38, 0), ("lebron james ppg in game 7s", "pts", 34.9, .05), ("most points in a game 7", None, 51, 0),
    ("stephen curry points in game 4 of the 2022 finals", "pts", 43, 0), ("magic johnson points in game 6 of the 1980 finals", "pts", 42, 0), ("jerry west ppg in the 1969 finals", "pts", 37.9, .05), ("michael jordan ppg in the 1993 finals", "pts", 41.0, .05), ("shaquille o'neal ppg in the 2000 finals", "pts", 38.0, .05),
    ("how many championships have the celtics won", None, 18, 0), ("how many championships have the warriors won", None, 7, 0), ("how many mvps does kareem have", None, 6, 0), ("how many rings does bill russell have", None, 11, 0), ("how many all star games did kobe make", None, 18, 0), ("how many all nba teams did lebron make", None, 21, 0), ("how many scoring titles does michael jordan have", None, 10, 0), ("how many assist titles does john stockton have", None, 9, 0), ("how many rebounding titles does wilt have", None, 11, 0), ("how many finals mvps does tim duncan have", None, 3, 0), ("how many dpoy does dikembe mutombo have", None, 4, 0),
]


def facts():
    bad = 0
    for text, k, want, tol in FACTS:
        r = ask.guarded(text=text)
        v = r.get("value")
        v = v.get(k) if isinstance(v, dict) else v
        if v is None or abs(v - want) > tol + 1e-9:
            bad += 1
            print("WRONG", text, "wanted", want, "got", v, "|", r["sentence"])
    print(f"Published numbers matched: {len(FACTS) - bad} of {len(FACTS)}")
    return not bad


def parity(who=((5041939, 2027), (5104157, 2026), (3945274, 2024), (1966, 2016), (3975, 2016), (6450, 2016), (6442, 2016), (3032977, 2016), (1977, 2013), (3975, 2014))):
    """The stored rows must give exactly what the comparison page works out for the same games, garbage time in and out."""
    import app, fast
    bad = n = 0
    for pid, y in who:
        got, _ = fast.pieces({(s, e): [str(pid)] for s, e, _ in app.picks_of(str(pid), "season", y, 2)})
        rows = app.player(str(pid), "season", y, 2, got, set())["games"]
        for cut in (0, 1):
            page = ask.calc([{"rows": rows, "cut": cut}])[0]["raw"]
            q = {"kind": "stat", "players": [pid], "metrics": ["bpm"], "conds": [], "seasons": [y, y], "ty": 2, "garb": cut}
            G = ask.measure(q, ask.advanced(q, ask.groups(q, [pid], "pid"), [pid], "pid"))
            mine = G[pid]["raw"]
            for k, v in page.items():
                if v is None or k in ("max", "gsd"):
                    continue
                n += 1
                if abs(v - (mine.get(k) or 0)) > (.2 if k in ("off", "onoff") else max(.02, abs(v) * .004)):  # one possession counted differently in one game moves off-court ratings by up to 0.1
                    bad += 1
                    print("DIFFERS", ask.nm(pid), y, "cut" if cut else "full", k, "page", v, "here", mine.get(k))
    print(f"Metrics equal to the comparison page: {n - bad} of {n}")
    return not bad


if __name__ == "__main__":
    ask.S.load()
    t = time.time()
    good = all([questions(path=f"ask_questions{n}.txt") for n in ("", 2, 3, 4, 5, 7, 8, 9, 10)]) & everyday() & reviewed() & swapped() & facts() & parity()
    print(f"{time.time() - t:.1f} s")
    sys.exit(not good)
