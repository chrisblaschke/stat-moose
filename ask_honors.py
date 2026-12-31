"""Awards, All-Star and All-NBA selections, statistical titles and championships since 1946-47, for the question box.
Everything but the statistical titles comes from ask_history.json.gz (built by ask_data.py history from Basketball-Reference); those are worked out from the season totals."""
import collections, difflib, gzip, json, re, threading
from pathlib import Path
import ask_data as data
from ask_data import FRANCHISE, fold
from ask_parse import HONORS, TEAM, Unsure, season_label, team_then

HISTORY = Path(__file__).parent / "ask_history.json.gz"
H = json.loads(gzip.decompress(HISTORY.read_bytes())) if HISTORY.is_file() else {}
GROUP = {"allnba": ("allnba1", "allnba2", "allnba3"), "alldef": ("alldef1", "alldef2")}
STAT_TITLE = {"scoring": "pts", "rebounding": "trb", "assists": "ast", "steals": "stl", "blocks": "blk"}
FROM = {"mvp": 1956, "roy": 1953, "dpoy": 1983, "smoy": 1983, "mip": 1986, "cpoy": 2023, "fmvp": 1969, "allstar": 1951, "allnba": 1950, "alldef": 1969, "ring": 1950, "scoring": 1950, "rebounding": 1951, "assists": 1950, "steals": 1974, "blocks": 1974}
times = lambda n: {1: "once", 2: "twice"}.get(n, f"{n} times")
andlist = lambda x: (x := list(x)) and (x[0] if len(x) == 1 else ", ".join(x[:-1]) + " and " + x[-1])
ordinal = lambda n: f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
some = lambda who: andlist(who if len(who) <= 4 else [*who[:3], f"{len(who) - 3} others"])
one = lambda what: ("an " if plural(what, 1)[0] in "aeiouA" or plural(what, 1).startswith("MVP") else "a ") + plural(what, 1)
plural = lambda what, n=2: HONORS[what][1 if n == 1 else 2]


class Honors:
    """All winners as {what: [(season, player id, name, team ids)]}, joined to the players in the store once."""
    def __init__(self, S):
        c = S.cur()
        old = {slug: p for p, slug in c.execute("select distinct pid,slug from old").fetchall()}
        played = collections.defaultdict(set)
        for p, s, t in c.execute("select distinct pid,s,tid from box where s>=1994 and ty=2").fetchall():
            played[p, s].add(t)
        for p, s, t in c.execute("select distinct pid,s,tm from old where ty=2").fetchall():
            played[p, s].add(FRANCHISE.get(t))
        spring = collections.defaultdict(set)  # the team he was on in the playoffs
        for p, s, t in c.execute("select distinct pid,s,tid from box where s>=1994 and ty=3").fetchall():
            spring[p, s].add(t)
        for p, s, t in c.execute("select distinct pid,s,tm from old where ty=3").fetchall():
            spring[p, s].add(FRANCHISE.get(t))
        N = S.names

        def pid(slug, name, y):
            if slug in old:
                return old[slug]
            f = fold(name)
            c = [p for z in (f, re.sub(r" (jr|sr|ii|iii|iv)$", "", f)) for p in N.full.get(z, []) if N.by[p]["a"] <= y <= N.by[p]["z"]]
            return next(iter(c), None) or next((p for z in difflib.get_close_matches(f, N.full, 1, .95) for p in N.full[z]), None)
        self.won = collections.defaultdict(list)
        for slug, name, y, tm, code in H["awards"]:
            p = pid(slug, name, y)
            self.won[code].append((y, p, N.by[p]["n"] if p else name, {FRANCHISE[tm]} if tm in FRANCHISE else played.get((p, y), set())))
        for y, (slug, name) in H["fmvp"].items():
            p = pid(slug, name, int(y))
            self.won["fmvp"].append((int(y), p, N.by[p]["n"] if p else name, spring.get((p, int(y))) or {FRANCHISE.get(H["champs"][y])}))
        for g, parts in GROUP.items():
            self.won[g] = sorted((w for z in parts for w in self.won[z]), key=lambda w: w[0])
        self.titles = [(int(y), FRANCHISE.get(t), t) for y, t in sorted(H["champs"].items())]
        for y, t, ab in self.titles:
            q = ("select distinct pid from box where s=? and ty=3 and tid=?", [y, t]) if y >= data.FIRST else ("select distinct pid from old where s=? and ty=3 and tm=?", [y, ab])
            self.won["ring"] += [(y, p, N.by[p]["n"], {t}) for p, in c.execute(*q).fetchall()]
        for what, k in STAT_TITLE.items():
            self.won[what] = self.leaders(c, k, N, played)
        self.on = lambda p, y: played.get((p, y), set())

    def leaders(self, c, k, N, played):
        """The season leader by the league's rules: totals before 1969-70, then the average with a minimum number of games or of the stat."""
        floor = {"pts": 1400, "trb": 800, "ast": 400, "stl": 125, "blk": 100}[k]
        rows = c.execute(f"""select s,pid,sum(g) g,sum(x) x from (select s,pid,1 g,{k} x from box where ty=2 and s>=1994 union all select s,pid,g,{k} from old where ty=2) group by 1,2""").fetchall()
        by, out = collections.defaultdict(list), []
        for s, p, g, x in rows:
            if x is not None and s >= {"stl": 1974, "blk": 1974, "trb": 1951}.get(k, 1950):
                by[s].append((p, g, x))
        for s, z in sorted(by.items()):
            size = max(sorted(g for _, g, _ in z)[-20:]) if z else 82
            if s < (1970 if k != "stl" else 0) or s == data.espn.current_season():
                if s == data.espn.current_season():
                    continue
                best = max(z, key=lambda r: r[2])
            else:
                n = {1999: 50, 2012: 66, 2020: 72, 2021: 72}.get(s, 82)
                if s < 2014:
                    best = max((r for r in z if r[1] >= int(70 * n / 82) or r[2] >= floor * n / 82), key=lambda r: r[2] / r[1])
                else:  # since 2013-14: 70% of the games, or his total divided by that many games still leads
                    best = max(z, key=lambda r: r[2] / max(r[1], int(.7 * n) + (.7 * n % 1 > .5)))
            out.append((s, best[0], N.by[best[0]]["n"], played.get((best[0], s), set())))
        return out


LOCK, KEEP = threading.Lock(), {}


def book(S):
    with LOCK:
        if "h" not in KEEP or KEEP["at"] != S.stamp:
            KEEP.update(at=S.stamp, h=Honors(S))
    return KEEP["h"]


def years(ys):
    return andlist(map(season_label, ys)) if len(ys) <= 6 else f"{season_label(ys[0])} to {season_label(ys[-1])}, listed below"


def short(ys):
    """Season-ending years with runs joined: "1998, 2000–2016"."""
    runs = []
    for y in sorted(ys):
        if runs and y == runs[-1][1] + 1:
            runs[-1][1] = y
        else:
            runs.append([y, y])
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in runs)


def span(q):
    if not q.get("seasons"):
        return ""
    a, b = q["seasons"]
    return f" in {season_label(a)}" if a == b else f" from {season_label(a)} to {season_label(b)}"


def pick(q, rows):
    if q.get("seasons"):
        rows = [w for w in rows if q["seasons"][0] <= w[0] <= q["seasons"][1]]
    if q.get("team"):
        rows = [w for w in rows if q["team"] in w[3]]
    return rows


NONE = "none"
NOTE = {"ring": "Counts players who appeared in that year’s playoffs, from 1949-50 on.", **dict.fromkeys(STAT_TITLE, "By average with the league’s minimums, and by total before 1969-70.")}
SOURCE = "Awards and champions: Basketball-Reference."
teams = lambda t, y: "/".join(team_then(z, y) for z in sorted(filter(None, t)))


def begin(q, what):
    n = FROM.get(what.rstrip("123"), 1950)
    if q.get("seasons") and q["seasons"][1] < n:
        raise Unsure(f"{plural(what)[0].upper() + plural(what)[1:]} start in {season_label(n)}.")
    cur = data.espn.current_season()
    if q.get("seasons") and q["seasons"][0] == q["seasons"][1] == cur:
        raise Unsure(f"The {season_label(cur)} {plural(what, 1)} hasn’t been decided yet.", [season_label(cur)])


def a_tally(q, S):
    """How many times each player won each honor, side by side."""
    B, P, whats = book(S), q["players"], q["whats"]
    for w in whats:
        begin(q, w)
    name = lambda p: S.names.by[p]["n"]
    won = {p: {w: [z[0] for z in pick(q, B.won[w]) if z[1] == p] for w in whats} for p in P}
    n = {p: {w: len(won[p][w]) for w in whats} for p in P}
    say = lambda p, w: f"{n[p][w] or 'no'} {plural(w, n[p][w])}"
    if len(P) == 1:
        s = f"{name(P[0])} has {andlist(say(P[0], w) for w in whats)}{span(q)}."
    elif len(whats) == 1:
        r, w = sorted(P, key=lambda p: (-n[p][whats[0]], name(p))), whats[0]
        top = [p for p in r if n[p][w] == n[r[0]][w]]
        s = f"{andlist(map(name, top))} {'both ' if len(top) == 2 else ''}have {say(top[0], w)}{span(q)}" + "".join(f"; {name(p)} has {n[p][w] or 'none'}" for p in r[len(top):]) + "." if len(top) > 1 else f"{name(r[0])} has more {plural(w)}{span(q)}: {n[r[0]][w]}, against {andlist(f'{n[p][w] or NONE} for {name(p)}' for p in r[1:])}."
    else:
        s = "; ".join(f"{name(p)} has {andlist(say(p, w) for w in whats)}" for p in P) + f"{span(q)}."
    cap = lambda w: plural(w)[0].upper() + plural(w)[1:]
    return {"sentence": s, "tables": [{"title": None, "cols": ["Honor", *map(name, P)], "rows": [[cap(w), *(str(n[p][w]) for p in P)] for w in whats]}, {"title": "Seasons ending in", "cols": ["Honor", *map(name, P)], "rows": [[cap(w), *(short(won[p][w]) or "–" for p in P)] for w in whats]}],
            "notes": [SOURCE, *dict.fromkeys(NOTE[w] for w in whats if w in NOTE)], "value": {name(p): n[p] for p in P}, "n": len(P)}


def a_about(q, S):
    """One player's awards of one kind, or all of them."""
    B, (p,), what = book(S), q["players"], q["what"]
    n = S.names.by[p]["n"]
    if what == "awards":
        rows = [(k, r) for k in ("ring", "mvp", "fmvp", "dpoy", "roy", "smoy", "mip", "cpoy", "allstar", "allnba", "alldef", *STAT_TITLE) if (r := [w for w in pick(q, B.won[k]) if w[1] == p])]
        s = f"{n} has " + andlist(f"{len(r)} {plural(k, len(r))}" for k, r in rows) + f"{span(q)}." if rows else f"{n} has won none of the awards I track{span(q)}."
        return {"sentence": s, "tables": [{"title": None, "cols": ["Honor", "Times", "Seasons ending in"], "rows": [[plural(k)[0].upper() + plural(k)[1:], str(len(r)), short(w[0] for w in r)] for k, r in rows]}] if rows else [], "notes": [SOURCE, NOTE["ring"]], "value": len(rows)}
    begin(q, what)
    rows = [w for w in pick(q, B.won[what]) if w[1] == p]
    extra = span(q) + (f" with the {TEAM[q['team']]}" if q.get("team") else "")
    c = len(rows)
    verb = "won" if what not in ("allstar", "allnba", "alldef", "allnba1", "allnba2", "allnba3", "alldef1", "alldef2") else "made"
    by = collections.Counter(teams(w[3], w[0]) for w in rows)
    split = f", {andlist(f'{v} with the {t}' for t, v in by.items())}" if len(by) > 1 and "" not in by else ""
    s = f"{n} has {verb} {c} {plural(what, c)}{extra}{split}: {years([w[0] for w in rows])}." if c else f"{n} hasn’t {verb} {one(what)}{extra}."
    notes = [SOURCE, *([NOTE[what]] if what in NOTE else [])]
    if S.names.by[p]["a"] < FROM.get(what.rstrip("123"), 0):
        notes.insert(0, f"This honor starts in {season_label(FROM[what.rstrip('123')])}, after his career began.")
    return {"sentence": s, "tables": [{"title": None, "cols": ["Season", "Team"], "rows": [[season_label(w[0]), teams(w[3], w[0])] for w in rows]}] if rows else [], "notes": notes, "value": c}


def a_honor(q, S):
    """Winners by year, or who has the most."""
    B, what = book(S), q["what"]
    begin(q, what)
    rows = pick(q, B.won[what])
    also = f" along with {one(q['also'])} in the same season" if q.get("also") else ""
    where = span(q) + (f" with the {TEAM[q['team']]}" if q.get("team") else "")
    notes = [SOURCE, *([NOTE[what]] if what in NOTE else [])]
    name = lambda w: w[2]
    if q.get("also"):
        begin(q, q["also"])
        both = {(w[0], w[1] or w[2]) for w in B.won[q["also"]]}
        rows = [w for w in rows if (w[0], w[1] or w[2]) in both]
        where += also
        notes.append(f"{plural(q['also'])[0].upper() + plural(q['also'])[1:]} start in {season_label(FROM.get(q['also'].rstrip('123'), 1950))}.")
        q = {**q, "list": 1}
    if q.get("run"):
        if q.get("players"):
            p = q["players"][0]
            return in_a_row(q, [w for w in rows if w[1] == p], lambda w: w[1], None, plural(what), where, notes, "player", S.names.by[p]["n"])
        who = {w[1] or w[2]: w[2] for w in rows}
        return in_a_row(q, rows, lambda w: w[1] or w[2], who.get, plural(what), where, notes, "player")
    if q.get("players"):
        p = q["players"][0]
        rows, n = [w for w in rows if w[1] == p], S.names.by[p]["n"]
        s = f"{n} {'made' if what[:3] == 'all' else 'won'} {one(what)}{where} {'once' if len(rows) == 1 else 'twice' if len(rows) == 2 else f'{len(rows)} times'}: {andlist(season_label(w[0]) for w in rows)}." if rows else f"{n} never {'made' if what[:3] == 'all' else 'won'} {one(what)}{where}."
        return {"sentence": s, "tables": [{"title": None, "cols": ["Season", "Team"], "rows": [[season_label(w[0]), teams(w[3], w[0])] for w in reversed(rows)]}] if rows else [], "notes": notes, "value": len(rows)}
    if q.get("mates"):
        m = q["mates"]
        his = {s for (s,) in S.cur().execute("select distinct s from box where pid=? and ty=2 and s>=1994 union select s from old where pid=? and ty=2", [m, m]).fetchall()}
        rows = [w for w in rows if w[1] != m and w[0] in his and B.on(m, w[0]) & w[3]]
        c = collections.Counter(map(name, rows))
        mine = S.names.by[m]["n"]
        s = f"{len(c)} of {mine}’s teammates {'has' if len(c) == 1 else 'have'} {'made' if what[:3] == 'all' else 'won'} {one(what)} while playing with him{where}" + (f", led by {c.most_common(1)[0][0]} ({c.most_common(1)[0][1]})." if c else ".")
        return {"sentence": s, "tables": [{"title": None, "cols": ["Season", "Player", "Team"], "rows": [[season_label(w[0]), w[2], teams(w[3], w[0])] for w in reversed(rows)]}] if rows else [], "notes": notes, "value": len(c)}
    if q.get("most"):
        g = collections.defaultdict(list)
        for w in rows:
            g[w[1] or w[2]].append(w)
        top = sorted(g.values(), key=lambda r: (-len(r), r[0][2]))
        if q.get("min"):
            top = [r for r in top if len(r) >= q["min"]]
        if not top:
            return {"sentence": f"No one has {q.get('min', 1)} or more {plural(what)}{where}.", "tables": [], "notes": notes, "value": 0}
        sizes = sorted({len(r) for r in top}, reverse=True)
        at = lambda k: [r[0][2] for r in top if len(r) == k]
        pos = q.get("pos", 1)
        if q.get("min"):
            s = f"{len(top)} player{'s have' if len(top) != 1 else ' has'} won {q['min']} or more {plural(what)}{where}, led by {andlist(at(sizes[0])[:4])} with {sizes[0]}."
        else:
            if pos > len(top):
                raise Unsure(f"Only {len(top)} player{'s have' if len(top) != 1 else ' has'} won {one(what)}{where}, so there is no number {pos}.", [str(pos)])
            n = len(top[pos - 1])
            who = at(n)
            first = 1 + sum(len(r) > n for r in top)
            s = f"{some(who)} {'has' if len(who) == 1 else 'have'} the {({1: 'most', 2: 'second most', 3: 'third most'}.get(pos, f'number {pos} spot for'))} {plural(what)}{where}: {n}." + (f" Next: {andlist(at(sizes[sizes.index(n) + 1])[:3])} with {sizes[sizes.index(n) + 1]}." if sizes.index(n) + 1 < len(sizes) and len(at(sizes[sizes.index(n) + 1])) <= 3 else "")
            if pos > 1 and (first < pos or len(who) > 1):
                s = f"{some(who)} are tied for {ordinal(first)} in {plural(what)}{where} with {n}" + (f", so no one is {ordinal(pos)} alone." if first < pos else ".")
        k = max(q.get("limit", 25), 1)
        return {"sentence": s, "tables": [{"title": None, "cols": ["", "Player", "Times", "Seasons ending in"], "rows": [[str(1 + sum(len(z) > len(r) for z in top)), r[0][2], str(len(r)), short(w[0] for w in r)] for r in top[:max(k, q.get("pos", 0))]], "hl": [2], "shown": 10}], "notes": notes, "value": sizes[0] if q.get("min") else n, "leader": at(sizes[0])[0] if q.get("min") else who[0]}
    if not rows:
        return {"sentence": f"{'No one' if not q.get('team') else 'No ' + TEAM[q['team']][:-1] + ' player'} won {plural(what, 1)}{span(q)}{also}.", "tables": [], "notes": notes, "value": 0}
    last = rows[-1][0]
    show = [w for w in rows if w[0] == last] if not q.get("seasons") and not q.get("team") and not q.get("list") else rows
    ys = {w[0] for w in show}
    if len(ys) == 1:
        s = f"{andlist(map(name, show[:15]))} {'made' if what[:3] == 'all' else 'won'} {'the' if what[:3] != 'all' else ''} {plural(what, 1)} in {season_label(show[0][0])}{also}."
    else:
        s = f"{len(show)} {plural(what)}{' came' * bool(also)}{where}, most recently {andlist([w[2] for w in show if w[0] == last][:5])} in {season_label(last)}."
    return {"sentence": s, "tables": [{"title": None, "cols": ["Season", "Player", "Team"], "rows": [[season_label(w[0]), w[2], teams(w[3], w[0])] for w in reversed(rows)][:400], "shown": 15}], "notes": notes, "value": andlist(map(name, show[:5]))}


def in_a_row(q, rows, key, name, thing, where, notes, kind, team=None):
    """Everyone who won something in at least q["run"] seasons in a row. rows: (season, ...), oldest first."""
    by, runs = collections.defaultdict(set), []
    for w in rows:
        by[key(w)].add(w[0])
    for k, ys in by.items():
        for y in sorted(ys):
            if y - 1 in ys:
                runs[-1][2] = y
            else:
                runs.append([k, y, y])
    got = "had" if "selection" in thing or "season" in thing else "won"
    n = lambda r: r[2] - r[1] + 1
    runs = sorted((r for r in runs if n(r) >= q["run"]), key=lambda r: (-n(r), -r[2]) if q.get("most") else (-r[2], -n(r)))
    said = f"{q['run']} or more {thing} in a row" + where
    if team:  # one team's own runs, not the league's
        club = kind == "team"
        s = f"{'The ' * club}{team} {'have' if club else 'has'} {'' if runs else 'never '}{got} {q['run']} or more {thing} in a row{where}" + (f"{'' if len(runs) == 1 else f' {len(runs)} times'}: {andlist(f'{n(r)} from {season_label(r[1])} to {season_label(r[2])}' for r in runs[:6])}." if runs else ".")
        if runs and q.get("most"):
            s = f"{'The ' * club}{team}{'’' if team.endswith('s') else '’s'} longest run of {thing}{where} is {n(runs[0])} in a row, {andlist(f'{season_label(r[1])} to {season_label(r[2])}' for r in runs if n(r) == n(runs[0]))}."
        return {"sentence": s, "tables": [{"title": None, "cols": ["In a row", "From", "To"], "rows": [[str(n(r)), season_label(r[1]), season_label(r[2])] for r in runs], "hl": [0]}] if runs else [], "notes": notes, "value": n(runs[0]) if runs else 0}
    if not runs:
        return {"sentence": f"No {kind} has {got} {said}.", "tables": [], "notes": notes, "value": 0}
    when = lambda r: f"{season_label(r[1])} to {season_label(r[2])}"
    top = [r for r in runs if n(r) == n(runs[0])]
    if q.get("most"):
        s = f"The longest run of {thing}{where} is {n(top[0])} in a row, by {andlist(f"{name(k)} ({andlist(when(r) for r in top if r[0] == k)})" for k in list(dict.fromkeys(r[0] for r in top))[:4])}."
    else:
        r = runs[0]
        s = f"{len({z[0] for z in runs})} {kind}{'s have' if len({z[0] for z in runs}) != 1 else ' has'} {got} {said}" + (f", {len(runs)} runs in all" if len(runs) > len({z[0] for z in runs}) else "") + f". The most recent: {name(r[0])}, {n(r)} in a row from {when(r)}."
    return {"sentence": s, "tables": [{"title": None, "cols": [kind.capitalize(), "In a row", "From", "To"], "rows": [[name(r[0]), str(n(r)), season_label(r[1]), season_label(r[2])] for r in runs[:q.get("limit", 400)]], "hl": [1], "shown": 25}], "notes": notes, "value": n(runs[0]) if q.get("most") else len(runs), "leader": name(runs[0][0]), "n": len(runs)}


def a_titles(q, S):
    """Team championships."""
    won = {(z[0], z[1]): (z[2], z[3], z[4], z[5]) for z in H["series"] if z[2] == "Finals"}
    T = book(S).titles
    lab = lambda t, y: team_then(t, y, "Baltimore Bullets")
    rival = {y: (team_then(FRANCHISE.get(l), y, l), z) for (y, r), (_, w, l, z) in won.items()}
    rows = [z for z in T if (not q.get("seasons") or q["seasons"][0] <= z[0] <= q["seasons"][1]) and (not q.get("team") or z[1] == q["team"])]
    begin({**q, "seasons": [max(1950, y) for y in q["seasons"]]} if q.get("seasons") else q, "ring")
    notes = [SOURCE, "Titles won in an earlier city or under an earlier name count for today’s team."]
    if q.get("run"):
        return in_a_row(q, rows, lambda z: z[1] or z[2], lambda k: "the " + TEAM.get(k, "Baltimore Bullets"), "championships", span(q), notes, "team", TEAM.get(q.get("team")))
    table = {"title": None, "cols": ["Season", "Champion", "Finals", "Beat"], "rows": [[season_label(y), lab(t, y), rival.get(y, ("", ""))[1], rival.get(y, ("", ""))[0]] for y, t, a in reversed(rows)], "shown": 15}
    if q.get("team"):
        n = TEAM[q["team"]]
        s = f"The {n} have won {len(rows)} championship{'s' * (len(rows) != 1)}{span(q)}" + ("." if len(rows) == 1 and q.get("seasons") and q["seasons"][0] == q["seasons"][1] else f": {years([z[0] for z in rows])}.") if rows else f"The {n} {'have never won a championship' if not q.get('seasons') else 'didn’t win the championship' + span(q)}."
        return {"sentence": s, "tables": [table] if rows else [], "notes": notes, "value": len(rows)}
    if q.get("most"):
        c = collections.Counter(TEAM.get(t, "Baltimore Bullets") for _, t, a in rows).most_common()
        pos = q.get("pos", 1)
        if pos > len(c):
            raise Unsure(f"Only {len(c)} teams have won a championship{span(q)}, so there is no number {pos}.", [str(pos)])
        n = c[pos - 1][1]
        who = [t for t, k in c if k == n]
        first = 1 + sum(k > n for _, k in c)
        s = f"The {andlist(who)} have the {({1: 'most', 2: 'second most', 3: 'third most'}.get(pos, f'number {pos} total of'))} championships{span(q)}: {n}."
        if pos > 1 and (first < pos or len(who) > 1):
            s = f"The {andlist(who)} are tied for {ordinal(first)} in championships{span(q)} with {n}" + (f", so no one is {ordinal(pos)} alone." if first < pos else ".")
        return {"sentence": s, "tables": [{"title": None, "cols": ["", "Team", "Titles"], "rows": [[str(1 + sum(k > v for _, k in c)), t, str(v)] for t, v in c], "hl": [2], "shown": 12}], "notes": notes, "value": n, "leader": who[0]}
    y, t, a = rows[-1]
    s = f"The {lab(t, y)} won the {season_label(y)} championship, beating the {rival[y][0]} {rival[y][1].replace('-', '–')}." if len(rows) == 1 or not q.get("seasons") else f"{len({z[1] for z in rows})} teams won the {len(rows)} championships{span(q)}, most recently the {lab(t, y)}."
    return {"sentence": s, "tables": [table], "notes": notes, "value": lab(t, y)}


GONE = {"CHS": "Chicago Stags", "STB": "St. Louis Bombers", "WSC": "Washington Capitols", "CLR": "Cleveland Rebels", "BLB": "Baltimore Bullets (1944–54)", "INO": "Indianapolis Olympians", "AND": "Anderson Packers", "SHE": "Sheboygan Red Skins"}
CODE = {"TRI": "Blackhawks", "NOH": "Hornets", "NOK": "Hornets", "BUF": "Braves", "SYR": "Nationals", "ROC": "Royals", "CIN": "Royals", "SEA": "SuperSonics", "CHP": "Packers", "CHZ": "Zephyrs", "BAL": "Bullets", "CAP": "Bullets", "WSB": "Bullets", "CHA": "Bobcats"}  # names since dropped
ROUND = {4: "the Finals", 3: "the conference finals", 2: "the second round", 1: "the first round"}


def series_words(q):
    return ("sweeps" if q.get("sweep") else f"{q['gn']}-game series" if q.get("gn") else "series") + {1: " won", 0: " lost"}.get(q.get("win"), "") + " in " + (ROUND.get(q.get("rnd")) or "the playoffs")


def his_series(q, S, side, name):
    """The playoff series one or more players took part in. A series counts for a player when he played in at least one of its games."""
    said, T, vals = [], [], []
    where = f" in {ROUND[q['rnd']]}" if q.get("rnd") else ""
    for p in q["players"]:
        c = S.cur()
        num = lambda t: int(t) if t.isdigit() else t
        met = {(s, num(t), num(o)) for s, t, o in c.execute("select distinct s,case when tid>0 then tid::varchar else tm end,case when oid>0 then oid::varchar else opp end from box where pid=? and ty=3", [p]).fetchall()}
        whole = {(s, FRANCHISE.get(t, t)) for s, t in c.execute("select distinct s,tm from old where pid=? and ty=3", [p]).fetchall()} - {(s, t) for s, t, _ in met}  # his box scores that spring are lost
        rows = []
        for y, rnd, label, w, l, score, games in H["series"]:
            for won, us, them in ((1, side(w), side(l)), (0, side(l), side(w))):
                if (y, us, them) not in met and (y, us) not in whole:
                    continue
                if q.get("seasons") and not q["seasons"][0] <= y <= q["seasons"][1] or q.get("rnd") and rnd != q["rnd"] or q.get("gn") and len(games) != q["gn"] or q.get("opp") and them not in q["opp"] or q.get("team") and us != q["team"] or "win" in q and won != q["win"]:
                    continue
                a, b = map(int, score.split("-"))
                if q.get("sweep") and b:
                    continue
                rows.append((y, rnd, label, w if won else l, l if won else w, a if won else b, b if won else a, won))
        rows.sort(reverse=True)
        n, W = S.names.by[p]["n"], sum(r[7] for r in rows)
        g, h = sum(r[5] for r in rows), sum(r[6] for r in rows)
        vals.append(f"{W}–{len(rows) - W}")
        said.append(f"{n} {f'won {W}' if q.get('win') == 1 else f'lost {len(rows)}' if q.get('win') == 0 else vals[-1]} (his team{'s' * (len({r[3] for r in rows}) > 1)} won {g} of the {g + h} games)" if rows else f"{n} never {['lost', 'won', 'played in'][q.get('win', 2)]} one")
        T += [[*([n] if len(q["players"]) > 1 else []), season_label(r[0]), r[2], name(r[3]), f"{'W' if r[7] else 'L'} {r[5]}–{r[6]}", name(r[4])] for r in rows]
    foe = f" against the {andlist(TEAM[z] for z in q['opp'])}" if q.get("opp") else ""
    kind = " that were sweeps" * bool(q.get("sweep")) + (f" that went {q['gn']} games" if q.get("gn") else "") + (f" for the {TEAM[q['team']]}" if q.get("team") else "")
    s = f"Series { {1: 'won', 0: 'lost'}.get(q.get('win'), 'record')}{where or ' in the playoffs'}{foe}{kind}{span(q)}: {'; '.join(said)}."
    return {"sentence": s, "tables": [{"title": None, "cols": [*(["Player"] if len(q["players"]) > 1 else []), "Season", "Round", "His team", "Result", "Against"], "rows": T, "shown": 20}] if T else [], "notes": [SOURCE, "A series counts when he played in at least one of its games."], "value": vals[0] if len(vals) == 1 else vals}


def a_series(q, S):
    """Playoff series: who beat whom, and in how many games."""
    side = lambda ab: FRANCHISE.get(ab, ab)
    name = lambda ab: CODE.get(ab) or TEAM.get(side(ab)) or GONE.get(ab, ab)
    if q.get("players"):
        return his_series(q, S, side, name)
    against = q["opp"] if "win" in q and not q.get("team") and len(q.get("opp") or []) > 1 else None
    if "win" in q and not q.get("team") and len(q.get("opp") or []) == 1:  # won against the Warriors: the ones they lost
        q = {**{k: v for k, v in q.items() if k != "opp"}, "team": q["opp"][0], "win": 1 - q["win"]}
    t, rivals = q.get("team"), q.get("opp")
    rows = []
    for y, rnd, label, w, l, score, games in H["series"]:
        if q.get("seasons") and not q["seasons"][0] <= y <= q["seasons"][1] or q.get("rnd") and rnd != q["rnd"] or q.get("gn") and len(games) != q["gn"]:
            continue
        won = side(w) == t
        if against and side(l if q["win"] else w) not in against:
            continue
        if t and t not in (side(w), side(l)) or "win" in q and t and won != bool(q["win"]) or rivals and side(l if won or not t else w) not in rivals and (t or side(w) not in rivals):
            continue
        a, b = map(int, score.split("-"))
        if q.get("sweep") and (b or a < 2):  # best of three, five or seven alike
            continue
        rows.append((y, rnd, label, w, l, a, b, max(g[0] for g in games), won))
    rows.sort(key=lambda r: r[7], reverse=True)
    where = f" in {ROUND[q['rnd']]}" if q.get("rnd") else ""
    foe = f" against the {andlist(TEAM[z] for z in rivals)}" if rivals else ""
    long = " that were sweeps" if q.get("sweep") else f" that went {q['gn']} games" if q.get("gn") else ""
    if not rows:
        return {"sentence": f"No playoff series{long or ' like that'}{where}{foe}{span(q)}" + (f" for the {TEAM[t]}." if t else "."), "tables": [], "notes": [SOURCE], "value": 0}
    r = rows[0]
    last = f"the {name(r[3])} beat the {name(r[4])} {r[5]}–{r[6]} in {ROUND[r[1]]} in {season_label(r[0])}"
    if len(rows) == 1 or not t:
        s = last[0].upper() + last[1:] + "." if len(rows) == 1 else f"{len(rows)} playoff series{long}{where}{foe}{span(q)}. The most recent: {last}."
    else:
        W, wins, n = sum(z[8] for z in rows), sum(z[5] if z[8] else z[6] for z in rows), sum(z[5] + z[6] for z in rows)
        s = f"The {TEAM[t]} {f'won {W}' if q.get('win') == 1 else f'lost {len(rows)}' if q.get('win') == 0 else f'won {W} and lost {len(rows) - W} of {len(rows)}'} playoff series{long}{where}{foe}{span(q)}, winning {wins} of the {n} games. The most recent: {last}."
    return {"sentence": s, "tables": [{"title": None, "cols": ["Season", "Round", "Won", "Games", "Lost"], "rows": [[season_label(z[0]), z[2], name(z[3]), f"{z[5]}–{z[6]}", name(z[4])] for z in rows], "shown": 20}], "notes": [SOURCE, "Earlier cities and names count for today’s team."], "value": len(rows)}
