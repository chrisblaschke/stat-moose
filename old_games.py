"""Builds local historical boxes for 1946-47 to 2002-03. The CC0 base is supplemented
with Basketball Reference logs when available; the combined table is not a CC0 release.
https://www.kaggle.com/datasets/eoinamoore/historical-nba-data-and-player-box-scores   Run once: uv run python old_games.py"""
import collections, datetime, gzip, json, re, urllib.request
import duckdb, pyarrow as pa, pyarrow.parquet as pq
import bref, espn

URL = "https://www.kaggle.com/api/v1/datasets/download/eoinamoore/historical-nba-data-and-player-box-scores/"
CODES = {"76ers": "PHI", "Tri-Cities Blackhawks": "TRI", "Braves": "BUF", "Bucks": "MIL", "Baltimore Bullets": "BAL", "Capital Bullets": "CAP", "Washington Bullets": "WSB", "Bulls": "CHI", "Cavaliers": "CLE", "Celtics": "BOS", "San Diego Clippers": "SDC", "Los Angeles Clippers": "LAC",
         "Vancouver Grizzlies": "VAN", "Memphis Grizzlies": "MEM", "Milwaukee Hawks": "MLH", "St. Louis Hawks": "STL", "Atlanta Hawks": "ATL", "Heat": "MIA", "Hornets": "CHH", "New Orleans Hornets": "NOH", "New Orleans Jazz": "NOJ", "Utah Jazz": "UTA", "Kansas City-Omaha Kings": "KCO", "Kansas City Kings": "KCK", "Sacramento Kings": "SAC", "Knicks": "NYK",
         "Minneapolis Lakers": "MNL", "Los Angeles Lakers": "LAL", "Magic": "ORL", "Mavericks": "DAL", "Nationals": "SYR", "New York Nets": "NYN", "New Jersey Nets": "NJN", "Nuggets": "DEN", "Pacers": "IND", "Packers": "CHP", "Ft. Wayne Zollner Pistons": "FTW", "Detroit Pistons": "DET", "Raptors": "TOR", "San Diego Rockets": "SDR", "Houston Rockets": "HOU",
         "Rochester Royals": "ROC", "Cincinnati Royals": "CIN", "Spurs": "SAS", "Suns": "PHO", "SuperSonics": "SEA", "Timberwolves": "MIN", "Trail Blazers": "POR", "Philadelphia Warriors": "PHW", "San Francisco Warriors": "SFW", "Golden State Warriors": "GSW", "Wizards": "WAS", "Zephyrs": "CHZ"}
COLS = {"mp": "numMinutes", "trb": "reboundsTotal", "fg": "fieldGoalsMade", "fga": "fieldGoalsAttempted", "fg3": "threePointersMade", "fg3a": "threePointersAttempted", "ft": "freeThrowsMade", "fta": "freeThrowsAttempted", "orb": "reboundsOffensive", "drb": "reboundsDefensive",
        "ast": "assists", "stl": "steals", "blk": "blocks", "tov": "turnovers", "pf": "foulsPersonal", "pts": "points", "pm": "plusMinusPoints"}
STATS = ["mp", "trb", *bref.KEYS]
SINCE = {"mp": 1952, "trb": 1951, "fg3": 1980, "fg3a": 1980, "orb": 1974, "drb": 1974, "stl": 1974, "blk": 1974, "tov": 1978, "pm": 1997}


def source(name):
    p = espn.CACHE / "source" / name
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(URL + name, p.with_suffix(".part"))
        p.with_suffix(".part").rename(p)
    return str(p)


def code(t):
    return CODES.get(t) or CODES.get(t.split(" ", 1)[1]) or CODES.get(t.split(" ", 2)[-1])


def players(c, official):
    """{(source's person id, season): Basketball-Reference id}. Name, playing years and birthday settle most. The published totals settle the rest, and
    overrule a name: the source files some players under a namesake, and when points, baskets and free throws are exactly one teammate's, it is him."""
    ix, by_name, by_birth = bref.index(), collections.defaultdict(list), collections.defaultdict(list)
    for r in ix.values():
        by_name[bref.fold(r[1])].append(r)
        by_birth[r[4]].append(r)
    born = dict(c.execute(f"select personId,left(birthDate,10) from read_csv('{source('Players.csv')}',all_varchar=true)").fetchall())
    career = {}
    for pid, f, l, a, z in c.execute("select personId,any_value(firstName),any_value(lastName),min(s),max(s) from p group by 1").fetchall():
        fits = lambda r: r[2] <= a + 1 and r[3] >= z - 1
        hits = [r for r in by_name.get(bref.fold(f"{f} {l}"), []) if fits(r)]
        if len(hits) != 1 and born.get(pid):
            same = [r for r in by_birth.get(born[pid], []) if fits(r)]
            hits = [r for r in same if r in hits or bref.fold(r[1]).split()[-1:] == bref.fold(l).split()[-1:]] or hits
        career[pid] = hits[0][0] if len(hits) == 1 else None
    exact, squad = collections.defaultdict(list), collections.defaultdict(set)
    for (s, y, ty), t in official.items():
        exact[y, ty, t["pts"], t["fg"], t["ft"]].append(s)
        for club in t["teams"]:
            squad[y, club].add(s)
    seasons, names = collections.defaultdict(dict), {}  # what the source has under each person: {(person, season): {type: (points, games, baskets, free throws, teams)}}
    for pid, y, ty, name, pts, fg, ft, n, clubs in c.execute("""select personId,s,ty,any_value(firstName||' '||lastName),coalesce(sum(pts),0),sum(fg),sum(ft),count(*) filter(mp>0 or pts>0 or fga>0 or trb>0 or ast>0 or pf>0),list(distinct team)
      from p where (mp is not null or pts>0) and d not in (select unnest(?)) group by 1,2,3 order by 1,2,3""", [sorted({d for d, _ in bref.TIEBREAKERS})]).fetchall():
        seasons[pid, y][ty], names[pid, y] = (pts, n, fg, ft, {code(t) for t in clubs}), name

    def breaks(k, s):
        """Whether his published season is too small for these games: more games, more points, or a team he wasn't on."""
        return any(not (t := official.get((s, k[1], ty))) or n > t["games"] or pts > t["pts"] + 1 + n // 40 or not clubs & t["teams"] for ty, (pts, n, _, _, clubs) in seasons[k].items())

    def fit(k, s):
        """How well these games match a published player's season and playoffs together. One matching total can't outweigh another that's far off."""
        total = 0
        for ty, (pts, n, fg, ft, clubs) in seasons[k].items():
            t = official.get((s, k[1], ty))
            total += pts + 10 * n - 3 * (abs(pts - t["pts"]) + 10 * abs(n - t["games"])) if t and clubs & t["teams"] else -(pts + 10 * n + 1)
        return total
    offers, words = [], lambda name: set(bref.fold(name).split())
    for k, types in seasons.items():
        pid, y = k
        there = lambda s: s and ((s, y, 2) in official or (s, y, 3) in official)
        mine = career[pid] if there(career[pid]) else None
        same = {s for ty, (pts, n, fg, ft, clubs) in types.items() if pts >= 20 and ty == min(types) for s in exact[y, ty, pts, fg, ft]}
        kin = {s for *_, clubs in types.values() for club in clubs for s in squad[y, club] if words(names[k]) & words(ix[s][1])} if not mine else set()
        whole = lambda s: all((t := official.get((s, y, ty))) and (pts, n, fg, ft) == (t["pts"], t["games"], t["fg"], t["ft"]) for ty, (pts, n, fg, ft, _) in types.items())
        offers += [(0 if whole(s) else 1 if s == mine and not breaks(k, s) else 2 if s != mine else 3, -fit(k, s), k, s) for s in ({mine} if mine else set()) | {s for s in same | kin if not breaks(k, s)}]
    out, taken = {}, {}
    for *_, k, s in sorted(offers):  # everything exact, then his name, then the closest totals; one person for one player-season
        if k not in out and (s, k[1]) not in taken:
            out[k], taken[s, k[1]] = s, k
    known, usual = set(), collections.defaultdict(collections.Counter)
    for (pid, y), s in out.items():
        usual[pid][s] += 1
    for k in seasons:  # a player known by another name in most seasons is still him in one where a game is off
        s = usual[k[0]].most_common(1)[0][0] if usual[k[0]] else None
        if k not in out and s and not career[k[0]] and (s, k[1]) not in taken and fit(k, s) > 0:
            out[k], taken[s, k[1]] = s, k
            known.add(k)
        elif k not in out and s is None and (mate := taken.get((career[k[0]], k[1]))) and names[mate] == names[k]:  # the rest of his season, under a second id
            both = {ty: [sum(t[ty][i] for t in (seasons[k], seasons[mate]) if ty in t) for i in (0, 1)] for ty in seasons[k]}
            if all(pts <= official[career[k[0]], k[1], ty]["pts"] and n <= official[career[k[0]], k[1], ty]["games"] for ty, (pts, n) in both.items()):
                out[k] = career[k[0]]
    lost = sorted(((sum(t[1] for t in types.values()), names[k], k[1]) for k, types in seasons.items() if k not in out), reverse=True)
    lost = [x for x in lost if x[0]]
    print(len(out), "player-seasons matched,", sum(s != career[k[0]] for k, s in out.items()), "of them by totals or team.", len(lost), "not matched:", lost[:12])
    wrong = [(names[k], k[1], s) for k, s in out.items() if s != career[k[0]] and k not in known and breaks(k, s)]
    assert not wrong, wrong
    return out


def published(y, ty):
    """{player: season totals}. A traded player's combined row comes first."""
    out = {}
    for d in bref.table(bref.soup(f"{'playoffs' if ty == 3 else 'leagues'}/{'BAA' if y < 1950 else 'NBA'}_{y}_totals.html"), "totals_stats"):
        m = re.search(r"/players/./([\w.']+)\.html", d.get("@name_display", d.get("@player", "")))
        if m:
            t = out.setdefault(m[1], {k: bref.num(d.get(k)) for k in STATS} | {"games": bref.num(d.get("games", d.get("g"))), "teams": set()})
            t["teams"].add(d.get("team_name_abbr", d.get("team_id")))
    return out


def errors(rs, tot, y):
    """The stats that don't add up to the published season. Allowed: 1 for every 40 games, and a tenth of a minute per game, or the seconds the source drops from 1996-97 on."""
    if tot["games"] != len(rs):
        return ["games"]
    def off(k):
        if tot[k] is None:
            return True
        short = tot[k] - sum(r[k] or 0 for r in rs)
        if k == "mp" and y >= 1997 and 0 <= short <= len(rs) and all(r["mp"] is not None for r in rs):
            return False  # the source drops the seconds in these seasons, up to a minute a game
        return abs(short) > (len(rs) * 0.1 if k == "mp" else len(rs) // 40)
    return [k for k in STATS if y >= bref.SINCE.get(k, 0) and off(k)]


def saved_logs():
    """{(player, season): Basketball-Reference rows} for every log already read."""
    names = [re.fullmatch(r"(.+)-(\d{4})-v\d+", p.stem) for p in (espn.CACHE / "br/log").glob(f"*-v{bref.VERSION}.gz")]
    names += [re.fullmatch(r"players_\w_(.+)_gamelog_(\d{4})", p.name.split(".html")[0]) for p in (espn.CACHE / "ask/br").glob("players_*_gamelog_*")]
    keys = sorted({(m[1], int(m[2])) for m in names if m and int(m[2]) <= bref.PBP})
    return {k: rows for k in keys if (rows := bref.page_log(*k))}


def one_name_each(rows, logs):
    """Give each real game one id, date, home team, score and overtime count. The source lists some games twice, a day or two apart, and gets some of these
    wrong. The same teams on one date are one game. Within two days they are too, if the score and the players' own lines match. Basketball-Reference's
    version wins where any log has it, except that it names a home team by the alphabet when the floor was neutral."""
    day = lambda d: datetime.date.fromisoformat(d).toordinal()
    pair = lambda r: tuple(sorted([r["tm"], r["opp"]]))
    line = lambda r: (r["pts"], r["fg"], r["ft"])
    known, seen, moved = collections.defaultdict(dict), collections.defaultdict(list), 0
    for (s, _), log in logs.items():
        for r in log:
            g = known[pair(r)].setdefault(r["id"], {"id": r["id"], "d": f"{r['id'][:4]}-{r['id'][4:6]}-{r['id'][6:8]}", "ot": r["ot"], "ty": r["ty"], "home": None, "lines": {}, r["tm"]: r["sc"][0], r["opp"]: r["sc"][1]})
            g["home"] = r["opp"] if not r["h"] else r["tm"] if r["id"][9:] == r["tm"] != min(r["tm"], r["opp"]) else g["home"]  # else it could be a neutral floor
            g["lines"][s] = line(r)
    for r in rows:
        seen[pair(r), r["d"]].append(r)
    match = {}
    for (p, d), rs in sorted(seen.items(), key=lambda x: x[0][1]):
        facts = collections.Counter((r["us"], r["them"], r["tm"], r["ot"], r["ty"], r["tm"] if r["h"] else r["opp"]) for r in rs)
        us, them, tm, ot, ty, home = facts.most_common(1)[0][0]
        score = {tm: us, next(t for t in p if t != tm): them}
        lines = {r["slug"]: line(r) for r in rs}

        def same(g):
            gap = abs(day(g["d"]) - day(d))
            both = [x for x in lines if x in g["lines"]]
            return gap == 0 or gap <= 2 and all(g[t] == score[t] for t in p) and sum(lines[x] == g["lines"][x] for x in both) * 2 >= len(both)
        near = sorted((abs(day(g["d"]) - day(d)), g["id"]) for g in known[p].values() if same(g))
        if near:
            g = known[p][near[0][1]]
            g["home"] = g["home"] or home
            g["lines"] = {**lines, **g["lines"]}
        else:
            gid = d.replace("-", "") + "0" + home
            g = known[p][gid] = {"id": gid, "d": d, "ot": ot, "ty": ty, "home": home, "lines": lines, **score}
        match[p, d] = g
    ids = collections.defaultdict(set)
    for r in rows:
        ids[r["slug"], r["d"]].add(r.pop("pid"))
    assert not (two := [k for k, v in ids.items() if len(v) > 1]), f"two source players on one date for {two[:9]}"
    out, club = {}, collections.Counter((r["slug"], r["s"], r["tm"]) for r in rows)
    for r in sorted(rows, key=lambda r: -club[r["slug"], r["s"], r["tm"]]):  # listed for two teams on one day: his usual one is right
        g = match[pair(r), r["d"]]
        moved += g["id"] != r["id"]
        r.update(id=g["id"], d=g["d"], ot=g["ot"], ty=g["ty"], h=g["home"] == r["tm"], us=g[r["tm"]], them=g[r["opp"]])
        out.setdefault((r["slug"], r["d"]), r)
    print(moved, "rows moved to another id,", len(rows) - len(out), "listed twice")
    return list(out.values()), {(p, g["id"]): g["home"] for p, gs in known.items() for g in gs.values() if g["home"]}


def settle(rows, logs, homes, official):
    """Check every season against its published totals. Where one fails, use his Basketball-Reference log game by game if we have it, else list what fails.
    ok_games and ok_<stat> on every row say whether his games are all there and that stat adds up, whatever the source. br marks rows from his log."""
    mine, out, bad, no, tally = collections.defaultdict(list), [], {}, {}, collections.defaultdict(collections.Counter)
    for r in rows:
        mine[r["slug"], r["s"], r["ty"]].append(r)
    for s, y, ty in sorted({**mine, **official}):
        rs, tot, t = mine.get((s, y, ty), []), official.get((s, y, ty)), tally[f"{(y - 1) // 10 * 10}s"]
        if not tot:  # he didn't play that season: someone with the same name did
            t["not his"] += 1
            continue
        wrong = errors(rs, tot, y)
        t["seasons"] += 1
        t["fail"] += bool(wrong)
        t.update(wrong)
        for r in rs:
            for k in STATS:
                if r[k] is None and y >= bref.SINCE.get(k, 0) and "games" not in wrong and k not in wrong:
                    r[k] = 0  # the rest already add up to the total
        log = [r for r in logs.get((s, y), []) if r["ty"] == ty and r["tm"] in bref.teams(y, 2)] if wrong else []  # the log can include his ABA games
        far = lambda rows: 10 * abs(len(rows) - tot["games"]) + abs(sum(r["pts"] or 0 for r in rows) - tot["pts"])
        log, turned = bref.trim(log, tot["games"]), False
        if log and len(log) > tot["games"]:
            turned, log = True, []  # it has games the season doesn't
        if log:
            new = bref.adopt(log, rs)
            have = {r["d"] for r in new}
            better = [{**dict.fromkeys(COLS), **r, "slug": s, "s": y, "us": r["sc"][0], "them": r["sc"][1], "br": True, "h": homes.get((tuple(sorted([r["tm"], r["opp"]])), r["id"]), r["id"][9:]) == r["tm"]} if "sc" in r else r for r in new + [r for r in rs if r["d"] not in have][:max(0, int(tot["games"]) - len(new))]]
            if len(rs) <= tot["games"] and far(better) > far(rs):
                turned, left = True, wrong  # it is further from the published season than what we had
            else:
                rs, wrong = better, errors(better, tot, y)
                t["fixed"] += 1
                left = []  # his own page has nothing better
        else:
            left = wrong
        if len(rs) > tot["games"]:
            rs, wrong = [], ["games"]  # someone else's games are mixed in, and nothing says which
            left = wrong
        if turned and rs:  # never look at that page again. With nothing else to show, the page may still use it, under the published totals
            t["log refused"] += 1
            no.setdefault(s, {})[f"{y}-{ty}"] = [] if "games" in wrong else [k for k in wrong if k != "pts"]
        elif left:
            bad.setdefault(s, {})[f"{y}-{ty}"] = left
        for r in rs:
            r.setdefault("br", False)
            r["ok_games"] = "games" not in wrong
            for k in STATS:
                r["ok_" + k] = y >= bref.SINCE.get(k, 0) and not {"games", k} & set(wrong)
        out += rs
    for name, what in (("gaps", bad), ("refused", no)):
        (bref.SEED / f"{name}.json.gz").write_bytes(gzip.compress(json.dumps(what, separators=(",", ":")).encode(), mtime=0))
    print("player-seasons (regular season and playoffs apart) whose games don't add up, before and after using Basketball-Reference logs:")
    for d, t in sorted(tally.items()):
        print(f"  {d}: {t['fail']} of {t['seasons']} fail, {t['fail'] - t['fixed']} left.", ", ".join(f"{k} {n}" for k, n in t.most_common() if k not in ("seasons", "fail", "fixed")))
    return out


def complete(official):
    """data/complete.parquet: for each season, type and stat, whether every published player is there and adds up, and who isn't."""
    ix, got, out = bref.index(), {}, []
    flags = ["ok_games", *("ok_" + k for k in STATS)]
    for s, y, ty, n, *ok in duckdb.sql(f"select slug,s,ty,count(*),{','.join(f'bool_and({k})' for k in flags)} from '{bref.SEED / 'games.parquet'}' group by 1,2,3").fetchall():
        got[s, y, ty] = n, dict(zip(["games", *STATS], ok))
    for y in range(1947, bref.PBP + 1):
        for ty in (2, 3):
            men = {s: t for (s, a, b), t in official.items() if (a, b) == (y, ty)}
            for k in ["games", *STATS]:
                if y < bref.SINCE.get(k, 0):
                    out.append({"s": y, "ty": ty, "stat": k, "complete": False, "players": len(men), "players_missing": None, "games": None, "games_missing": None, "missing": "not recorded"})
                    continue
                off = [s for s in men if not got.get((s, y, ty), (0, {}))[1].get(k)]
                short = {s: int(men[s]["games"]) - (got.get((s, y, ty), (0,))[0] if k == "games" else 0) for s in off}  # games he lacks; for a stat, games it can't be trusted in
                off.sort(key=lambda s: -(men[s][k if k != "games" else "pts"] or 0))
                out.append({"s": y, "ty": ty, "stat": k, "complete": not off, "players": len(men), "players_missing": len(off), "games": int(sum(t["games"] for t in men.values())), "games_missing": sum(abs(n) for n in short.values()), "missing": ", ".join(f"{ix[s][1]} ({s})" for s in off)})
    pq.write_table(pa.Table.from_pylist(out), bref.SEED / "complete.parquet", compression="zstd")
    print("complete seasons by decade, regular season (of 10; share of player-games missing or not adding up):")
    for d in range(1940, 2010, 10):
        ten = [r for r in out if r["ty"] == 2 and (r["s"] - 1) // 10 * 10 == d]
        cell = lambda k: (rs := [r for r in ten if r["stat"] == k and r["games"]]) and f"{k} {sum(r['complete'] for r in rs)}/{len(rs)} ({sum(r['games_missing'] for r in rs) / sum(r['games'] for r in rs):.1%})"
        print(f"  {d}s:", ", ".join(c for k in ["games", *STATS] if (c := cell(k))))


def team_sums():
    """Every team's players must add up to the team: points to the final score, rebounds and assists to the source's team line. Names who is behind each miss."""
    f, ix = bref.SEED / "games.parquet", bref.index()
    lost = collections.defaultdict(list)
    for y, ty, names in duckdb.sql(f"select s,ty,missing from '{bref.SEED / 'complete.parquet'}' where stat='pts' and players_missing>0").fetchall():
        for s in re.findall(r"\(([\w.']+)\)", names):
            lost[y, ty].append(s)
    official = {(y, ty): published(y, ty) for y in range(1955, bref.PBP + 1) for ty in (2, 3)}
    tally, causes, puzzles = collections.Counter(), collections.Counter(), []
    for gid, y, ty, tm, us, pts in duckdb.sql(f"select id,s,ty,tm,any_value(us),sum(pts) from '{f}' where s>=1955 group by 1,2,3,4").fetchall():
        d = f"{(y - 1) // 10 * 10}s"
        tally[d, "all"] += 1
        if pts != us:
            who = [s for s in lost[y, ty] if tm in official[y, ty][s]["teams"]]
            tally[d, "off"] += 1
            tally[d, "named"] += bool(who)
            causes.update(who)
            if not who:
                puzzles.append((gid, tm, int(us), int(pts)))
    print("team games since 1954-55 whose players' points don't add up to the score:")
    for d in sorted({d for d, _ in tally}):
        print(f"  {d}: {tally[d, 'off']} of {tally[d, 'all']}; {tally[d, 'named']} have a teammate who is missing or doesn't add up, {tally[d, 'off'] - tally[d, 'named']} don't")
    print("  most often:", ", ".join(f"{ix[s][1]} {n}" for s, n in causes.most_common(12)))
    print("  the rest (game, team, score, players' sum):", puzzles[:8])
    for k, col in (("trb", "reboundsTotal"), ("ast", "assists")):
        n = team_line(f, k, col)
        print(f"team games whose {k} differ from the source's team line (of those with one; and with every player adding up over the season):", n)


def team_line(f, k, col):
    want = {(d, code(t)): v for d, t, v in duckdb.sql(f"select left(gameDateTimeEst,10),teamCity||' '||teamName,try_cast({col} as double) from read_csv('{source('TeamStatistics.csv')}',all_varchar=true) where left(gameDateTimeEst,10) between '1954-09-01' and '2003-08-01'").fetchall() if v and code(t)}
    out = collections.defaultdict(lambda: [0, 0, 0])
    for y, d, tm, v, ok in duckdb.sql(f"select s,d,tm,sum({k}),bool_and(ok_{k}) from '{f}' where s>=1955 group by 1,2,3 having count(*)=count({k})").fetchall():
        w = want.get((d, tm))
        if w:
            o = out[f"{(y - 1) // 10 * 10}s"]
            o[0] += 1
            o[1] += w != v
            o[2] += w != v and ok
    return {d: f"{b} of {a}, {c}" for d, (a, b, c) in sorted(out.items())}


def check(official):
    """What the finished file must get right."""
    q = lambda sql: duckdb.sql(sql.replace("GAMES", f"'{bref.SEED / 'games.parquet'}'")).fetchall()
    bad = 0
    def say(ok, *text):
        nonlocal bad
        bad += not ok
        print("ok  " if ok else "FAIL", *text)
    nba = {(y, t) for y in range(1947, bref.PBP + 1) for t in bref.teams(y, 2)}
    say(not (x := [r for r in q("select distinct s,tm from GAMES union select distinct s,opp from GAMES") if r not in nba]), "only NBA teams", x[:5])
    say(not (x := q("select slug,id from GAMES group by 1,2 having count(*)>1 union all select slug,d from GAMES group by 1,2 having count(*)>1 and not bool_and(br)")), "one row per player and game, and two on a date only where his log has both", x[:5])
    say(not (x := q("select id from GAMES group by 1 having count(distinct d)>1 or count(distinct least(tm,opp)||greatest(tm,opp))>1 or count(distinct us+them)>1 or count(distinct ot)>1 or count(distinct case when h then tm else opp end)>1 or count(distinct ty)>1")), "each id is one game: date, teams, score, overtime", len(x), x[:5])
    twice = "select a.id,b.id,count(*),count(*) filter(a.pts=b.pts and a.fg=b.fg and a.ft=b.ft) from GAMES a join GAMES b on a.slug=b.slug and a.tm=b.tm and a.opp=b.opp and a.us=b.us and a.them=b.them and cast(b.d as date)-cast(a.d as date) between 1 and 2 group by 1,2"
    say(not (x := [r for r in q(twice) if r[3] * 2 >= r[2]]), "no game twice within two days", x[:5])
    say(q("select count(distinct id) from GAMES where id in ('196901160ATL','196901170ATL') and tm='PHO'")[0][0] == 2, "Phoenix lost 107-112 in Atlanta two nights running, and both games are there")
    say(q("select h from GAMES where slug='chambwi01' and pts=100") == [(True,)], "Wilt's 100-point game was a Warriors home game")
    say(q("select mp from GAMES where slug='askinke01' and d='1996-12-29'") == [(48,)] and q("select count(*) from GAMES where not br and mp<>round(mp)")[0][0] <= 3, "minutes are the source's own whole numbers, except the 3 it has with seconds")
    say(q("select count(*) from GAMES where slug='johnsra01' and s=1951")[0][0] >= 46, "Ralph Johnson keeps his own 1950-51 games")
    broken = "select slug,s,ty,sum(pts) from GAMES where not br group by all having count(*)>1"
    over = [(s, y, ty, int(p), t["pts"]) for s, y, ty, p in q(broken) if (t := official.get((s, y, ty))) and p > t["pts"] + 2]
    print("     seasons with more points than published, all marked unreliable:", len(over), over[:6])
    many = [(s, y, ty, n, int(t["games"])) for s, y, ty, n in q("select slug,s,ty,count(*) from GAMES group by all") if not (t := official.get((s, y, ty))) or n > t["games"]]
    say(not many, "nobody has more games than published, in any of", q("select count(*) from (select distinct slug,s,ty from GAMES)")[0][0], "player-seasons", many[:5])
    say(not q("select slug,s,ty from GAMES where ok_pts group by all having count(distinct ok_pts)>1") and not [x for x in over if q(f"select 1 from GAMES where slug='{x[0]}' and s={x[1]} and ty={x[2]} and ok_pts limit 1")], "none of those is marked complete")
    say(q("select count(*),sum(pts) from GAMES where slug='myerspe01' and s=1994")[0] == (92, 720), "Pete Myers has 92 games and 720 points in 1993-94")
    say(not q("select 1 from GAMES where slug='chambwi01' and s=1962 and ty=2 and ok_trb and (select sum(trb) from GAMES where slug='chambwi01' and s=1962 and ty=2)<>2052"), "a stat that doesn't add up is never marked ok")
    say(q("select count(*),sum(pts) from GAMES where slug='greerha01' and s=1963 and ty=3")[0][0] == 5, "Hal Greer has 5 playoff games in 1963")
    say(q("select count(*),count(blk),sum(blk) from GAMES where slug='brooksc01' and s=1990 and ty=2")[0] == (72, 72, 0), "Scott Brooks has 72 games with 0 blocks in 1989-90")
    say(q("select count(*),coalesce(sum(pts),0) from GAMES where slug='davismo01' and s=1981")[0] in ((2, 3), (0, 0)), "Monti Davis has 2 games and 3 points in 1980-81, or none")
    say(not q("select 1 from GAMES where slug='tuckeal01' and s=1971 and tm not in ('CHI','BAL')"), "Al Tucker has no ABA games")
    say(q("select id,opp from GAMES where slug='cousybo01' and d='1955-11-12'") == [("195511120NYK", "NYK")], "Cousy played New York on 1955-11-12")
    have, want = dict(((s, ty), n) for s, ty, n in q("select s,ty,count(distinct id) from GAMES group by 1,2")), {}
    for y in range(1947, bref.PBP + 1):
        for ty in (2, 3):
            want[y, ty] = sum(t[0] or 0 for t in bref.teams(y, ty).values()) / 2
    print("     games by season that differ from the schedule (ours, published):", {f"{y}{'p' if ty == 3 else ''}": (have.get((y, ty), 0), int(n)) for (y, ty), n in want.items() if have.get((y, ty), 0) != n})
    return bad


def main():
    c = duckdb.connect()
    num = ",".join(f"try_cast({v} as double) {k}" for k, v in COLS.items())
    c.execute(f"""create table p as select personId,firstName,lastName,gameId,left(gameDateTimeEst,10) d,year(cast(left(gameDateTimeEst,10) as date))+(month(cast(left(gameDateTimeEst,10) as date))>8)::int s,
      if(gameType='Playoffs',3,2) ty,playerteamCity||' '||playerteamName team,opponentteamCity||' '||opponentteamName opp,home='1' h,{num}
      from read_csv('{source('PlayerStatistics.csv')}',all_varchar=true) where gameType in ('Playoffs','Regular Season') and left(gameDateTimeEst,10)<'2003-08-01'""")
    score = {(g, t): (int(float(a)), int(float(b))) for g, t, a, b in c.execute(f"select gameId,teamCity||' '||teamName,teamScore,opponentScore from read_csv('{source('TeamStatistics.csv')}',all_varchar=true) where left(gameDateTimeEst,10)<'2003-08-01' and teamScore is not null and opponentScore is not null").fetchall()}
    official = {(s, y, ty): t for y in range(1947, bref.PBP + 1) for ty in (2, 3) for s, t in published(y, ty).items()}
    slugs = players(c, official)
    cur = c.execute("select * from p")
    names, sides = [x[0] for x in cur.description], collections.defaultdict(list)
    for r in cur.fetchall():
        r = dict(zip(names, r))
        sides[r["gameId"], r["team"]].append(r)
    rows = []
    for (gid, team), rs in sides.items():
        y, sc = rs[0]["s"], score.get((gid, team))
        if not sc or not code(team) or not code(rs[0]["opp"]) or (rs[0]["d"], code(team)) in bref.TIEBREAKERS:
            continue
        # The source writes 0 for "not recorded". A whole team with none of something means it wasn't written down.
        both = rs + sides.get((gid, rs[0]["opp"]), [])
        blank = {k for k in COLS if y < SINCE.get(k, 0) or y < 1990 and k not in ("fg3", "fg3a") and not any(x[k] for x in (both if k == "blk" else rs))}
        mins = max(sum(x["mp"] or 0 for x in side) for side in (rs, sides.get((gid, rs[0]["opp"]), [])))  # the better-covered side, so both get the same overtime
        for r in rs:
            s = slugs.get((r["personId"], y))
            did = sum(abs(r[k] or 0) for k in ("fga", "fta", "ast", "stl", "blk", "tov", "pf")) + (r["trb"] or 0)
            brief = y >= 1997 and r["mp"] == 0 and did < 4  # under a minute: these seasons' minutes come without their seconds, and a blank means he sat out
            if not s or not brief and not r["mp"] and not any(r[k] for k in COLS if k not in ("mp", "pm")):
                continue  # did not play
            v = {k: None if k in blank else r[k] for k in COLS}
            if v["mp"] == 0 and not brief: v["mp"] = None
            if y < 1990:  # one man's line can have gaps too
                if v["fga"] is not None and v["fga"] < r["fg"]: v["fga"] = None
                if v["fta"] is not None and v["fta"] < r["ft"]: v["fta"] = None
                if v["trb"] is not None and v["trb"] < (r["orb"] or 0) + (r["drb"] or 0): v["trb"] = None
            home, away = (code(team), code(r["opp"])) if r["h"] else (code(r["opp"]), code(team))
            rows.append({"pid": r["personId"], "slug": s, "s": y, "ty": r["ty"], "id": r["d"].replace("-", "") + "0" + home, "d": r["d"], "tm": code(team), "opp": code(r["opp"]), "h": r["h"], "us": sc[0], "them": sc[1], "ot": max(0, round((mins - 240) / 25)) if mins > 250 else 0,
                         **{k: None if x is None else round(x, 2) if k == "mp" else int(x) for k, x in v.items()}})
    logs = saved_logs()
    rows, homes = one_name_each(rows, logs)
    rows = settle(rows, logs, homes, official)
    rows.sort(key=lambda r: (r["slug"], r["d"]))
    names = ["slug", "s", "ty", "id", "d", "tm", "opp", "h", "us", "them", "ot", *COLS, "win", "br", "ok_games", *("ok_" + k for k in STATS)]
    for r in rows:
        r["win"] = r["us"] > r["them"]
    kinds = {**{k: pa.bool_() for k in names if k in ("win", "br") or k[:3] == "ok_"}, "slug": pa.string(), "id": pa.string(), "d": pa.string(), "tm": pa.string(), "opp": pa.string(), "h": pa.bool_(), "mp": pa.float32()}
    pq.write_table(pa.Table.from_pylist([{k: r[k] for k in names} for r in rows], pa.schema([(k, kinds.get(k, pa.int16())) for k in names])), bref.SEED / "games.part", compression="zstd", compression_level=19, row_group_size=20000)
    (bref.SEED / "games.part").rename(bref.SEED / "games.parquet")
    print(len(rows), "games by", len({r["slug"] for r in rows}), "players,", (bref.SEED / "games.parquet").stat().st_size >> 20, "MB")
    codes = {(r["s"], r["tm"]) for r in rows}
    print("teams not in the season tables:", sorted(x for x in codes if x[1] not in bref.teams(x[0], 2)))
    return official


if __name__ == "__main__":
    totals = main()
    complete(totals)
    team_sums()
    raise SystemExit(check(totals))
