"""Optional question reader. Enable with ASK_READER=model and ASK_MODEL=provider/model.

Pi sends the question, season context, selected names and any previous query and answer
to the configured provider. The app checks the returned query and computes the answer.
"""
import contextlib, contextvars, datetime, hashlib, json, logging, os, re, sqlite3, subprocess, tempfile, threading, time
from pathlib import Path
import ask, ask_sports as other, ask_sports_feeds as feeds, sports
from ask_data import fold
from ask_parse import EAST, STAT, SUFFIX, TEAM, TEAMS, WEST, Parser, Unsure, season_label

HERE = Path(__file__).resolve().parent
FORMAT = (HERE / "ask_model.txt").read_text(encoding="utf-8")
MODEL, THINK = os.environ.get("ASK_MODEL", "").strip(), os.environ.get("ASK_THINK", "low")
VERSION = hashlib.sha256(f"{FORMAT}{MODEL}{THINK}".encode()).hexdigest()[:12]  # a changed format or model never reuses an old reading
ON = os.environ.get("ASK_READER") == "model" and bool(re.fullmatch(r"[^/\s]+/\S+", MODEL))
NO = (Unsure, feeds.Cannot)
LOCK = threading.Lock()


def ask_pi(text, timeout=25, system=FORMAT, think=THINK):
    """Use a fresh, tool-free Pi process per cache miss. Never share history between users."""
    if not ON:
        raise RuntimeError("Set ASK_READER=model and ASK_MODEL=provider/model to enable Pi.")
    flags = "--no-session --no-tools --no-extensions --no-skills --no-context-files --no-mcp --no-prompt-templates --no-themes".split()
    cmd = ["pi", "--print", *flags, "--system-prompt", system, "--model", MODEL, "--thinking", think]
    with tempfile.TemporaryDirectory() as cwd:
        try:
            result = subprocess.run(cmd, cwd=cwd, input=text, encoding="utf-8", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise TimeoutError("The question reader took too long") from None
    if result.returncode:
        raise ConnectionError("Pi failed; check the configured model and provider")
    t = result.stdout
    return json.loads(t[t.index("{"):t.rindex("}") + 1])


def kept(key, make):
    """Readings by question, previous query, day and format version."""
    (HERE / "cache").mkdir(exist_ok=True)
    with LOCK, contextlib.closing(sqlite3.connect(HERE / "cache" / "ask_model.db", timeout=20)) as c, c:
        c.execute("create table if not exists said (k text primary key, v text, s real)")
        old = c.execute("select v,s from said where k=?", [key]).fetchone()
    if old:
        return json.loads(old[0]), old[1]
    t = time.time()
    out = make()
    s = round(time.time() - t, 2)
    with LOCK, contextlib.closing(sqlite3.connect(HERE / "cache" / "ask_model.db", timeout=20)) as c, c:
        c.execute("insert or replace into said values (?,?,?)", [key, json.dumps(out), s])
    return out, s


# ---------- names: text to the app's ids, and back for a follow-up ----------
def initials(name):
    """"T. J. Watt" as the lists have it."""
    return fold(re.sub(r"\b(\w)\. (?=\w\.)", r"\1.", name))


PICKS = contextvars.ContextVar("picks", default={})  # {name: player id} tapped after "which one do you mean?"


def nba_player(name):
    N, f = ask.S.names, initials(name)
    for said, p in PICKS.get().items():
        if {f, SUFFIX.sub("", f)} & {fold(said), N.by[p]["f"]}:
            return p
    for k in (f, SUFFIX.sub("", f)):
        if k in N.nick and k not in N.full:
            return N.nick[k]
        if k in N.full:
            return N.choose(N.full[k], k, k)[0]
    p = Parser(N)
    p.s, p.fixed = f" {f} ", []
    p.people()
    if len(p.pl) == 1 and p.s.strip() == "§P0§":
        return p.pl[0]
    raise Unsure(f"I don’t know an NBA player called {name}.", [name])


def nba_team(name):
    f = fold(str(name))
    t = next((t for t, v in TEAMS.items() if f in v.split("|")), None)
    if not t:
        raise Unsure(f"I don’t know an NBA team called {name}.", [str(name)])
    return t


WHO = ("wi", "wo", "rankof", "mates", "past")


def alt(a):
    """One part of an "or" or an "except" as the calculators want it."""
    a = {("conds" if k == "c" else k): v for k, v in a.items() if v is not None}
    if "conds" in a:
        a["conds"] = [{"k": k, "op": op, "v": v} for k, op, v in a["conds"]]
    if "team" in a:
        a["team"] = nba_team(a["team"])
    if "opp" in a and a["opp"] not in ("east", "west"):
        a["opp"] = [nba_team(t) for t in ([a["opp"]] if isinstance(a["opp"], str) else a["opp"])]
    return a


def to_nba(q):
    """The model's query as the calculators want it."""
    q = {k: v for k, v in q.items() if v is not None}
    out = {k: v for k, v in q.items() if k not in ("p", "m", "c", "sport")} | {"players": [nba_player(n) for n in q.get("p", [])], "metrics": q.get("m", []), "conds": [{"k": k, "op": op, "v": v} for k, op, v in q.get("c", [])]}
    out |= {k: [alt(a) for a in q[k]] for k in ("any", "not") if q.get(k)}
    for k in WHO:
        if k in q:
            out[k] = nba_player(q[k])
    if "exc" in q:
        out["exc"] = [nba_player(n) for n in q["exc"]]
    if "team" in q:
        out["team"] = nba_team(q["team"])
    if "opp" in q:
        sides = {"east": EAST, "west": WEST}
        out["opp"] = sides.get(q["opp"]) if isinstance(q["opp"], str) and q["opp"] in sides else [nba_team(t) for t in ([q["opp"]] if isinstance(q["opp"], str) else q["opp"])]
    if "asof" in q and "seasons" not in q:  # figures up to a day belong to that day's season
        d = datetime.date.fromisoformat(q["asof"])
        out["seasons"] = [d.year + (d.month >= 9)] * 2
    if q["kind"] in ("about", "honor", "titles", "tally", "series", "missed"):
        for k in ("agg", *(("career", "ty") if q["kind"] != "missed" else ("metrics",))):
            out.pop(k, None)
    if q["kind"] == "reach":
        for k in ("career", "agg", *(("fewest",) if q.get("p") else ())):  # his game number is always shown
            out.pop(k, None)
    if q["kind"] in ("team", "teams"):  # what opponents scored is what a team allowed
        for z, k in ((out, "rank"), *((h, "k") for h in out.get("having", []))):
            if z.get("vs") and z.get(k) in (swap := {"pts": "allow", "allow": "pts", "ort": "drt", "drt": "ort"}):
                z.pop("vs")
                z[k] = swap[z[k]]
    if "limit" in q:
        out["limit"] = min(100, q["limit"])  # "every one of them"
    if q.get("min"):
        out["most"] = 1  # "at least two" only counts winners when they are ranked by how many
    if len(set(out["players"])) < len(out["players"]):
        raise Unsure("I can’t compare a player with himself in one answer yet.", ["the same player twice"])
    return out


def to_sport(q):
    q = {k: v for k, v in q.items() if v is not None}
    s, k, lg = q["sport"], q["kind"], q.get("league")
    if s not in feeds.LABELS:
        raise feeds.Cannot(f"I don’t cover {s}.")
    if s == "soccer" and not lg and k in feeds.LIVE | other.teams.KINDS and q.get("team"):
        lg = q["league"] = feeds.home_league(q["team"])
    out = {a: b for a, b in q.items() if a not in ("p", "opp", *(("career", "role", "basis") if k == "awards" or k in feeds.LIVE else ()))}
    if q.get("p"):
        out["players"] = [str(other.choose(initials(n), s, s in feeds.COLLEGE)["id"]) for n in q["p"]]
    if k != "final_score" or q.get("team"):
        for key in ("team", "rival", "club", "opp"):
            if key in q:
                t = feeds.team(s, lg, q[key])
                out |= {"opp": t[2], "oppname": t[0]} if key == "opp" else {key: t[0] if key != "club" or s == "mlb" else t[2]}
    if k in feeds.LIVE | other.teams.KINDS:
        day = datetime.date.fromisoformat(q["date"]) if "date" in q else None
        if "year" in q and not (k == "standings" and (lg in feeds.CUPS or s == "nhl")) and k not in ("next", "last_game", "scores", "game", "poll"):
            out["explicit"] = 1
        out.setdefault("year", feeds.current(s, lg, day))
        if k in ("scores", "game"):
            out.setdefault("date", str(feeds.today()))
        return out
    if k in ("final_score", "awards") and lg in feeds.CUPS:
        return out
    if k != "final_score":
        out.setdefault("ty", 0 if s in feeds.COLLEGE else 2)
    if k == "leaders":
        out.setdefault("year", feeds.current(s, lg))
        out.setdefault("basis", "game" if s in feeds.BASKET and not q.get("career") else "total")
        if q.get("m") and q["m"][0] in ("era", "whip", "gaa"):
            out.setdefault("low", 1)
    if set(out.get("m", [])) and set(out["m"]) <= other.RATES and out.get("basis") == "game":
        out.pop("basis")  # a rate has no second denominator
    if k in ("count", "find", "streak"):
        out.pop("basis", None)
    return out


def shown(q):
    """A checked query in the model's own notation: names, never ids."""
    if q.get("parts"):
        return [shown(z) for z in q["parts"]]
    if q.get("sport"):
        out = {k: v for k, v in q.items() if k not in ("players", "opp", "oppname", "followed", "explicit", "stated")}
        return out | ({"p": [sports.bio(q["sport"], p)["name"] for p in q["players"]]} if q.get("players") else {}) | ({"opp": q["oppname"]} if q.get("oppname") else {})
    out = {k: v for k, v in q.items() if k not in ("players", "metrics", "conds") and v not in (None, [])}
    out |= {"p": [ask.nm(p) for p in q["players"]], "m": q["metrics"], "c": [[c["k"], c["op"], c["v"]] for c in q["conds"] if c["k"] != "any"]}
    back = lambda a: {k: v for k, v in a.items() if k != "conds"} | ({"c": [[c["k"], c["op"], c["v"]] for c in a["conds"]]} if a.get("conds") else {}) | ({"team": TEAM[a["team"]]} if a.get("team") else {}) | ({"opp": [TEAM[t] for t in a["opp"]]} if isinstance(a.get("opp"), list) else {})
    out |= {k: [back(a) for a in q[k]] for k in ("any", "not") if q.get(k)}
    if one := next((c for c in q["conds"] if c["k"] == "any"), None):
        out["any"] = [back(a) for a in one["alts"]]
    out |= {k: ask.nm(q[k]) for k in WHO if q.get(k)} | ({"exc": [ask.nm(p) for p in q["exc"]]} if q.get("exc") else {})
    if q.get("team"):
        out["team"] = TEAM[q["team"]]
    if q.get("opp"):
        out["opp"] = [TEAM[t] for t in q["opp"]]
    return out


# ---------- a reading ----------
def settled(q):
    """The app's own checks, for whichever sport. Raises what they raise. A list is a question in parts."""
    if isinstance(q, list):
        return settled(q[0]) if len(q) == 1 else {"parts": [settled(z) for z in q[:4]]}
    if q.get("sport"):
        return other.check(to_sport(q))
    return ask.settled(to_nba(q))


BY = {"opp": "opponent", "home": "home and away", "win": "wins and losses", "num": "jersey number", "pos": "position", "dow": "weekday"}


def words(q):
    """The reading in words, made from the query alone."""
    if q.get("parts"):
        return " / ".join(map(words, q["parts"]))
    if q.get("sport"):
        return " · ".join(c["t"] for c in other.chips(q, []) if c["k"] != "add")
    t, name = ask.title(q), lambda k: STAT[k][0] if k in STAT else k
    extra = [{"total": "in total"}.get(q.get("agg")), f"by {BY.get(q['by'], q['by'])}" if q.get("by") else None, f"top {q['limit']}" if q.get("limit") else None, f"number {q['pos']}" if q.get("pos") else None, "lowest first" if q.get("low") and q["kind"] in ("leaders", "teams") else None,
             "single seasons" if q.get("per") else None, "in one game" if q.get("one") else None, f"{q['side']} only" if q.get("side") in ("east", "west") else "on and off the floor" if q.get("side") == "both" else None, {"pct": "percentage", "att": "attempts", "pts": "points"}.get(q.get("smetric")),
             f"in a {q['unit']}" if q.get("unit") and q["kind"] != "best" else None, f"with {ask.conds_text(q['conds'])}" if q["conds"] and q["kind"] in ("best", "leaders", "compare") and not q.get("cnt") else None,
             *(f"{'with' if h.get('sum') or ask.STAT[h['k']][2] != 'avg' else 'averaging'} { {'>=': 'at least', '<=': 'at most', '>': 'more than', '<': 'less than', '=': 'exactly'}[h['op']]} {f"{100 * h['v']:g}%" if ask.STAT[h['k']][2] == 'pct' else f"{h['v']:g}"} {name(h['k'])}{' in all' if h.get('sum') else ''}" for h in (q.get("having", []) if q["kind"] != "teams" else [])), *(f"at least {h['v']:g} { {'gp': 'games', 'att': 'attempts', 'made': 'makes', 'min': 'minutes'}.get(h['k'], name(h['k']))}{' a game' if h.get('per') else ''}" for h in q.get("quals", []))]
    return ", ".join([t, *filter(None, extra)])


def reading(text, prev=None):
    """(checked queries, seconds, facts it supplied): one query, or two when the question is truly ambiguous. Raises Unsure or Cannot when it can't be asked."""
    now, cur = feeds.today(), ask.espn.current_season()
    said = f"Today is {now:%A} {now}. This NBA season is {cur} ({season_label(cur)}), last season {cur - 1}. Current \"year\": " + ", ".join(f"{s} {feeds.current(s)}" for s in feeds.LABELS) + "."
    if prev:
        said += "\nPrevious query: " + json.dumps(shown(prev), ensure_ascii=False) + "\nIts answer: " + ask.guarded(query=prev)["sentence"]
    for name, p in PICKS.get().items():
        said += f"\nThe user has already said which {ask.nm(p)} is meant, the one who played until {ask.S.names.by[p]['z']}. Write just \"{ask.nm(p)}\" for him; nothing about him is unclear."
    said += "\nQuestion: " + json.dumps(" ".join(text.split())[:300], ensure_ascii=False)
    out, s = kept(hashlib.sha256(f"{VERSION}{said}".encode()).hexdigest(), lambda: ask_pi(said, 12))
    if "q" in out and out.get("left"):
        raise Unsure(f"I can’t take this into account: {', '.join(map(str, out['left']))[:200]}.", out["left"])
    if "q" not in out and not out.get("ask"):
        raise Unsure(str(out.get("no") or "I can’t answer that from the records I have.")[:300])
    good, bad = [], None
    for q in [out["q"]] if "q" in out else out["ask"][:2]:
        try:
            good.append(settled(q))
        except NO as e:
            bad = e
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            bad = Unsure("I couldn’t turn that into a question my calculators take.", [repr(e)[:80]])
    if not good:
        raise bad
    return good, s, [str(z)[:120] for z in out.get("knew") or []]


def answer(text, prev=None, key="", picks=None):
    """What the page gets for a typed question. If the model can't be reached the old rules read it, and the page says so."""
    if not ON:
        return ask.answer(text, prev=prev, key=key, picks=picks, rules=True)
    ask.progress[key] = "Reading the question"
    try:
        ask.S.load()
        PICKS.set({str(k): v for k, v in (picks or {}).items() if type(v) is int and v in ask.S.names.by})
        try:
            prev = prev and settled(shown(prev))
        except Exception:
            prev = None
        good, _, knew = reading(text, prev)
    except NO as e:
        r = ask.unsure(e if isinstance(e, Unsure) else Unsure(str(e)), text if isinstance(e, Unsure) and e.options else "", prev, key)
        return {**r, "text": text, "suggestions": [z for z in r["suggestions"] if z["t"] not in ask.STARTERS]}  # no basketball under a soccer question
    except Exception:
        logging.exception("The model could not read a question")
        r = ask.answer(text, prev=None if prev and "parts" in prev else prev, key=key, picks=picks, rules=True)
        return {**r, "fixed": ["The question reader can’t be reached, so simpler rules read this one. Check the title.", *r.get("fixed", [])]}
    finally:
        ask.progress.pop(key, None)
    if len(good) > 1:
        return {"ok": False, "text": text, "sentence": "That can mean two things. Which one?", "words": [], "suggestions": [{"t": words(q), "q": q} for q in good]}
    r = ask.guarded(query=good[0], key=key)
    return {**r, "text": text, "followed": bool(prev), "fixed": [f"Read as: {words(good[0])}", *(f"Taken as known, not looked up: {z}" for z in knew), *r.get("fixed", [])]}
