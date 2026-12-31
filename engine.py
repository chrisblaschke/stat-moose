"""Turn play-by-play into per-game vectors for one player, split into normal and garbage time."""
import json, reasons
from pathlib import Path
import espn

S = {k: i for i, k in enumerate(espn.STATS)}
NS = len(S)
TAGS = json.loads((Path(__file__).parent / "tags.json").read_text())
ZONES = ["rim", "short", "mid", "three"]
# League constants use the same order as espn.league().


def zone(d, three):
    return 3 if three else 0 if d <= 3 else 1 if d < 10 else 2


def garbage_start(g, spans):
    """4th quarter, a big lead for the time left (Cleaning the Glass thresholds), at least one team down to two or fewer starters, and it never gets competitive again."""
    start = None
    for t0, t1, q, margin, starters, *_ in spans:
        if q != 4:
            start = None if q > 4 else start
            continue
        left = (4 * g.get("quarter", 720) - t0) / 60
        need = 25 if left > 9 else 20 if left > 6 else 10
        if abs(margin) >= need and starters <= 2:
            start = t0 if start is None else start
        elif t1 > t0:
            start = None
    return start


def walk(g):
    """Replay a game. Returns per-player stats/possessions/seconds and per-event lineups for normal (0) and garbage (1) time."""
    tids = list(g["teams"])
    home = next(t for t in tids if g["teams"][t]["home"])
    starters = {t: {p for p, v in g["players"].items() if v["t"] == t and v["st"]} for t in tids}
    on = {t: set(starters[t]) for t in tids}
    quarters = {}
    for e in g["ev"]:
        quarters.setdefault(e[2], []).append(e)
    steps, spans = [], []  # steps: (event, lineup snapshot); spans: time between events
    team_of = lambda p: g["players"][p]["t"] if p in g["players"] else None
    margin, score, foul = 0, (0, 0), None
    for q in sorted(quarters):
        duration = g.get("quarter", 720)
        q0 = (q - 1) * duration if q <= 4 else 4 * duration + (q - 5) * 300
        q1 = q0 + (duration if q <= 4 else 300)
        if q > 1:
            for t in tids:
                began, came = [], set()
                for e in quarters[q]:
                    if e[0] == "sub":
                        if team_of(e[4]) == t or team_of(e[5]) == t:
                            if e[5] and e[5] not in came and e[5] not in began:
                                began.append(e[5])
                            if e[4]:
                                came.add(e[4])
                    else:
                        extra = e[5] if e[0] in ("shot", "tov") else None
                        for p in (e[4], extra):
                            if p and team_of(p) == t and p not in came and p not in began:
                                began.append(p)
                rest = [p for p in sorted(on[t], key=lambda p: (-g["players"].get(p, {"min": 0})["min"], p)) if p not in began and p not in came]  # a fixed order: a bare set comes out differently in every process
                on[t] = set((began + rest)[:5])
        last = q0
        for e in quarters[q]:
            t = max(last, min(e[1], q1))
            snap = {k: frozenset(v) for k, v in on.items()}
            n = min(len(on[k] & starters[k]) for k in tids)
            if t > last:
                spans.append((last, t, q, margin, n, snap))
            last = t
            if e[0] == "ft" and foul and foul[1] == e[1]:
                snap = foul[0]  # free throws belong to whoever was on the floor for the foul
            elif e[0] not in ("ft", "sub"):
                foul = (snap, e[1])
            steps.append((e, snap, t))
            if e[0] == "sub" and team_of(e[4]):
                k = team_of(e[4])
                on[k].discard(e[5])
                on[k].add(e[4])
            if e[0] != "sub" or e[6] >= score[0] and e[7] >= score[1]:  # a substitution can still carry the score from before the free throws around it
                score = e[6], e[7]
            margin = score[0] - score[1]
        if q1 > last:
            spans.append((last, q1, q, margin, min(len(on[k] & starters[k]) for k in tids), {k: frozenset(v) for k, v in on.items()}))
    return home, steps, spans


def replay(g):
    home, steps, spans = walk(g)
    tids = list(g["teams"])
    gs = garbage_start(g, spans)
    seg = lambda t, before=False: int(gs is not None and (t > gs if before else t >= gs))
    pst = [{p: [0] * NS for p in g["players"]} for _ in (0, 1)]
    sec = [dict.fromkeys(g["players"], 0) for _ in (0, 1)]
    poss = [{p: [0, 0] for p in g["players"]} for _ in (0, 1)]  # own team, opponent
    tposs = [{t: 0 for t in tids} for _ in (0, 1)]
    lead = [[0, 0], [0, 0]]
    for t0, t1, q, m, n, snap in spans:
        k = seg(t0)
        lead[k][0] += m * (t1 - t0)
        lead[k][1] += t1 - t0
        for t in tids:
            for p in snap[t]:
                if p in sec[k]:
                    sec[k][p] += t1 - t0
    rows = []  # (segment, team, stat index, amount, lineup, player)
    ball, bq = None, None
    for e, snap, t in steps:
        kind, team, a, b = e[0], e[3], e[4], e[5]
        k = seg(t, True)
        q = e[2]
        if team not in g["teams"]:
            continue
        add = lambda tm, st, p=None, amt=1: rows.append((k, tm, S[st], amt, snap, p))
        other = next(x for x in tids if x != team)
        offense = None
        if kind == "shot":
            made, three, ast, blk = e[8:12]
            shooter = g["players"][a]["t"] if a in g["players"] else team
            opp = next(x for x in tids if x != shooter)
            offense = shooter
            if e[15] == "heave" and not made:
                a = None  # since 2025-26 a missed heave counts against the team, not the shooter
            add(shooter, "fga", a)
            if three:
                add(shooter, "f3a", a)
            if made:
                add(shooter, "fg", a)
                add(shooter, "pts", a, 3 if three else 2)
                if three:
                    add(shooter, "f3", a)
                if ast:
                    add(shooter, "ast", b)
            if blk:
                add(opp, "blk", b)
        elif kind == "ft":
            if not e[9]:
                offense = team
            add(team, "fta", a)
            if e[8]:
                add(team, "ft", a)
                add(team, "pts", a)
        elif kind == "reb":
            if a:
                add(team, "orb" if e[8] else "drb", a)
        elif kind == "tov":
            offense = team
            add(team, "tov", a)
            if b in g["players"] and g["players"][b]["t"] == other:
                add(other, "stl", b)
        elif kind == "pf":
            add(team, "pf", a)
        if offense and (offense != ball or q != bq):
            ball, bq = offense, q
            tposs[k][offense] += 1
            for tm in tids:
                for p in snap[tm]:
                    if p in poss[k]:
                        poss[k][p][0 if tm == offense else 1] += 1
    for k, tm, st, amt, snap, p in rows:
        if p in pst[k]:
            pst[k][p][st] += amt
    # The official box score is the truth for full-game totals; play-by-play only decides how much was garbage time.
    for p, v in g["players"].items():
        for i in range(NS):
            pst[1][p][i] = min(pst[1][p][i], v["b"][i])
            pst[0][p][i] = v["b"][i] - pst[1][p][i]
    return {"home": home, "steps": steps, "spans": spans, "gs": gs, "seg": seg, "pst": pst, "sec": sec, "poss": poss, "tposs": tposs, "lead": lead, "rows": rows}


POS = {"PG": 1, "SG": 2, "G": 1.5, "SF": 3, "GF": 2.5, "F": 3.5, "PF": 4, "FC": 4.5, "C": 5}
lerp = lambda a, b, x: a + (b - a) * (x - 1) / 4


def roles(games, tid):
    """Box Plus/Minus position and offensive role for every teammate, from all the games in the sample."""
    acc, tot = {}, {}
    for g in games:
        team = [v for v in g["players"].values() if v["t"] == tid]
        mins = sum(v["min"] for v in team) or 1
        ts = [sum(v["b"][i] for v in team) for i in range(NS)]
        for p, v in g["players"].items():
            if v["t"] != tid or not v["min"]:
                continue
            a = acc.setdefault(p, {"m": 0, "s": [0] * NS, "o": [0] * NS, "pos": POS.get(v["pos"], 3)})
            a["m"] += v["min"]
            for i in range(NS):
                a["s"][i] += v["b"][i]
                a["o"][i] += ts[i] * v["min"] / (mins / 5)
        for i in range(NS):
            tot[i] = tot.get(i, 0) + ts[i]
    tsa = lambda s: s[S["fga"]] + 0.44 * s[S["fta"]]
    ppa = tot[S["pts"]] / max(1, tsa(tot))
    raw = {}
    for p, a in acc.items():
        f = lambda *k: sum(a["s"][S[x]] for x in k) / max(1e-9, sum(a["o"][S[x]] for x in k))
        pos = 2.130 + 8.668 * f("orb", "drb") - 2.486 * f("stl") + 0.992 * f("pf") - 3.536 * f("ast") + 1.667 * f("blk")
        thr = lambda s: s[S["pts"]] - (ppa - 0.33) * tsa(s)
        role = 6 - 6.642 * f("ast") - 8.544 * thr(a["s"]) / max(1e-9, thr(a["o"]))
        w = a["m"]
        raw[p] = [w, (pos * w + a["pos"] * 50) / (w + 50), (role * w + 4 * 50) / (w + 50)]
    out = {p: [0, 0] for p in raw}
    W = sum(r[0] for r in raw.values()) or 1
    for j in (1, 2):
        c = 0
        for _ in range(12):
            c += 3 - sum(r[0] * min(5, max(1, r[j] + c)) for r in raw.values()) / W
        for p, r in raw.items():
            out[p][j - 1] = min(5, max(1, r[j] + c))
    return out


def raw_bpm(s, n, ppa, pos, role):
    x = lambda k: s[S[k]] / n * 100
    pts = x("pts") - (ppa - 1) * (x("fga") + 0.44 * x("fta"))
    r = (0.860 * pts + 0.389 * x("f3") + lerp(0.580, 1.034, pos) * x("ast") - 0.964 * x("tov") + lerp(0.613, 0.181, pos) * x("orb") + lerp(0.116, 0.181, pos) * x("drb")
         + lerp(1.369, 1.008, pos) * x("stl") + lerp(1.327, 0.703, pos) * x("blk") - 0.367 * x("pf") + lerp(-0.560, -0.780, role) * x("fga") + lerp(-0.246, -0.343, role) * x("fta"))
    return r - 0.818 * max(0, 3 - pos) / 2 + 2.774 * (role - 3) / 2


def bpm(g, r, tid, pid, role, net, pace, k):
    """Points above average per 100 for one player in one game, over normal time (k=0) or the whole game (k=None)."""
    segs = (0, 1) if k is None else (k,)
    mates = [p for p, v in g["players"].items() if v["t"] == tid]
    st = {p: [sum(r["pst"][s][p][i] for s in segs) for i in range(NS)] for p in mates}
    n = {p: sum(sum(r["poss"][s][p]) for s in segs) / 2 for p in mates}
    opp = next(t for t in g["teams"] if t != tid)
    tp = sum(r["tposs"][s][t] for s in segs for t in (tid, opp)) / 2
    if not n.get(pid) or not tp:
        return 0.0
    team = [sum(v[i] for v in st.values()) for i in range(NS)]
    ppa = team[S["pts"]] / max(1, team[S["fga"]] + 0.44 * team[S["fta"]])
    raw = {p: raw_bpm(st[p], n[p], ppa, *role.get(p, (3, 3))) for p in mates if n[p] >= 1}
    pts_against = sum(v["b"][S["pts"]] if k is None else r["pst"][0][p][S["pts"]] for p, v in g["players"].items() if v["t"] == opp)
    sign = 1 if g["teams"][tid]["home"] else -1
    lt = sum(r["lead"][s][1] for s in segs) or 1
    lead = sign * sum(r["lead"][s][0] for s in segs) / lt
    quality = (net.get(tid, 0) + net.get(opp, 0)) / 2 / pace * 100
    target = quality + (team[S["pts"]] - pts_against) / tp * 100 / 2 + 0.175 * lead
    return raw[pid] + (target - sum(raw[p] * n[p] / tp for p in raw)) / 5 if pid in raw else 0.0


def facts(g, r, pid):
    me = g["players"][pid]
    tid = me["t"]
    opp = next(t for t in g["teams"] if t != tid)
    segs = []
    for k in (0, 1):
        team = {t: [[0] * NS, [0] * NS] for t in (tid, opp)}  # on court, off court
        zones, made, ast = [0] * 4, [0] * 4, [0, 0, 0]
        misc = {"mk": 0, "un": 0, "step": 0, "dunk": 0}
        for s, tm, st, amt, snap, p in r["rows"]:
            if s == k:
                team[tm][0 if pid in snap[tid] else 1][st] += amt
        clutch = [0] * 9  # pts fga f3a fg f3 fta ft ast tov
        shots = []
        for e, snap, t in r["steps"]:
            if r["seg"](t, True) != k:
                continue
            left = 4 * g.get("quarter", 720) - t if e[2] <= 4 else 0
            late = e[2] > 4 or (e[2] == 4 and left <= 300)
            sc = e[6] - e[7]
            if e[0] in ("shot", "ft") and e[8]:  # score before this basket
                worth = (3 if e[9] else 2) if e[0] == "shot" else 1
                sc -= worth if (g["players"].get(e[4]) or {"t": e[3]})["t"] == r["home"] else -worth
            c = int(late and abs(sc) <= 5)
            if e[0] == "shot" and e[4] == pid and (e[15] != "heave" or e[8]):
                m, three, a = e[8], e[9], e[10]
                d, kind = e[14], e[15]
                z = zone(d, three)
                zones[z] += 1
                made[z] += m
                misc["mk"] += m
                misc["un"] += int(m and not a)
                misc["step"] += kind == "step"
                misc["dunk"] += int(m and kind == "dunk")
                if 0 <= e[12] <= 50 and -5 <= e[13] <= 40:
                    shots.append([e[12], e[13], m, three])
                if c:
                    for i, v in ((0, (3 if three else 2) * m), (1, 1), (2, three), (3, m), (4, m and three)):
                        clutch[i] += int(v)
            elif e[0] == "shot" and e[10] and e[5] == pid:
                ast[0] += 3 if e[9] else 2
                ast[1] += e[9]
                ast[2] += int(e[14] <= 3 and not e[9])
                clutch[7] += c
            elif e[0] == "ft" and e[4] == pid and c:
                clutch[0] += e[8]
                clutch[5] += 1
                clutch[6] += e[8]
            elif e[0] == "tov" and e[4] == pid:
                clutch[8] += c
        on, off = r["poss"][k][pid], [r["tposs"][k][tid] - r["poss"][k][pid][0], r["tposs"][k][opp] - r["poss"][k][pid][1]]
        segs.append({"p": r["pst"][k][pid], "sec": round(r["sec"][k][pid]), "tsec": sum(r["lead"][k][1:]), "on": [team[tid][0], team[opp][0], on], "off": [team[tid][1], team[opp][1], off],
                     "z": zones, "zm": made, "a": ast, "m": list(misc.values()), "c": clutch, "sh": shots})
    box, ran, (t0, t1) = 60 * g["players"][pid]["min"], sum(z["sec"] for z in segs), [round(z["tsec"]) for z in segs]
    if box and t0 + t1 and abs(ran - box) > 60:  # a missed substitution: the box score's minutes are right, mostly before 2006-07
        late = segs[1]["sec"] / ran if ran else float(any(segs[1]["p"]) and not any(segs[0]["p"]))
        b = min(round(box * late), t1)  # nobody plays longer than garbage time lasted
        if t0 + t1 >= 2850:  # nor than the rest of the game, when all of it is on record
            b = min(max(b, box - t0), t1)
        segs[0]["sec"], segs[1]["sec"] = box - b, b
    return segs


def exits(g, r, pid):
    """When he left for good: [minutes left, his team's margin then], and the longest second-half sit."""
    tid = g["players"][pid]["t"]
    sign = 1 if g["teams"][tid]["home"] else -1
    end = r["spans"][-1][1] if r["spans"] else 2880
    last, mar, c, sit = 0, 0, 1440, 0
    for t0, t1, q, m, n, snap in r["spans"]:
        if pid in snap[tid]:
            if t0 > c:
                sit = max(sit, t0 - c)
            last, mar = t1, sign * m
            c = max(c, t1)
    for t0, t1, q, m, *_ in r["spans"]:
        if t0 >= last:
            mar = sign * m
            break
    return [round((end - last) / 60, 1), mar, round(sit / 60, 1)]


def label_threes(g):
    """Some play-by-play (most of it 2016 to 2024) doesn't say that a missed three was a three. The box score has each player's count,
    so his longest unlabelled misses are marked until the two agree."""
    tried, far = {}, {}
    for e in g["ev"]:
        if e[0] == "shot" and e[4]:
            if e[9]:
                tried[e[4]] = tried.get(e[4], 0) + 1
            elif not e[8] and e[14] >= 22:
                far.setdefault(e[4], []).append(e)
    for p, es in far.items():
        short = g["players"][p]["b"][3] - tried.get(p, 0) if p in g["players"] else 0
        for e in sorted(es, key=lambda e: -e[14])[:max(short, 0)]:
            e[9] = 1


def piece(g, pid):
    """Everything one game says about one player, before the rest of the sample is known. Small enough to keep on disk, so a game is replayed once."""
    if not g["players"]:  # ESPN lost the box score of about 7% of games from 2012-13 to 2017-18, but still has their play-by-play
        import ask_data
        g = {**g, "players": ask_data.box_score(g)}
    me = g["players"].get(pid)
    if not me or not me["min"] and not any(me["b"]) or not g["final"] or any(int(t) > 30 for t in g["teams"]):
        return None
    label_threes(g)
    tid = me["t"]
    opp = next(t for t in g["teams"] if t != tid)
    r = replay(g)
    # roles() and bpm() need every teammate's line, but only the point total of the other team.
    mates = [p for p, v in g["players"].items() if v["t"] == tid]
    rest = [p for p, v in g["players"].items() if v["t"] == opp]
    total = lambda lines: [sum(v[i] for v in lines) for i in range(NS)]
    players = {p: {k: g["players"][p][k] for k in ("t", "min", "pos", "pm", "b")} for p in mates}
    players[pid].update(reasons.piece(g, pid, r["spans"]))
    players["opp"] = {"t": opp, "min": 0, "pos": "", "pm": 0, "b": total([g["players"][p]["b"] for p in rest])}
    slim = {"pst": [{**{p: r["pst"][k][p] for p in mates}, "opp": total([r["pst"][k][p] for p in rest])} for k in (0, 1)],
            "poss": [{p: r["poss"][k][p] for p in mates} for k in (0, 1)], "tposs": r["tposs"], "lead": r["lead"]}
    return {"g": {"id": g["id"], "date": g["date"], "teams": g["teams"], "players": players}, "r": slim, "pbp": bool(r["spans"]) and len(g["ev"]) > 150,
            "seg": facts(g, r, pid), "x": exits(g, r, pid) if r["spans"] else [0, 0, 0]}


def build(pid, picks, progress=lambda *_: None, got=None):
    """picks: [(season, event id, type)]. Returns the games ready for the page. got: pieces already loaded, by (player, event id)."""
    if got is None:
        import fast
        got, _ = fast.pieces({(s, e): [pid] for s, e, _ in picks}, progress)
    lg = espn.league()
    games, groups = [], {}
    for season, eid, ty in picks:
        z = got.get((pid, eid))
        if z:
            groups.setdefault((season, z["g"]["players"][pid]["t"]), []).append(z["g"])
            games.append((season, ty, z))
    role = {k: roles(v, k[1]) for k, v in groups.items()}
    nets = dict(zip({s for s, _ in groups}, espn.many(espn.team_net, [(s,) for s in {s for s, _ in groups}])))
    out = []
    tags = TAGS.get(pid, {})
    for season, ty, z in games:
        g, r = z["g"], z["r"]
        me, tid = g["players"][pid], g["players"][pid]["t"]
        opp = next(t for t in g["teams"] if t != tid)
        L = lg[str(season)] if str(season) in lg else lg[max(lg)]
        args = (g, r, tid, pid, role[season, tid], nets[season], L[14])
        mine, theirs = g["teams"][tid], g["teams"][opp]
        row = {"id": g["id"], "d": g["date"], "s": season, "ty": ty, "opp": theirs["abbr"], "h": mine["home"], "sc": [mine["pts"], theirs["pts"]], "tm": mine["abbr"],
               "pm": me["pm"] if any(p["pm"] for p in g["players"].values()) else None, "min": me["min"], "pbp": z["pbp"], "seg": z["seg"], "bpm": [round(bpm(*args, None), 2), round(bpm(*args, 0), 2)], "x": z["x"]}
        if not row["pbp"]:  # no play-by-play: fall back to the box score
            row["seg"][0]["p"], row["seg"][0]["sec"], row["seg"][1]["p"], row["seg"][1]["sec"] = me["b"], me["min"] * 60, [0] * NS, 0
        out.append(row)
    reasons.attach(pid, out, got, tags)
    return out
