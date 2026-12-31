"""Rules, the model, and both together on question files, scored by meaning: right, refused though answerable, asked, wrong.

ASK_READER=model ASK_MODEL=provider/model uv run python ask_model_check.py FILE... [-v] [-j 6]
This sends questions (and for JSONL, expected meanings and answer samples) to your Pi provider. Usage charges may apply.
"||" separates equally right readings, ">" follows the line before, NO = must refuse.
"""
import ast, calendar, collections, contextlib, hashlib, io, json, os, re, statistics, sys, threading
from concurrent.futures import ThreadPoolExecutor
os.environ.setdefault("ASK_NO_REFRESH", "1")
os.environ.setdefault("ASK_SPORTS", "1")
import ask, ask_check, ask_model, ask_route, ask_sports as other
from ask_model import NO, settled
from ask_parse import Parser
from ask_sports_feeds import current, fold

RULES = threading.Lock()  # the rules keep state between calls


def rules(text, prev=None):
    if ask_route.wants(text, None, prev):
        return other.check(other.parse(text, prev)[0])
    text = ask_route.expanded_text(text, prev)
    return ask.settled(Parser(ask.S.names).parse(text, prev and (None if prev.get("sport") else prev)))


def want(line):
    """The right-hand side of a question file, in either notation, as a checked query."""
    w = ast.literal_eval("{" + line + "}")
    s = w.get("sport", "nba")
    if s == "nba":
        q = ask_check.expected(line)
        return ask.settled({k: v for k, v in q.items() if k != "sport"})
    y = w.pop("seasons", None)
    if y:
        w |= {"year": y[0]} if y[0] == y[1] else {"from_year": y[0], "to_year": y[1]}
    if "what" in w:
        w["kind"] = {"last": "last_game"}.get(w["what"], w.pop("what"))
        w.pop("what", None)
    if "agg" in w:
        w["basis"] = {"total": "total", "avg": "game"}[w.pop("agg")]
    if w.pop("nth", None):
        w["rookie"] = 1
    if "oppname" in w:
        w["opp"] = w.pop("oppname")
    return settled(w)


FILTERS = "year from_year to_year month calendar_year date since until first last home win opp rookie nth rank cut award group team rival club per order low league split hand circuit phase stage active game_no".split()


def plain(q):
    """Two ways to say one thing become one: the player's own team on the floor, as of today, a month of one season."""
    q = {k: v for k, v in q.items() if k != "assumed" and not (k == "team" and q["kind"] == "onoff") and not (k == "asof" and v == str(other.today()))}
    y, m = q.get("seasons"), q.get("months")
    if m and y and y[0] == y[1] and len(m) == 1:
        year = y[0] - (m[0] >= 9)
        q["dates"] = [f"{year}-{m[0]:02}-01", f"{year}-{m[0]:02}-{calendar.monthrange(year, m[0])[1]}"]
        del q["months"], q["seasons"]
    if q.get("dates") and q["dates"][1] and q["dates"][1] >= str(other.today()):
        q["dates"] = [q["dates"][0], None]
    return q


def same(w, got):
    """The same meaning, by the fields that change an answer. Defaults spelled out or left out are equal."""
    if "parts" in w or "parts" in got:
        return False
    if bool(w.get("sport")) != bool(got.get("sport")):
        return False
    if not w.get("sport"):
        a, b = plain(w), plain(got)
        if "seasons" in w.get("assumed", []) and "seasons" in got.get("assumed", []):  # nobody said when, so whatever the app fills in is right
            for q in (a, b):
                q.pop("seasons", None), q.pop("career", None)
        return not ask_check.same(a, b)
    s = w["sport"]
    if s != got["sport"] or w["kind"] != got["kind"] or sorted(w.get("players", [])) != sorted(got.get("players", [])) or set(w.get("m", [])) != set(got.get("m", [])):
        return False
    if {(a, b, float(c)) for a, b, c in w.get("c", [])} != {(a, b, float(c)) for a, b, c in got.get("c", [])}:
        return False
    now = current(s, w.get("league"))
    for k in FILTERS:
        a, b = w.get(k), got.get(k)
        if a == b or k == "club" and s in other.COLLEGE or k == "to_year" and {a, b} == {now, None} or k == "order" and {a, b} <= {None, "last"} and w["kind"] == "find":
            continue
        return False
    if w.get("ty") != got.get("ty") or bool(w.get("career")) != bool(got.get("career")) and w["kind"] == "leaders" or w.get("role") and got.get("role") and w["role"] != got["role"]:
        return False
    a, b = w.get("basis"), got.get("basis")
    if {a, b} & {"rate", "poss"}:
        return a == b and re.findall(r"\d+", w.get("unit", "")) == re.findall(r"\d+", got.get("unit", ""))
    return not a or not b or a == b


def runs(q):
    """Would the app answer this, or refuse later on? A feed that didn't load says nothing about the reading."""
    with contextlib.redirect_stderr(io.StringIO()):
        a = ask.guarded(query=q)
    return a["ok"] or bool(re.search("ouldn’t (?:verify|load|reach)|limiting requests|still being", a["sentence"])) or "error" in a


def mark(ws, got):
    """right, refused (though answerable), asked, or wrong. got: the readings shown; two mean the page asks."""
    if len(got) > 1:
        return "asked"
    if got and ws and any(same(w, got[0]) for w in ws):
        return "right"
    if got and runs(got[0]):
        return "wrong"
    return "right" if ws is None else "refused"


def together(r, m):
    """Rules and model: answer when they agree or only the model can read it; otherwise a tap."""
    if not r:
        return m
    return r if len(m) == 1 and same(r[0], m[0]) else [*r, *m, None][:2]


def tried(f, *a):
    try:
        return f(*a), None
    except NO as e:
        return None, str(e)
    except Exception as e:
        return None, "CRASH " + repr(e)[:150]


def lines(path):
    prev = None
    for z in open(path):
        if not z.strip() or z[0] == "#" or " => " not in z:
            continue
        text, _, w = z.rstrip("\n").rpartition(" => ")
        follow, text = text.startswith(">"), text.lstrip("> ")
        try:
            ws = None if w.startswith("NO") else [want(x) for x in w.split(" || ")]
        except Exception as e:
            print("BAD LINE", text, repr(e)[:200])
            continue
        yield text, ws, prev if follow else None
        prev = ws[0] if ws else prev if follow else None


JUDGE = """You grade how a sports question was read. You get the question, what it means (written before by someone else), and what an app computed: its query, the reading in words and the answer it showed. Format of the query:
%s

Say "right" only if the answer shown is the answer to the meant question: the same people or teams, sport, stat, aggregation, period and filters, in a shape that contains what was asked. Extra tables are fine. Don't check whether the numbers are true. Equivalent ways to say the same thing are right (a date range for that month, count instead of list if the list is shown). Defaults nobody asked for are fine when they match the meaning or the question leaves it open; the meaning may spell out details the question itself leaves open (such as regular season only), and any reading a fan would accept there is right. A dropped or changed filter, another period, another player, or only part of the question is "wrong". If alternative acceptable readings are given, any one of them is right.
Reply with JSON only: {"verdict":"right"|"wrong","why":"a few words"}"""


def judged(row, q):
    """right or wrong for one answered query, or refused when the app itself refuses it later on."""
    with contextlib.redirect_stderr(io.StringIO()):
        a = ask.guarded(query=q)
    if not a["ok"] and "error" not in a and not re.search("ouldn’t (?:verify|load|reach)|limiting requests|still being", a["sentence"]):
        return "refused", a["sentence"]
    if a["sentence"].startswith("I found no games") or row["kind"] == "unanswerable" and " on record" in a["sentence"]:
        return "refused", a["sentence"]  # it says the records don't have it
    if row["kind"] == "unanswerable":
        return "wrong", a["sentence"]
    shown = {"question": row["question"], "previous question": row["previous_question"], "meant": row["meaning"], "also acceptable": row.get("acceptable_readings"), "today": str(other.today()),
             "query": ask_model.shown(q), "in words": ask_model.words(q), "answer": a["sentence"], "notes": a.get("notes"), "tables": [{"title": t.get("title"), "cols": t["cols"], "rows": t["rows"][:12], "all rows": len(t["rows"])} for t in a.get("tables", [])[:6]]}
    text = json.dumps(shown, ensure_ascii=False, default=str)
    out, _ = ask_model.kept("judge" + hashlib.sha256((ask_model.VERSION + JUDGE + text).encode()).hexdigest(), lambda: ask_model.ask_pi(text, 120, JUDGE % ask_model.FORMAT, "medium"))
    return out["verdict"], f"{out['why']} | {ask_model.words(q)} | {a['sentence'][:400]}"


def meanings(path, verbose, jobs):
    """Questions with the expected meaning in words. A follow-up's previous question is read first, by the same reader."""
    rows = [json.loads(z) for z in open(path)]

    def one(row):
        text, before, out = row["question"], row["previous_question"], {}
        prev, _ = tried(ask_model.reading, before) if before else (None, None)
        got, whym = tried(ask_model.reading, text, prev[0][0] if prev else None)
        with RULES:
            prevr, _ = tried(rules, before) if before else (None, None)
            r, why = tried(rules, text, prevr)
        m, r = got[0] if got else [], [r] if r else []
        both = together(r, m)
        for k, qs in (("rules", r), ("model", m), ("both", both)):
            out[k] = ("asked", "") if len(qs) > 1 else judged(row, qs[0]) if qs else ("refused", (whym if k != "rules" else why))
            if out[k][0] == "refused" and row["kind"] == "unanswerable":
                out[k] = "right", out[k][1]
        return row, out, r, m, got[1] if got else None

    with ThreadPoolExecutor(jobs) as pool:
        done = list(pool.map(one, rows))
    for row, out, r, m, _ in done:
        if verbose:
            print(f"\n{row['id']} {row['kind']}: {row['question']}" + (f"   (after: {row['previous_question']})" if row["previous_question"] else "") + f"\n   meant: {json.dumps(row['meaning'], ensure_ascii=False)}")
            for k, qs in (("rules", r), ("model", m)):
                print(f"   {k} {out[k][0].upper()}: {out[k][1]}" + "".join(f"\n        {json.dumps(ask_model.shown(q), ensure_ascii=False)}" for q in qs))
    secs = [z[4] for z in done if z[4]]
    groups = {"all": rows, "NBA": [r for r in rows if r["meaning"].get("league") == "NBA"], "others": [r for r in rows if r["meaning"].get("league") != "NBA"]}
    for g, some in groups.items():
        print(f"\n{path} {g}: {len(some)} questions" + (f" · model median {statistics.median(secs):.1f} s, slowest {max(secs):.1f} s" if g == "all" and secs else ""))
        for k in ("rules", "model", "both"):
            v = collections.Counter(o[k][0] for row, o, *_ in done if row in some)
            print(f"  {k:6}", "  ".join(f"{a} {v[a]:3}" for a in ("right", "refused", "asked", "wrong")))


def main(paths, verbose, jobs):
    if not paths or not ask_model.ON:
        raise SystemExit(__doc__)
    ask.S.load()
    for p in [p for p in paths if p.endswith(".jsonl")]:
        meanings(p, verbose, jobs)
    paths = [p for p in paths if not p.endswith(".jsonl")]
    if not paths:
        return
    T, secs, bad, n = collections.defaultdict(collections.Counter), [], collections.Counter(), 0
    items = [x for p in paths for x in lines(p)]
    with ThreadPoolExecutor(jobs) as pool:
        read = list(pool.map(lambda x: tried(ask_model.reading, x[0], x[2]), items))
    for (text, ws, prev), (got, whym) in zip(items, read):
        r, why = tried(rules, text, prev)
        r, m = [r] if r else [], got[0] if got else []
        if got:
            secs.append(got[1])
        marks = {"rules": mark(ws, r), "model": mark(ws, m), "both": mark(ws, together(r, m))}
        for k, v in marks.items():
            T[k][v] += 1
        n += 1
        if verbose and marks["model"] != "right" or whym and "CRASH" in whym:
            print(f"\n{marks['rules']:8}{marks['model']:8} {text}\n   model:", [ask_model.shown(q) for q in m] or whym, "\n   want: ", ws and [ask_model.shown(q) for q in ws])
    print(f"\n{' '.join(paths)}: {n} questions, {sum(x[1] is None for x in items)} to refuse" + (f" · model median {statistics.median(secs):.1f} s, slowest {max(secs):.1f} s" if secs else ""))
    for k, v in T.items():
        print(f"  {k:6}", "  ".join(f"{a} {v[a]:3}" for a in ("right", "refused", "asked", "wrong")))


if __name__ == "__main__":
    a = sys.argv[1:]
    jobs = int(a.pop(a.index("-j") + 1)) if "-j" in a else 4
    main([x for x in a if x[0] != "-"], "-v" in a, jobs)
