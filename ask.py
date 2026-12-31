"""Answers plain-English questions. ask_parse.py turns the words into a structured query; this file checks it, computes the answer from ask_data.py's
tables and words the result. Every rate comes from static/app.js run under node (ask_calc.js), the same code the comparison page uses."""
import base64, collections, datetime, json, os, re, shutil, subprocess, sys, threading, time
from pathlib import Path
import duckdb, numpy as np
from fastapi import APIRouter, Body, HTTPException
import ask_data as data, ask_filters as F, ask_honors as honors, ask_live as live, bref, espn
from ask_parse import ABOUT, HONORS, ADV, EAST, LINE, LOWER, MONTHS, SHOTNAME, STAT, TEAM, TEAMS, WEST, Names, Parser, Unsure, season_label, team_then, ENGLISH, VOCAB, edits

try:
    import ask_route, ask_sports  # every sport but the NBA; optional
except ModuleNotFoundError as e:
    if e.name not in ("ask_route", "ask_sports"):
        raise
    ask_sports = None

router = APIRouter()
DIR, STATS, NS = data.DIR, espn.STATS, data.NS
SEC = data.SEG
COURT = [16 + 13, 16 + 14 + 13, 46 + 13, 46 + 14 + 13]  # points in a row: his team and the other one with him on the floor, then with him off it
POSS = 44  # where on-court possessions sit in a row: after 14 stats, 2 clocks and 28 team stats (ask_data.LAYOUT)
LIN = {"pts": {"pts": 1}, "reb": {"trb": 1}, "ast": {"ast": 1}, "stl": {"stl": 1}, "blk": {"blk": 1}, "tov": {"tov": 1}, "f3": {"f3": 1}, "f3a": {"f3a": 1}, "fgm": {"fg": 1}, "fga": {"fga": 1}, "ftm": {"ft": 1}, "fta": {"fta": 1}, "dunk": {"dunk": 1}, "orb": {"orb": 1}, "drb": {"drb": 1}, "pf": {"pf": 1}, "pm": {"pm": 1},
       "stocks": {"stl": 1, "blk": 1}, "pra": {"pts": 1, "trb": 1, "ast": 1}, "pa": {"pts": 1, "ast": 1}, "pr": {"pts": 1, "trb": 1}, "ra": {"trb": 1, "ast": 1}, "f2": {"fg": 1, "f3": -1}, "f2a": {"fga": 1, "f3a": -1}}
RATIO = {"fgp": ("fg", "fga"), "f3p": ("f3", "f3a"), "ftp": ("ft", "fta")}
COLS = [*STATS, "trb", "pm"]
NEEDS = {"stl": "stl", "blk": "blk", "orb": "orb", "drb": "drb", "tov": "tov", "stocks": "blk", "atr": "tov", "tovp": "tov", "gmsc": "tov", "pm": "pm", "f3": "f3", "f3a": "f3a", "f3p": "f3a"}
BEGAN = {"stl": "Steals weren’t recorded before 1973-74", "blk": "Blocks weren’t recorded before 1973-74", "orb": "Offensive and defensive rebounds weren’t split before 1973-74", "drb": "Offensive and defensive rebounds weren’t split before 1973-74", "tov": "Turnovers weren’t recorded before 1977-78", "pm": "Plus/minus isn’t available before 2001-02", "dunk": "Dunks aren’t on record before 2002-03", "f3": "The three-point line arrived in 1979-80", "f3a": "The three-point line arrived in 1979-80"}


def sql_line(k):
    """A single-game stat as SQL over the columns of a line."""
    if k in LIN:
        return "(" + "+".join(f"{w}*{c}" if w != 1 else c for c, w in LIN[k].items()).replace("+-1*", "-") + ")"
    return {"min": "(sec/60.0)", "gmsc": "(pts+.4*fg-.7*fga-.4*(fta-ft)+.7*orb+.3*drb+stl+.7*ast+.7*blk-.4*pf-tov)", "fgp": "(fg/nullif(fga,0))", "f3p": "(f3/nullif(f3a,0))", "ftp": "(ft/nullif(fta,0))", "f2p": "((fg-f3)/nullif(fga-f3a,0))",
            "ts": "(pts/2/nullif(fga+.44*fta,0))", "efg": "((fg+.5*f3)/nullif(fga,0))", "win": "(win::int)", "dbl": "((pts>=10)::int+(trb>=10)::int+(ast>=10)::int+coalesce((stl>=10)::int,0)+coalesce((blk>=10)::int,0))"}[k]


MOVED = {3: [(2003, 2004, "east")], 4: [(1971, 1980, "west")], 8: [(1971, 1978, "west")], 10: [(1973, 1980, "east")], 11: [(1977, 1979, "west")], 12: [(1971, 1978, "east")], 14: [(1989, 1989, "west")], 15: [(1971, 1980, "west")], 19: [(1991, 1991, "west")], 23: [(1971, 1972, "east")], 24: [(1977, 1980, "east")], 26: [(1975, 1979, "east")], 30: [(1990, 1990, "west")]}  # teams that were in the other conference
FACTS = {"who": "pid bigint,s smallint,tid int,nums varchar[],pos varchar", "bio": "pid bigint,ht smallint,wt smallint,born date,country varchar,college varchar,dy smallint,dr smallint,dp smallint,hand varchar,state varchar,town varchar,hs varchar,undrafted boolean", "gameinfo": "gid int,ot tinyint,tip smallint,et smallint,att int,arena varchar,city varchar"}  # ask_facts.py


def player_game_keys(pids, gids):
    """Match build_pbp's (player, signed game ID) order, including negative correction IDs."""
    return (pids.astype(np.int64) << 32) | (gids.astype(np.int64) + (1 << 31))


class Store:
    """The tables, held in memory and reloaded when the nightly files change."""
    def __init__(self):
        self.lock, self.stamp = threading.RLock(), None

    def files(self):
        return [DIR / "box.parquet", DIR / "old.parquet", DIR / "seeds.json", *(DIR / f"{z}.parquet" for z in FACTS), data.GAMES, *sorted((DIR / "pbp").glob("*.keys.npy")), *sorted((DIR / "pbp").glob("*.lead.parquet"))]

    def ready(self):
        return (DIR / "box.parquet").exists()

    def load(self):
        stamp = tuple(f.stat().st_mtime for f in self.files() if f.exists())
        if stamp == self.stamp:
            return
        with self.lock:
            if stamp == self.stamp:
                return
            if not self.ready():
                raise Unsure("The stats are still being downloaded. Try again in a few minutes.")
            c = duckdb.connect()
            c.execute("set threads=8")
            c.execute(f"create table box as select gid,s,ty,d,pid,n,pos,tid,tm,h,oid,opp,sc,osc,m::float m,st,{','.join(STATS)},(orb+drb)::smallint trb,pm,sc>osc win from read_parquet('{DIR / 'box.parquet'}')")
            if (DIR / "old.parquet").exists():
                c.execute("insert into box " + data.early_sql(f"gid,s,ty,d,pid,n,pos,tid,tm,h,oid,opp,sc,osc,m::float,st,{','.join(STATS)},trb,pm,sc>osc"))
            c.execute("update box set d='2020-02-29' where gid=401161536")  # ESPN dates this game a day late, onto another Warriors game
            for t in ("tid", "oid"):  # ESPN files the first Charlotte Hornets under New Orleans; the league counts them as Charlotte
                c.execute(f"update box set {t}=30 where {t}=3 and s<=2002")
            self.seeds = json.loads((DIR / "seeds.json").read_text()) if (DIR / "seeds.json").exists() else {}
            c.execute("update box set f3=0,f3a=0 where s<1980")  # no line yet, so nobody made or tried one
            self.keys, self.rows, self.bpm = {}, {}, {}
            c.execute(f"create table gar (gid int,pid int,ok boolean,s0 smallint,s1 smallint,gs smallint,m0 smallint,m1 smallint,odd boolean,{','.join('g' + k + ' smallint' for k in STATS)})")
            c.execute("create temp table pmk as select gid from box where s>=2002 group by gid having max(abs(coalesce(pm,0)))>0")  # when everyone has a zero, nobody wrote the plus/minus down
            import pyarrow as pa
            for f in sorted((DIR / "pbp").glob("*.keys.npy")):
                y = int(f.name[:4])
                k, r = np.load(f), np.load(DIR / "pbp" / f"{y}.rows.npy", mmap_mode="r")
                self.keys[y], self.rows[y], self.bpm[y] = player_game_keys(k[:, 1], k[:, 0]), r, np.load(DIR / "pbp" / f"{y}.bpm.npy")
                t = pa.table([k[:, 0], k[:, 1], r[:, 2 * SEC] > 0, r[:, NS], r[:, SEC + NS], r[:, SEC + NS + 1], *(np.asarray(r[:, i], np.int32) + r[:, SEC + i] for i in COURT), *(np.asarray(r[:, SEC + i]) for i in range(NS))], names=["gid", "pid", "ok", "s0", "s1", "gs", "a", "b", "c", "d", *("g" + x for x in STATS)])
                c.register("t", t)
                # ESPN's plays leave out some baskets. Where they don't add up to the final score, m0 and m1 hold what they miss with him on and off the floor, by the box score's plus/minus: official() in static/app.js, game by game. Null when no plus/minus was kept.
                c.execute(f"""insert into gar select t.gid,t.pid,t.ok,s0,s1,gs,case when not odd then 0 when known then pm-a+b end,case when not odd then 0 when known then sc-osc-pm-c+d end,odd,{','.join('g' + k for k in STATS)}
                  from t join (select t.gid,t.pid,t.ok and (t.a+t.c<>x.sc or t.b+t.d<>x.osc) odd,x.sc,x.osc,coalesce(x.pm,0) pm,x.gid in (select gid from pmk) known from t join box x using(gid,pid)) using(gid,pid)""")
                c.unregister("t")
            c.execute("alter table box add dunk smallint")  # dunks he made, off the play-by-play
            if S_ := sorted((DIR / "pbp").glob("*.shots.parquet")):
                c.execute(f"update box set dunk=k.n from (select gid,pid,coalesce(n,0) n from gar left join (select gid,pid,count(*) n from read_parquet([{','.join(repr(str(f)) for f in S_)}]) where made=1 and kind='dunk' group by 1,2) using(gid,pid) where ok) k where k.gid=box.gid and k.pid=box.pid")
            if (DIR / "old.parquet").exists():
                c.execute(f"create table old as select * from read_parquet('{DIR / 'old.parquet'}')")
                c.execute("update old set f3=0,f3a=0 where s<1980")
            else:
                c.execute("create table old as select 0 pid,'' slug,'' n,0 s,0 ty,'' tm,'' pos,0 g,0 gs,0 m," + ",".join(f"0 {k}" for k in [*STATS, "trb"]) + " where false")
            c.execute("create table ser (s smallint,d date,tm varchar,rnd tinyint,gn tinyint)")
            c.executemany("insert into ser values (?,?,?,?,?)", [(y, d, t, rnd, i + 1) for y, rnd, _, w, l, _, games in honors.H["series"] if y < data.FIRST for i, (d, *_) in enumerate(games) for t in (w, l)])
            c.execute("create table lead (gid int,s smallint,up smallint,dn smallint,m1 smallint,m2 smallint,m3 smallint)")
            for f in (data.LEADS, *sorted((DIR / "pbp").glob("*.lead.parquet"))):
                if f.exists():
                    c.execute(f"insert into lead select * from read_parquet('{f}') where gid not in (select gid from lead)")
            c.execute("""create table brk as select s,arg_max(d,(gap,-epoch(d))) d0,arg_max(nx,(gap,-epoch(d))) d1 from (select s,d,lead(d) over (partition by s order by d) nx,datediff('day',d,lead(d) over (partition by s order by d)) gap from (select distinct s,d from box where ty=2))
              where gap>=3 and d>=make_date(s,1,10) and nx<=make_date(s,3,15) group by 1""")  # the All-Star break: the longest pause in the middle of a season
            self.c = c
            self.facts()
            self.views()
            self.coverage()
            cur = espn.current_season()
            rows = c.execute(f"""select pid,arg_max(n,d) n,sum(pts)+sum(m)/5 m,sum(case when s>={cur - 1} then pts+m/5 else 0 end) r,min(s) a,max(s) z from box where s>={data.FIRST} group by 1""").fetchall()
            old = {p: (n, m, a, z) for p, n, m, a, z in c.execute("select pid,any_value(n),coalesce(sum(pts),0)+sum(g)*5,min(s),max(s) from old where ty=2 group by 1").fetchall()}
            both = {p: (p, n, m + old.get(p, ("", 0, a, z))[1], r, min(a, old[p][2]) if p in old else a, z) for p, n, m, r, a, z in rows}
            for p, (n, m, a, z) in old.items():
                both.setdefault(p, (p, n, m, 0, a, z))
            self.names = Names(list(both.values()))
            for p, (n, *_) in old.items():  # Muggsy Bogues is Tyrone in the newer box scores
                if p not in self.names.full.setdefault(data.fold(n), []):
                    self.names.full[data.fold(n)].append(p)
            self.names.brk = {s: d for s, d in c.execute("select s,d1 from brk").fetchall()}  # the first game after each All-Star break
            self.slug = dict(c.execute("select pid,any_value(slug) from old group by 1").fetchall())
            self.born(c)
            self.last_day = c.execute("select max(d) from box").fetchone()[0]
            self.stamp = stamp

    def facts(self):
        """Numbers and positions by player, team and season, details by player, and details by game. A file or column that isn't there yet leaves its facts unknown."""
        for t, cols in FACTS.items():
            self.c.execute(f"create table {t} ({cols})")
            if (f := DIR / f"{t}.parquet").exists():
                has = {r[0] for r in self.c.execute(f"describe select * from read_parquet('{f}')").fetchall()}
                self.c.execute(f"insert into {t} by name select {','.join(z for z in (x.split()[0] for x in cols.split(',')) if z in has)} from read_parquet('{f}')")
        self.known = {k: [r[0] for r in self.c.execute(f"select distinct trim(x) from (select {f"unnest(string_split({k},'{F.NAMED[k]}'))" if F.NAMED[k] else k} x from {'bio' if k in F.PLAYER else 'gameinfo'}) where x<>'' order by 1").fetchall()] for k in F.NAMED}
        self.has = {z.split()[0] for t in FACTS for z in FACTS[t].split(",") if self.c.execute(f"select count({z.split()[0]}) from {t}").fetchone()[0]}

    def views(self):
        """Career game number, days of rest and playoff round, worked out once."""
        east = f"(tid in ({','.join(map(str, EAST))}))<>({' or '.join(f'tid={t} and s between {a} and {b}' for t, z in MOVED.items() for a, b, _ in z)})"  # each season by where the team was then
        self.c.execute(f"""create or replace table b as select *,case when s<1971 then null when {east} then 'east' else 'west' end conf,case when s<1971 then null when {re.sub(r"tid", "oid", east)} then 'east' else 'west' end oconf,
          row_number() over (partition by pid,ty order by d,gid) num,
          datediff('day',lag(d) over (partition by pid order by d,gid),d)-1 rest
          from (select box.*,who.nums,who.pos lp,bio.* exclude(pid),gameinfo.* exclude(gid),coalesce(ser.rnd,r.rnd) rnd,coalesce(ser.gn,r.gn) gn from box
          left join (select distinct s,tid,oid,d,dense_rank() over (partition by s,tid,oid order by d) gn,dense_rank() over (partition by s,tid order by d0) rnd
            from (select s,tid,oid,d,min(d) over (partition by s,tid,oid) d0 from box where ty=3 and s>={data.FIRST})) r on box.ty=3 and r.s=box.s and r.tid=box.tid and r.oid=box.oid and r.d=box.d
          left join ser on box.ty=3 and box.s<{data.FIRST} and ser.s=box.s and ser.d=box.d and ser.tm=box.tm
          left join who on who.pid=box.pid and who.s=box.s and who.tid=box.tid left join bio on bio.pid=box.pid left join gameinfo on gameinfo.gid=box.gid)""")

    def born(self, c):
        """Birthdays from Basketball-Reference's player index and the number of every player's season, so a whole league can be picked by age or as rookies."""
        ix, by = bref.index(), bref.names()
        ends = collections.defaultdict(list)
        for r in ix.values():
            ends[bref.fold(r[1]).split()[-1:] and bref.fold(r[1]).split()[-1]].append(r)

        def day(p, x):
            if r := ix.get(self.slug.get(p)):
                return r[4]
            f = bref.fold(x["n"])
            for some in (by.get(f, []), ends[f.split()[-1]]):  # his name, or his last name with the very same career
                hit = [r for r in some if (r[2] <= x["a"] <= r[3] if some is by.get(f) else (r[2], r[3]) == (x["a"], x["z"]))]
                if len(hit) == 1:
                    return hit[0][4]
        rows = [(p, d) for p, x in self.names.by.items() if (d := day(p, x))]
        c.execute("create table born (pid bigint,d date)")
        c.executemany("insert into born values (?,?)", rows)
        self.ageless = {p for p in self.names.by} - {p for p, _ in rows}
        c.execute("create table seas as select pid,s,row_number() over (partition by pid order by s) n from (select pid,s from box where ty=2 union select pid,s from old where ty=2)")

    def coverage(self):
        """Before 1993-94: how many player-games each season has, how many of them lack each stat, and which player-seasons don't add up to the official totals."""
        cols = [c for c in COLS if c != "pm"] + ["m"]
        rows = self.c.execute(f"""select o.s,sum(o.g),{','.join(f'sum(o.g-least(o.g,coalesce(k.{c},0)))' for c in cols)} from (select pid,s,ty,sum(g) g from old where s<{data.FIRST} group by all) o
          left join (select pid,s,ty,{','.join(f'count({c}) {c}' for c in cols)} from box where s<{data.FIRST} group by all) k using(pid,s,ty) group by 1 order by 1 desc""").fetchall()
        self.miss = {c: {r[0]: (int(r[2 + i]), int(r[1])) for r in rows} for i, c in enumerate(cols)}
        self.since = {}
        for c in cols:  # a league-wide answer goes back as long as no more than 1 in 50 is missing, or 1 in 20 for points, and says how many are
            y = data.FIRST
            while y > 1956 and self.miss[c].get(y - 1, (1, 1))[0] * (20 if c == "pts" else 50) <= self.miss[c].get(y - 1, (1, 1))[1]:
                y -= 1
            self.since[c] = y
        name = {**{c: c for c in cols}, "f3": "fg3", "f3a": "fg3a", "m": "mp"}
        self.c.execute(f"create table flaw as select distinct pid,s,ty,unnest([{','.join(f'case when not ok_{name[c]} and n_{c}>0 then {c!r} end' for c in cols)}]) k from (select slug,s,ty,{','.join(f'bool_and(ok_{name[c]}) ok_{name[c]},count({name[c]}) n_{c}' for c in cols)} from read_parquet('{data.GAMES}') where s<{data.FIRST} group by all) join (select slug,any_value(pid) pid from old group by 1) using(slug)")
        self.c.execute("delete from flaw where k is null")
        back = {v: k for k, v in name.items()}
        self.holes = {(y, t, back.get(k, k)) for y, t, k in self.c.execute(f"select s,ty,stat from read_parquet('{data.GAMES.with_name('complete.parquet')}') where s<{data.FIRST} and not complete and missing<>'not recorded'").fetchall()}  # season, regular season or playoffs, and stat that aren't complete

    def cur(self):
        self.load()
        return self.c.cursor()

    def team_plays(self):
        """One row per team and game since 2002-03: possessions for the whole game, points and possessions in garbage time, and whether the plays are there (has) and add up to the final score (ok).
        Possessions are counted from the plays when those add up. Otherwise they are estimated from both teams’ box scores, at the size the count has in that season's good games."""
        c = self.cur()
        fs = pbp_files("seg", None)
        with self.lock:
            if getattr(self, "tstamp", None) != self.stamp:
                c.execute(f"""create or replace table tp as with e as (select gid,tid,any_value(s) s,any_value(sc) sc,any_value(osc) osc,sum(fga)+.44*sum(fta)-sum(orb)+sum(tov) x from box where s>={data.FIRST_PBP} and ty in (2,3) group by 1,2),
                  z as (select gid,-pid tid,sum(tp) a,sum(op) b,sum(np) n,sum(nop) m,sum(tp) filter (garb=1) ga,sum(op) filter (garb=1) gb,sum(np) filter (garb=1) gn,sum(nop) filter (garb=1) gm from {fs} where pid<0 group by 1,2),
                  j as (select e.*,a is not null has,coalesce(a=sc and b=osc,false) ok,n,m,ga,gb,gn,gm from e left join z using(gid,tid)), r as (select s,sum(n) filter (ok)/sum(x) filter (ok) k from j group by 1)
                  select j.gid,j.tid,has,ok,(case when ok then n else (j.x+o.x)/2*k end)::float n,(case when ok then m else (j.x+o.x)/2*k end)::float m,coalesce(ga,0) ga,coalesce(gb,0) gb,coalesce(gn,0) gn,coalesce(gm,0) gm from j join r using(s) left join e o on o.gid=j.gid and o.tid<>j.tid""")
                self.tstamp = self.stamp

    def adv(self, y, pids, gids, cut):
        """Season rows for these player-games, ready to add up: (row numbers, which inputs were found)."""
        if y not in self.keys:
            return None, None
        want = player_game_keys(pids, gids)
        i = np.searchsorted(self.keys[y], want).clip(0, len(self.keys[y]) - 1)
        return i, self.keys[y][i] == want


S = Store()
NODE = shutil.which("node") or "/usr/bin/node"


def calc(groups, basis="game"):
    lg = {str(k): v for k, v in espn.league().items()}
    need = {str(x["s"]) for g in groups for x in g.get("sums") or g["rows"]}
    for y in need - set(lg):
        lg[y] = [0] * 18
    r = subprocess.run([NODE, str(Path(__file__).parent / "ask_calc.js")], input=json.dumps({"basis": basis, "lg": {y: lg[y] for y in need}, "groups": groups}, default=float).encode(), capture_output=True, timeout=60)
    if r.returncode:
        raise RuntimeError(r.stderr.decode()[-800:])
    return json.loads(r.stdout)["out"]


# ---------- picking games ----------
def sources(q):
    """Where a line comes from: whole games, whole games less garbage time, garbage time alone, or pieces of games (any mix of quarters, last minutes, clutch and garbage time)."""
    return "seg" if any(q.get(k) for k in ("unit", "clutch", "qs", "left", "score")) else {1: "garb", 2: "trash"}.get(q.get("garb"), "full")


def pieces(q):
    """SQL for the pieces of a game that count. The columns are described in ask_data.splits."""
    w = ["q<=4"] if q.get("unit") else []
    if q.get("qs"):
        w.append(f"q in ({','.join(map(str, q['qs']))})")
    if q.get("left"):
        w.append(f"q>=4 and \"left\" between 1 and {int(q['left'])}")
    if q.get("clutch"):
        w.append("clutch=1")
    if q.get("score"):
        w.append(f"mg between {q['score'][0]} and {q['score'][1]}")
    if q.get("garb"):
        w.append(f"garb={q['garb'] - 1}")
    return " and ".join(w) or "true"


REBUILDING = "Play-by-play is still being prepared for some of those seasons, so I can’t give a complete answer yet. Try again in a few minutes."


def pbp_years(seasons):
    """The seasons with play-by-play a question covers. A season that should be there and isn't stops the answer: adding up the rest would look complete and be wrong."""
    lo, hi = seasons or [0, 9999]
    cur = espn.current_season()
    if any(lo <= y <= hi and (y not in S.keys or y < cur and data.stale(y)) for y in range(data.FIRST_PBP, cur)):
        raise Unsure(REBUILDING)
    return [y for y in sorted(S.keys) if lo <= y <= hi]


def pbp_files(kind, seasons):
    ys = pbp_years(seasons)
    if not ys:
        raise Unsure("Play-by-play starts in 2002-03, so that can’t be answered for those seasons.")
    fs = [DIR / "pbp" / f"{y}.{kind}.parquet" for y in ys]
    if not all(f.exists() for f in fs):
        raise Unsure(REBUILDING)
    return "read_parquet([" + ",".join(f"'{f}'" for f in fs) + "])"



def inputs(k):
    """The box-score columns a stat is made of."""
    return list(LIN[k]) if k in LIN else {"min": ["m"], "gmsc": ["pts", "fg", "fga", "ft", "fta", "orb", "drb", "ast", "stl", "blk", "pf", "tov"], "win": [], "w": [], "rec": [], "gp": [], "dbl": ["pts", "trb", "ast", "stl", "blk"], "dd": ["pts", "trb", "ast", "stl", "blk"], "td": ["pts", "trb", "ast", "stl", "blk"], "ftp": ["ft", "fta"], "fgp": ["fg", "fga"], "ts": ["pts", "fga", "fta"], "rts": ["pts", "fga", "fta"], "ftr": ["fta", "fga"],
                                        "f3p": ["f3", "f3a"], "efg": ["fg", "f3", "fga"], "f2p": ["fg", "f3", "fga", "f3a"], "tpar": ["f3a", "fga"], "atr": ["ast", "tov"], "tovp": ["tov", "fga", "fta"]}.get(k, ["tov", "orb", "m"])


def asked(q):
    """Every condition on a game's numbers, also the ones inside an "or"."""
    out = []
    for c in q.get("conds", []):
        out += [z for a in c["alts"] for z in asked(a)] if c["k"] == "any" else [c, {"k": c["v"]}] if isinstance(c["v"], str) else [c]
    return out


def inside(q):
    """The parts of every "or" and "except" in the query."""
    return [*(q.get("any") or []), *(q.get("not") or []), *(a for c in q.get("conds", []) if c["k"] == "any" for a in c["alts"])]


def needs(q):
    """The box-score columns a question uses."""
    if q.get("rank") or q["kind"] in ("team", "teams"):
        return ["pts", *(c for k in [q.get("rank"), *q.get("metrics", []), *(h["k"] for h in q.get("having", []))] if k in TEAM_BOX for c in inputs(k))]
    ks = [*q.get("metrics", []), *(c["k"] for z in (asked(q), q.get("having", []), q.get("quals", [])) for c in z if c["k"] not in ("att", "made"))]
    cs = [c for k in ks for c in inputs(k)] + ["m"] * bool("mins" in q or q.get("basis") in ("36", "100")) + ["f3a", "fga"] * any(c["k"] in ("att", "made") for c in q.get("quals", []))
    return ["pts", *cs]


def whole_side(q):
    """The conference, when the opponents are all of one."""
    return {tuple(EAST): "east", tuple(WEST): "west"}.get(tuple(sorted(q.get("opp") or ())))


def floor(q):
    """The first season where the box scores have what the question needs. A league-wide or team answer never uses an earlier one."""
    has = lambda k: any(k in z for z in (q, *inside(q)))
    return max([*({"pm": 2002, "dunk": data.FIRST_PBP}.get(c) or S.since[c] for c in needs(q)), 1994 if has("start") else 0, 2001 if has("tip") or has("et") else 0, 1971 if q.get("side") in ("east", "west") or whole_side(q) or has("conf") else 0, *([1 + max((y for y, t, c in S.holes if c in needs(q) or c == "games"), default=0)] if q["kind"] == "teams" and set(needs(q)) - {"pts"} else [])])


def since(q):
    lo = q.get("lo") or floor(q)
    if q["kind"] in ("team", "teams"):
        return f"Team {'box scores' if set(needs(q)) - {'pts'} else 'results'} here start in {season_label(lo)}."
    return f"Covers {season_label(lo)} on" + ("." if lo == S.since["pts"] else ", when play-by-play starts." if plays(q) else ", because older box scores don’t all have the stats this needs. Name a player to go back further.")


def season_of(d):
    return d and int(d[:4]) + (int(d[5:7]) >= 8)


def lacks(q):
    """One plain line when a league-wide answer uses old seasons whose box scores aren't all there, read straight from complete.parquet."""
    if q["players"] or q["kind"] in ("team", "teams") and not set(needs(q)) - {"pts"} or sources(q) != "full":
        return []
    a, z = q.get("seasons") or (0, 9999)
    if q.get("dates"):  # a season runs from the fall into the next year
        d0, d1 = map(season_of, q["dates"])
        a, z = max(a, d0 or 0), min(z, d1 or 9999)
    tys = (2, 3) if q.get("ty") == 23 else (q.get("ty", 2),)
    young = [f"{len(S.ageless)} little-used players whose birth date I don’t have aren’t counted."] if q.get("age") and S.ageless else []
    bad = [y for y in range(max(a, q.get("lo") or floor(q)), min(z, data.FIRST - 1) + 1) if any((y, t, c) in S.holes for t in tys for c in ["games", *(q.get("uses") or needs(q))])]
    if not bad:
        return young
    return [*young, f"Some box scores from {season_label(bad[0])}{f' to {season_label(bad[-1])}' if len(bad) > 1 else ''} are missing or don’t match the published totals, so a game could be missing here."]


PARTS = ("clutch", "qs", "unit", "left", "score", "garb", "inj", "pull", "blow", "drop", "shot")  # what is applied to the picked games afterwards
FOUND = ("cut", "lo", "uses", "reach", "few")  # what cover() works out. It goes with one run of the question and is never part of the question itself.


def plays(q):
    """What in this question needs play-by-play, in words, or None."""
    if q.get("garb"):
        return "Garbage time"
    if q.get("lead"):
        return "The score during a game"
    if q["kind"] == "team" and set(q.get("metrics", [])) & {"on", "ort", "drt"} or q.get("rank") in RATED or any(h["k"] in RATED for h in q.get("having", [])):
        return "Team ratings"
    if any(q.get(k) for k in ("inj", "pull", "blow")):
        return "Early exits"
    if q.get("shot"):
        return "Shot details"
    if q["kind"] == "onoff":
        return "On and off the floor"
    if sources(q) != "full":
        return "Parts of games"
    if q.get("basis") == "100" or set(q.get("metrics", [])) & ADV:
        return "Win Shares and VORP" if set(q["metrics"]) <= {"ws", "vorp"} and q["metrics"] else "Usage, on/off and per-100 numbers"


def cover(q, tick=lambda t: None):
    """The one place that decides which seasons an answer uses. First the whole games the question picks are worked out (players, seasons, dates, first or last N), then those are held against what the question needs. The result travels with the question: every later step and every range on the page uses it."""
    pbp, kind = plays(q), q["kind"]
    lo = max(floor(q), data.FIRST_PBP if pbp else 0)
    q = {**q, "lo": lo, "uses": needs(q)}
    if q["players"] and kind in ("stat", "count", "find", "best", "streak", "compare", "h2h", "onoff", "leaders"):
        return picked(q, pbp, tick)
    if q.get("rankof") and kind == "leaders":  # his own games have to be there for his place to mean anything
        q["few"] = picked({**q, "players": [q["rankof"]]}, pbp, tick).get("few", [])
    if q["players"] and kind != "team" or kind not in ("best", "find", "streak", "leaders", "team", "teams") or kind == "leaders" and not pbp and not (q.get("cnt") or gamey(q)):
        return q
    cut = f"{lo - 1}-08-01"
    end = q["seasons"][1] if q.get("seasons") else 9999
    if (q.get("first") or q.get("last")) and kind not in ("team", "teams"):  # the first or last N are counted over everything that was asked about, not from where the data starts
        d = (q.get("dates") or [None])[0]
        q["reach"] = [max((q.get("seasons") or [0])[0], season_of(d) or 0), d]
    if end < lo or q.get("dates") and q["dates"][1] and q["dates"][1] < cut:
        raise Unsure(since(q), near=[{**{k: v for k, v in q.items() if k not in ("seasons", "dates", "assumed", *FOUND)}, "career": 1}])
    if q.get("seasons") and q["seasons"][0] < lo:
        q = {**q, "seasons": [lo, end], "cut": 1}
    if q.get("dates") and (not q["dates"][0] or q["dates"][0] < cut):
        q = {**q, "dates": [cut, q["dates"][1]], "cut": 1}
    return q


def candidates(q, p, i, pbp, tick):
    """The games a question means for one player, oldest first, worked out before looking at what they lack. A game matches, doesn't match, or can't be told apart, because who started isn't known before 1993-94.
    Returns (picked games, how many of the N can be told when some can't, or None). A picked game has "ok" when it has what the question needs."""
    x = for_player({k: v for k, v in q.items() if k not in PARTS}, p, tick, i) | {"conds": []}
    if q["kind"] == "h2h":
        x["h2h"] = q["players"][1]
    after = {k: x.pop(k) for k in ("start", "first", "last", "margin", "mins", *(() if x.get("pre") else ("win",))) if k in x}
    sql, args = where(x, [p])
    rows = fetch(f"select p.s,p.d,p.m,p.sc,p.osc,p.win,p.st,g.ok from ({sql}) p left join gar g using(gid,pid) order by p.d,p.gid", args)
    out = []
    for r in rows:
        r["match"] = True if "start" not in after else None if r["s"] < data.FIRST else bool(r["st"]) == bool(after["start"])
        r["ok"] = bool(r["match"] and (r["ok"] or not pbp))
        if r["match"] is not False:
            out.append(r)
    n, sure = after.get("first") or after.get("last"), None
    if n:
        z = out if after.get("first") else out[::-1]
        known = [r for r in z if r["match"]][:n]
        lead = next((j for j, r in enumerate(z) if r["match"] is None), len(z))  # how far it goes before the first game that can't be told
        if lead < min(n, len(z)):
            sure = lead
        out = sorted(known, key=lambda r: r["d"])
    m, t = after.get("margin"), after.get("mins")
    return [r for r in out if ("win" not in after or r["win"] == bool(after["win"])) and (not m or m[0] <= abs(r["sc"] - r["osc"]) <= m[1]) and (not t or r["m"] is not None and t[0] <= r["m"] <= t[1])], sure


def picked(q, pbp, tick):
    """cover() for named players. The games the question means are settled first (candidates). Those that lack what it needs, whatever the reason, are counted together: up to 1 in 100 may be missing and the answer says so. Beyond that, or when the first or last N can't be told, it is refused, with the part that can be answered as a new question."""
    first = max(data.FIRST_PBP if pbp else 0, data.FIRST if "start" in q else 0)
    P = q["players"][:1] if q["kind"] == "h2h" else q["players"]  # the second player gets the very same games
    if not pbp and not any(S.names.by[p]["a"] < first for p in P):
        return q
    got = [(p, *candidates(q, p, i, pbp, tick)) for i, p in enumerate(P)]
    if any(not g and sure is None for _, g, sure in got):
        return q  # no games at all, which the answer says itself
    exits = any(q.get(k) for k in ("inj", "pull", "blow"))
    short = [(p, sum(not r["ok"] for r in g), len(g), sum(r["s"] < first for r in g)) for p, g, _ in got if not all(r["ok"] for r in g)]
    unsaid = [(p, sure) for p, _, sure in got if sure is not None]
    if not unsaid and not any(old and (exits or 100 * n > g) for _, n, g, old in short):  # games the feed lost since 2002-03 are only said: no other question would bring them back
        def line(p, n, g, old):
            what = "so an early exit there can’t be spotted" if exits else f"so {'it is' if n == 1 else 'they are'} left out"
            return f"{n:,} of {nm(p)}’s {g:,} games {'has' if n == 1 else 'have'} no play-by-play, {what}." if pbp else f"{n:,} of {nm(p)}’s {g:,} games {'is' if n == 1 else 'are'} from before {season_label(first)} and left out, because that is when starters were first recorded."
        return {**q, "few": [line(*z) for z in short]} if short else q
    rest, near = {k: v for k, v in q.items() if k not in FOUND}, []

    def has(z):  # an offer has to have games of its own, picked by everything it says
        try:
            z = settle(z, tick)
            return all(any(r["ok"] for r in g) and sure is None for g, sure in (candidates(z, p, i, plays(z), tick) for i, p in enumerate(P)))
        except Unsure:
            return False
    if unsaid and q.get("last") and (n := min(s for _, s in unsaid)):
        near.append({**rest, "last": n})
    if not q.get("each") and (len(P) == 1 or not any(q.get(k) for k in ("first", "last", "nth", "age"))) and not (unsaid and q.get("first")) and any(g for _, g, _ in got):
        end = max(str(r["d"]) for _, g, _ in got for r in g) if q.get("first") else (for_player(q, P[0], tick, 0).get("dates") or [None, None])[1] if not exits else (q.get("dates") or [None, None])[1]
        when = {"dates": [f"{first - 1}-10-01", end]} if end else {"seasons": [first, max(r["s"] for _, g, _ in got for r in g)]}
        if end is None or end >= f"{first - 1}-10-01":
            near.append({**{k: v for k, v in rest.items() if k not in ("career", "seasons", "dates", "nth", "age", "last", "first", "assumed")}, "ty": q["ty"], **when})
    bare = {k: v for k, v in rest.items() if k not in (*PARTS, "start", *(("basis",) if q.get("basis") == "100" else ()))}
    near.append({**bare, "metrics": [k for k in q["metrics"] if k not in ADV], "kind": "stat" if q["kind"] == "onoff" else q["kind"]})
    near = [z for z in near if has(z)]
    if q.get("rankof"):
        near = [{**z, "players": []} for z in near]
    if unsaid:
        p, n = unsaid[0]
        side, what = ("first", "first") if q.get("first") else ("last", "last")
        raise Unsure(f"Who started a game is only recorded from 1993-94 on, so I can’t tell which games were {possess(nm(p))} {what} {q[side]:,} {'starts' if q['start'] else 'off the bench'}." + (f" I know his {what} {n:,}." if n else ""), near=near)
    short = [z for z in short if z[3] and (exits or 100 * z[1] > z[2])]  # name only the players who stand in the way
    what = f"{pbp} can only be counted from 2002-03 on, when play-by-play starts" if pbp else "Who started a game is only recorded from 1993-94 on"
    many = andlist(f"{n:,} of {nm(p)}’s {g:,} games" if n < g else f"all of {nm(p)}’s games here" if g > 1 else f"{nm(p)}’s game" for p, n, g, _ in short)
    one = len(short) == 1 and (short[0][1] == 1)
    raise Unsure(f"{what}, and {many} " + (f"{'is' if one else 'are'} older." if all(n == old for _, n, _, old in short) else f"{'is' if one else 'are'} older or missing from it."), near=near)


def settled(q, tick=lambda t: None):
    """The question with its defaults filled in, once it is known to be one this can answer."""
    q = check({k: v for k, v in q.items() if k not in FOUND})
    q = settle(q, tick) if q["kind"] not in ("about", "honor", "titles", "tally", "live", "series", "reach", "missed") else {**q, "assumed": [], **({"ty": q.get("ty", 2)} if q["kind"] in ("missed", "reach") else {})}
    if q["kind"] == "missed" and not q.get("seasons") and not q.get("career"):  # this season, or the whole career of someone who has stopped
        cur = espn.current_season()
        q |= {"seasons": [cur, cur], "assumed": ["seasons"]} if S.names.by[q["players"][0]]["z"] >= cur else {"career": 1, "assumed": ["seasons"]}
    if q["kind"] == "streak" and q.get("now") and not q["players"] and q.get("nth"):  # a rookie's streak that still goes on is this season's
        q["seasons"] = [espn.current_season()] * 2
        q.pop("career", None)
    fits(q)
    return q


def offer(q):
    """Take a ready-made question through the same checks as a typed one. Raises Unsure when it would be refused."""
    q = settled(q)
    cover(q)
    return q


def where(q, pids=None, lo=0):
    """SQL that picks the games. Returns (sql giving one line per game, params)."""
    P, w = [], []
    ty = q.get("ty", 2)
    w.append("ty in (2,3)" if ty == 23 else f"ty={int(ty)}")
    if pids is not None:
        w.append(f"pid in ({','.join(str(int(p)) for p in pids)})")
    if lo or pids is None:
        w.append(f"s>={lo or q.get('lo') or floor(q)}")
    if q.get("exc"):
        w.append(f"pid not in ({','.join(str(int(p)) for p in q['exc'])})")
    if q.get("dates"):
        for op, d in zip((">=", "<="), q["dates"]):
            if d:
                w.append(f"d{op}?")
                P.append(datetime.date.fromisoformat(d))
    w += [F.setting(k, q[k]) for k in ("seasons", "months", "xmas", "team", "rest") if q.get(k)] + [F.setting(k, q[k]) for k in ("home", "start") if k in q]
    w += F.sql(q)
    if pids is None and q.get("age"):
        a, b = q["age"]
        w.append(f"exists(select 1 from born z where z.pid=b.pid and b.d>=z.d+to_years({int(a)}) and b.d<z.d+to_years({int(b) + 1}))")
    if pids is None and q.get("nth"):
        w.append(f"exists(select 1 from seas z where z.pid=b.pid and z.s=b.s and z.n between {int(q['nth'][0])} and {int(q['nth'][1])})")
    if q.get("part"):
        side, at = q["part"]
        if at == "xmas":
            w.append("d" + {"before": "<", "after": ">", "since": ">="}[side] + "make_date(s-1,12,25)")
        else:
            w.append(f"(exists(select 1 from brk z where z.s=b.s and b.d<=z.d0) or s={espn.current_season()} and not exists(select 1 from brk z where z.s=b.s))" if side == "before" else "exists(select 1 from brk z where z.s=b.s and b.d>=z.d1)")
    if q.get("lead"):
        side, n, k = q["lead"]
        w.append("exists(select 1 from lead z where z.gid=b.gid and " + (f"case when b.h then z.{'dn' if side == 'trail' else 'up'} else z.{'up' if side == 'trail' else 'dn'} end>={int(n)}" if not k else f"case when b.h then z.m{int(k)} else -z.m{int(k)} end{'<=-' if side == 'trail' else '>='}{int(n)}") + ")")
    if q.get("opp"):
        side = whole_side(q)
        w.append(side_sql(side, "oid") if side else f"oid in ({','.join(map(str, q['opp']))})")
    if q.get("rnd"):
        w.append(f"rnd={q['rnd']}")
    if q.get("gn"):
        w.append(f"gn={q['gn']}")
    if q.get("asof"):
        w.append("d<=?")
        P.append(datetime.date.fromisoformat(q["asof"]))
    for k, no in (("wi", ""), ("wo", "not ")):
        if q.get(k):
            w.append(f"{no}exists(select 1 from box x where x.pid={int(q[k])} and x.gid=b.gid and x.tid=b.tid)")
    if q.get("wo"):  # only games while they were teammates that season
        w.append(f"exists(select 1 from box x where x.pid={int(q['wo'])} and x.s=b.s and x.tid=b.tid)")
    if q.get("h2h"):
        w.append(f"exists(select 1 from box x where x.pid={int(q['h2h'])} and x.gid=b.gid and x.tid=b.oid)")
    if q.get("only"):
        w.append(f"d in ({','.join(repr(str(d)) for d in q['only'])})")
    res = "win" if q.get("win") == 1 else "not win" if q.get("win") == 0 else None
    if res and q.get("pre"):
        w.append(res)
    sql = f"select *,row_number() over (partition by pid order by d,gid) i1,row_number() over (partition by pid order by d desc,gid desc) i2 from b where {' and '.join(w)}"
    late, n = [], q.get("first") or q.get("last")
    if pids is None and n and "reach" in q:  # count only players none of whose earlier games could fall inside the first or last N: those games go through the same filters, and one whose box score is lost counts as a possible match
        y, d = q["reach"]
        same = [z for z in w if not re.match(r"s>=|s between|d>=|\(?(?:not )?st and", z)]
        past = [f"s>={y}", f"s<{q['lo']}", *([f"d>='{d}'"] if d else []), *same]
        gone = [f"o.s>={y}", f"o.s<{min(q['lo'], data.FIRST)}", "o.ty in (2,3)" if ty == 23 else f"o.ty={int(ty)}"] + ([f"o.tm in ({','.join(repr(a) for a, f in data.FRANCHISE.items() if f == q['team'])})"] if q.get("team") else [])
        late.append(f"(pid not in (select pid from b where {' and '.join(past)} union select o.pid from old o where {' and '.join(gone)} and o.g>(select count(*) from box x where x.pid=o.pid and x.s=o.s and x.ty=o.ty))" + (f" or n_all>={n}" if q.get("last") else "") + ")")
        P += P[len(P) - sum(z.count("?") for z in w):][-sum(z.count("?") for z in same):] if any("?" in z for z in same) else []
        sql = sql.replace("select *,", "select *,count(*) over (partition by pid) n_all,", 1)
    if q.get("first"):
        late.append(f"i1<={q['first']}")
    if q.get("last"):
        late.append(f"i2<={q['last']}")
    if res and not q.get("pre"):
        late.append(res)
    if q.get("drop"):  # after the first or last N are picked, the way the comparison page does it
        late.append(f"gid not in ({','.join(map(str, q['drop']))})")
    late += [F.setting(k, q[k]) for k in ("margin", "mins") if q.get(k)]
    base = f"select * from ({sql}) where {' and '.join(late) or 'true'}"
    src = sources(q)
    meta = "p.gid,p.s,p.ty,p.d,p.pid,p.n,p.tid,p.tm,p.h,p.oid,p.opp,p.sc,p.osc,p.m,p.win,p.st,p.nums,p.lp"
    meta += "".join(f",p.{z}" for z in ("born", "ht", "wt", "college", "country", "dy", "dr", "dp", "undrafted", "hand", "state", "town", "hs", "arena", "city", "ot", "tip", "et", "att", "rest", "conf", "oconf") if f"p.{z}" not in meta.split(","))
    if src == "full":
        line = f"select {meta},{','.join('p.' + k for k in COLS)},p.dunk,coalesce(g.s0+g.s1,p.m*60) sec,true ok,0 part from p left join gar g using(gid,pid)"
    elif src in ("garb", "trash"):
        pbp_years(q.get("seasons"))
        f = (lambda k: f"p.{k}-coalesce(g.g{k},0) {k}") if src == "garb" else (lambda k: f"g.g{k} {k}")
        reb = "p.trb-coalesce(g.gorb+g.gdrb,0) trb" if src == "garb" else "(g.gorb+g.gdrb) trb"
        line = f"select {meta},{','.join(map(f, STATS))},{reb},null::smallint pm,{'g.s0' if src == 'garb' else 'g.s1'} sec,g.ok ok,0 part from p join gar g using(gid,pid) where g.ok" + (" and g.s1>0" if src == "trash" else "")
    else:
        fs = pbp_files("marg" if q.get("score") else "seg", q.get("seasons"))
        pf = f" and pid in ({','.join(str(int(p)) for p in pids)})" if pids is not None else ""
        unit = q.get("unit")
        part, pred = "q" if unit == "quarter" else "case when q<=2 then 1 else 2 end" if unit else "0", pieces(q)
        t = f"select gid,pid,{part} part,{','.join(f'sum({k})::int {k}' for k in STATS)},sum(tp)::int tp,sum(op)::int op,sum(sec)::int sec from {fs} where {pred}{pf} group by 1,2,3"
        z = (lambda k: f"t.{k}") if unit else (lambda k: f"coalesce(t.{k},0) {k}")
        line = f"select {meta},{','.join(map(z, STATS))},{'(t.orb+t.drb)' if unit else 'coalesce(t.orb+t.drb,0)'} trb,coalesce(t.tp-t.op,0)::smallint pm,coalesce(t.sec,0) sec,g.ok ok,coalesce(t.part,0) part from p join gar g using(gid,pid) {'join' if unit else 'left join'} t using(gid,pid) where g.ok" + " and (coalesce(t.sec,0)>0 or t.pts>0" + (" or t.fga+t.fta+t.orb+t.drb+t.ast+t.stl+t.blk+t.tov+t.pf+t.tp+t.op>0" if q.get("score") else "") + ")"  # like NBA.com, a game counts only if he played in that part of it
        return f"with p as ({base}), t as ({t}), l as ({line}) select * from l where {conds(q, P)}", P
    return f"with p as ({base}), l as ({line}) select * from l where {conds(q, P)}", P


def conds(q, P):
    out = []
    for c in q.get("conds", []):
        if c["k"] == "any":
            out.append("(" + " or ".join(f"({F.part({k: v for k, v in a.items() if k != 'conds'})[1:-1] or 'true'} and {conds(a, P)})" for a in c["alts"]) + ")")
        elif isinstance(c["v"], str):  # more assists than points
            out.append(f"{sql_line(c['k'])}{c['op']}{sql_line(c['v'])}")
        else:
            out.append(f"{sql_line(c['k'])}{c['op']}?")
            P.append(c["v"])
    return " and ".join(out) or "true"


AGG = "count(*) g,count(sec) n_sec,sum(win::int) w,sum(sec) sec,sum(case when sec>0 then 1 else 0 end) act," + ",".join(f"sum({k}) {k},count({k}) n_{k}" for k in COLS) + f",sum((pts>=20)::int) p20,sum((pts>=30)::int) p30,sum((pts>=40)::int) p40,sum(({sql_line('dbl')}>=2)::int) dd,sum(({sql_line('dbl')}>=3)::int) td,max(pts) hi"


def all_games(pid, y, ty, listed):
    """ESPN's game log leaves out a few games a season from 2012-13 to 2017-18. Put them back, in date order."""
    if not S.ready() or not 2013 <= y <= 2018:
        return listed
    S.load()
    ours = [str(r["gid"]) for r in fetch("select gid from box where pid=? and s=? and ty=? and gid>0 and m>0 order by d", [int(pid), y, ty])]
    out, new = [], [e for e in ours if e not in set(listed)]
    at = {e: i for i, e in enumerate(ours)}
    for e in listed:
        while new and e in at and at[new[0]] < at[e]:
            out.append(new.pop(0))
        out.append(e)
    return out + new


def fetch(sql, P=()):
    c = S.cur().execute(sql, list(P))
    k = [d[0] for d in c.description]
    return [dict(zip(k, r)) for r in c.fetchall()]


SPLIT = {"num": ("array_to_string(nums,', ')", "Number"), "pos": ("lp", "Position"), "dow": ("isodow(d)", "Day")}  # splits by a dated fact: SQL and column name


def gamey(q):
    """True when season totals aren't enough and single games are needed."""
    return any(k in q for k in ("dates", "months", "xmas", "opp", "home", "start", "rnd", "gn", "asof", "left", "rest", "part", "lead", "wi", "wo", "h2h", "win", "margin", "mins", "first", "last", "clutch", "qs", "unit", "score", "garb", "inj", "pull", "blow", "drop", "shot", "age", *F.WORN, *F.GAME)) or bool(q.get("conds")) or bool({"rec", "w", "dd", "td"} & set(q.get("metrics", []))) or q.get("by") in ("month", "opp", "home", "win", *SPLIT) or q.get("group", "ht") not in HISOWN


RATIO = {"fgp": ("fg", "fga"), "f2p": ("fg", "f3", "fga", "f3a"), "f3p": ("f3", "f3a"), "ftp": ("ft", "fta"), "efg": ("fg", "f3", "fga"), "ts": ("pts", "fga", "fta")}
PAIR = {"fgp": ("fg", "fga"), "f2p": ("fg-f3", "fga-f3a"), "f3p": ("f3", "f3a"), "ftp": ("ft", "fta")}
PAIRS = ",".join(f"sum({x}) filter ({' and '.join(c + ' is not null' for c in RATIO[k])}) {k}_{i}" for k, ab in PAIR.items() for i, x in enumerate(ab))  # makes and attempts from the games that have both


def groups(q, pids, key, tick=lambda t: None, min_g=0):
    """Add up the picked games. key: SQL for the group. Returns {group: {"n":..., "sums":[per season], totals...}}."""
    old_ok = not gamey(q)
    sql, P = where(q, pids, data.FIRST if old_ok else 0)  # whole seasons before 1993-94 come from the official totals
    rows = fetch(f"select {key} k,pid,s,arg_max(n,d) n,arg_max(tm,d) tm,arg_max(tid,d) tid,{AGG},{PAIRS} from ({sql}) group by all", P)
    if old_ok:
        lo, hi = q.get("seasons") or [0, 3000]
        t = q.get("ty", 2)
        w = f"ty{'>0' if t == 23 else '=' + str(int(t))} and s between {lo} and {hi}" + (f" and pid in ({','.join(map(str, pids))})" if pids is not None else "") + ("" if not q.get("team") else f" and tm in ({','.join(repr(a) for a, f in data.FRANCHISE.items() if f == q['team'])})")
        if q.get("exc"):
            w += f" and pid not in ({','.join(map(str, q['exc']))})"
        if pids is None and q.get("nth"):
            w += f" and exists(select 1 from seas z where z.pid=old.pid and z.s=old.s and z.n between {int(q['nth'][0])} and {int(q['nth'][1])})"
        if t_ := F.sql(q, F.PLAYER):
            w += f" and pid in (select pid from bio where {' and '.join(t_)})"
        rows += fetch(f"select {key} k,pid,s,any_value(n) n,arg_max(tm,g) tm,0 tid,sum(g) g,case when count(m)=count(*) then sum(g) else 0 end n_sec,null w,coalesce(sum(m),0)*60 sec,sum(g) act," + ",".join(f"sum({k}) {k},case when count({k})=count(*) then sum(g) else 0 end n_{k}" for k in [*STATS, "trb"]) + f",null pm,0 n_pm,null p20,null p30,null p40,null dd,null td,null hi,{PAIRS} from old where {w} and s<{data.FIRST} group by all")
    out = {}
    for r in sorted(rows, key=lambda r: (r["s"], str(r["tm"]))):  # so a player's teams are listed in the order he played for them
        g = out.setdefault(r["k"], {"pid": r["pid"], "n": r["n"], "g": 0, "w": 0, "sec": 0, "act": 0, "n_sec": 0, "ss": set(), "tms": {}, "sums": [], "tot": dict.fromkeys(COLS, 0), "cnt": dict.fromkeys(COLS, 0), "dd": 0, "td": 0, "p20": 0, "p30": 0, "p40": 0, "hi": 0, "pair": {k: [0, 0] for k in PAIR}, "s": r["s"], "tid": r["tid"]})
        if r["s"] >= g["s"]:
            g["s"], g["n"], g["tid"] = r["s"], r["n"], r["tid"]
        g["ss"].add(r["s"])
        g["tms"][r["tm"]] = g["tms"].get(r["tm"], 0) + r["g"]
        for k in ("g", "sec", "act", "n_sec"):
            g[k] += r[k] or 0
        for k in ("w", "dd", "td", "p20", "p30", "p40"):
            g[k] = None if r[k] is None or g[k] is None else g[k] + r[k]
        g["hi"] = max(g["hi"], r["hi"] or 0)
        for k in COLS:
            g["tot"][k] += float(r[k] or 0)
            g["cnt"][k] += r["n_" + k]
        for k, z in g["pair"].items():
            z[0], z[1] = z[0] + float(r[k + "_0"] or 0), z[1] + float(r[k + "_1"] or 0)
        p = [float(r[k] or 0) for k in STATS]
        if r["orb"] is None:
            p[STATS.index("drb")] = float(r["trb"] or 0)
        g["sums"].append({"s": r["s"], "p": p, "sec": float(r["sec"] or 0), "n": r["g"], "w": r["w"] or 0, "p20": r["p20"] or 0, "p30": r["p30"] or 0, "p40": r["p40"] or 0, "dd": r["dd"] or 0, "td": r["td"] or 0})
    return {k: g for k, g in out.items() if g["g"] >= min_g}


def advanced(q, G, pids, key):
    """Swap the box-score sums for full play-by-play rows, which usage, on/off, Box Plus/Minus and per-100 numbers need. The only way to get those numbers, so what is missing is worked out here and goes with every group."""
    if sources(q) in ("seg", "trash"):
        raise Unsure("Usage, on/off, ratings and per-100 numbers aren’t available for part of a game. Try points, shooting, rebounds or assists.")
    sql, P = where(q, pids)
    cur = S.cur().execute(f"select {key} k,pid,gid,s,win,pm,coalesce(m0,0) m0,coalesce(m1,0) m1,coalesce(gs,0) gs from ({sql}) left join (select gid,pid,m0,m1,gs from gar) using(gid,pid)", P)
    a = cur.fetchnumpy()
    cut = 1 if q.get("garb") == 1 else 0
    names = {str(k): k for k in G}
    every = collections.Counter(a["k"][a["s"] >= data.FIRST_PBP].tolist())
    gone = None
    if cut:  # leaving garbage time out has already dropped the games without play-by-play, so those are counted on their own
        s0, P0 = where({z: v for z, v in q.items() if z != "garb"}, pids)
        gone = {str(z["k"]): z["n"] for z in fetch(f"select {key} k,count(*) n from ({s0}) z left join (select gid,pid,ok gok from gar) g using(gid,pid) where s>={data.FIRST_PBP} and not coalesce(gok,false) group by 1", P0)}
    for g in G.values():
        # From here on every number, the box-score ones too, comes from the games that have play-by-play, so tops and bottoms always match.
        g["adv"], g["sums"], g["g"], g["w"], g["sec"], g["n_sec"], g["ss"], g["tot"], g["cnt"] = 0, [], 0, 0, 0, 0, set(), dict.fromkeys(COLS, 0), dict.fromkeys(COLS, 0)
    for y in pbp_years([int(a["s"].min()), int(a["s"].max())]) if len(a["s"]) else []:
        m = a["s"] == y
        i, ok = S.adv(y, a["pid"][m], a["gid"][m], cut)
        ks = a["k"][m]
        if i is None:
            continue
        win, pm = a["win"][m][ok], np.ma.filled(a["pm"][m][ok].astype(float), np.nan)
        miss = np.stack([a[z][m][ok] * (1 if not cut else a["gs"][m][ok] == 0) for z in ("m0", "m1")], 1).astype(float)  # with garbage time cut, nobody knows which part the missing basket was in
        i, ks = i[ok], ks[ok]
        full = S.rows[y][i, 2 * SEC] > 0
        i, ks, win, pm, miss = i[full], ks[full], win[full], pm[full], miss[full]
        if not len(i):
            continue
        u, inv = np.unique(ks.astype(str), return_inverse=True)
        R = S.rows[y][i].astype(np.float64)
        T = np.zeros((len(u), R.shape[1]))
        np.add.at(T, inv, R)
        poss = R[:, POSS] + R[:, POSS + 1] + (0 if cut else R[:, SEC + POSS] + R[:, SEC + POSS + 1])  # on-court possessions, both teams
        B = np.zeros(len(u))
        np.add.at(B, inv, S.bpm[y][i, cut] * poss)
        n = np.bincount(inv)
        L = R[:, :NS] + (0 if cut else R[:, SEC:SEC + NS])
        at = lambda k: L[:, STATS.index(k)]
        ten = sum((x >= 10).astype(int) for x in (at("pts"), at("orb") + at("drb"), at("ast"), at("stl"), at("blk")))
        big = {"p20": at("pts") >= 20, "p30": at("pts") >= 30, "p40": at("pts") >= 40, "dd": ten >= 2, "td": ten >= 3}
        big = {z: np.bincount(inv, v) for z, v in big.items()}
        for j, k in enumerate(u):
            if names.get(k) not in G:
                continue
            g = G[names[k]]
            g["adv"] += int(n[j])
            seg = T[j, :SEC] if cut else T[j, :SEC] + T[j, SEC:2 * SEC]
            line = dict(zip(STATS, map(float, seg[:NS])))
            line |= {"trb": line["orb"] + line["drb"], "pm": float(np.nansum(pm[inv == j]))}
            for c in COLS:
                g["tot"][c] += line[c]
                g["cnt"][c] += int(np.sum(~np.isnan(pm[inv == j]))) if c == "pm" else int(n[j])
            g["g"] += int(n[j])
            g["w"] += int(win[inv == j].sum())
            g["sec"] += float(seg[NS])
            g["n_sec"] += int(n[j])
            g["ss"].add(int(y))
            g["sums"].append({"s": int(y), "seg": [data.unflat(T[j, :SEC]), data.unflat(T[j, SEC:2 * SEC])], "cut": cut, "n": int(n[j]), "m": miss[inv == j].sum(0).tolist(), "w": int(win[inv == j].sum()), **{z: int(v[j]) for z, v in big.items()}, "bpm": float(B[j])})
            for z in big:
                g[z] = (g[z] if len(g["sums"]) > 1 else 0) + int(big[z][j])
    for k in [k for k, g in G.items() if not g["sums"]]:
        del G[k]
    for k, g in G.items():
        g["all"] = every.get(k, g["g"]) if gone is None else g["g"] + gone.get(str(k), 0)
        g["short"] = (g["all"] - g["g"]) * 20 > g["all"]  # value() gives no total for such a group, whoever asks
    k = next((k for k in q["metrics"] if k in ("ws", "vorp")), None)
    if k and q.get("agg") == "total" and (lost := sum(g["all"] - g["g"] for g in G.values())) * 20 > (total := sum(g["all"] for g in G.values())):  # numbers that are added up need every game
        raise Unsure(f"{lost:,} of these {total:,} games have no play-by-play, too many to add up {called(q, k)}. I can give the rate, {STAT[k][0]}.", ["the total"], rate=True)
    return G


def measure(q, G, adv=False):
    """Attach metrics to every group."""
    if not G:
        return G
    basis = q.get("basis", "game")
    for g, m in zip(G.values(), calc([{"sums": g["sums"]} for g in G.values()], basis)):
        g["raw"], g["txt"], g["poss"] = m["raw"], m["text"], m["poss"]
    if q.get("agg") == "total" and {"ws", "vorp"} & set(q.get("metrics", [])):  # season by season and then added up, the way they are published
        one = [(g, y) for g in G.values() for y in sorted(g["ss"])]
        part = lambda g, y: [z for z in g["sums"] if z["s"] == y]
        for g in G.values():
            g["whole"] = {"ws": 0, "vorp": 0}
        for (g, y), m in zip(one, calc([{"sums": part(g, y)} for g, y in one])):
            g["whole"]["ws"] += (m["raw"]["ws"] or 0) * sum(z["sec"] if "sec" in z else z["seg"][0]["sec"] + (0 if z["cut"] else z["seg"][1]["sec"]) for z in part(g, y)) / 2880
            g["whole"]["vorp"] += (m["raw"]["vorp"] or 0) * sum(z["n"] for z in part(g, y)) / 82
    return G


def comma(x):
    return f"{x:,.0f}" if float(x) == int(x) else f"{float(data.dec(x)):,.1f}"


def known(g, k):
    """In how many of these games the stat was recorded. Before the three-point line nobody made or tried a three, so those are known zeroes."""
    cs = inputs(k) if k in LIN or k in NEEDS or k in ("min", "ts", "rts", "fgp", "efg", "f2p", "ftp", "ftr", "tpar") else []
    if k in ("f3", "f3a", "f3p") and max(g["ss"]) < 1980:
        return 0
    n = [g["n_sec"] if c == "m" else g["cnt"][c] for c in cs]
    return min(n, default=g["g"])


def value(q, g, k):
    """(number to sort by, text) for one stat of one group. None when it can't be known."""
    have = known(g, k)
    if not have or have < g["g"] and (k not in LIN and k != "min" and k not in ("fgp", "f2p", "f3p", "ftp") or len(LIN.get(k, "1")) > 1):
        return None, "–"
    if k == "gp":
        return g["g"], str(g["g"])
    if k in ("w", "rec"):
        return (None, "–") if g["w"] is None else (g["w"] if k == "w" else g["w"] / max(1, g["g"]), str(g["w"]) if k == "w" else f"{g['w']}–{g['g'] - g['w']}")
    if k in ("dd", "td"):
        return g[k], "–" if g[k] is None else str(g[k])
    if k == "rts" and min(g["ss"]) < 1980:
        return None, "–"
    basis = q.get("basis", "game")
    if k in LIN or k == "min":
        t = g["sec"] / 60 if k == "min" else sum(g["tot"][c] * w for c, w in LIN[k].items())
        if q.get("agg") == "total":
            return t, comma(float(data.dec(t, 0)))
        if have < g["g"] and basis != "game" or basis == "36" and g["n_sec"] < g["g"]:
            return None, "–"
        d = have if basis == "game" or k == "min" else g["sec"] / 60 / 36 if basis == "36" else g.get("poss", 0) / 100
        if not d:
            return None, "–"
        if k == "pm":
            return t / d, signed(t / d)
        return t / d, f"{data.dec(t / d)}"
    if k in ("ws", "vorp") and q.get("agg") == "total" and g.get("short"):
        return None, "–"
    if k in ("ws", "vorp") and q.get("agg") == "total" and g["raw"].get(k) is not None:  # added up, the way they are published
        t = g["whole"][k] if "whole" in g else g["raw"][k] * (g["sec"] / 60 / 48 if k == "ws" else g["g"] / 82)
        return t, data.dec(t)
    if have < g["g"]:  # makes and attempts from the same games
        a, b = g["pair"][k]
        return (a / b, f"{data.dec(100 * a / b)}%") if b else (None, "–")
    x = g["raw"].get(k)
    return x, (g["txt"].get(k) or "–") if x is not None else "–"


# ---------- words ----------
def nm(p):
    return S.names.by[p]["n"]


def last(p):
    return re.sub(r"^\S+ ", "", nm(p)) if " " in nm(p) else nm(p)


def possess(n):
    return f"{n}’s"


def ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def day(d):
    d = datetime.date.fromisoformat(d) if isinstance(d, str) else d
    return f"{d:%b} {d.day}, {d.year}"


def andlist(x):
    x = list(x)
    return x[0] if len(x) == 1 else ", ".join(x[:-1]) + " and " + x[-1]


def cond_text(c, noun=True):
    k, op, v = c["k"], c["op"], c["v"]
    if k == "any":
        return "either " + ", or ".join(alt_text(a) for a in c["alts"]) if any(len(a["conds"]) > 1 for a in c["alts"]) else "either " + " or ".join(alt_text(a) for a in c["alts"])
    if isinstance(v, str):
        a, b = STAT[k][0], STAT[v][0]
        return {">": f"more {a} than {b}", ">=": f"at least as many {a} as {b}", "<": f"fewer {a} than {b}", "<=": f"no more {a} than {b}", "=": f"as many {a} as {b}"}[op]
    if k == "win":
        return "wins" if v else "losses"
    if k == "dbl":
        return {2: "double-doubles", 3: "triple-doubles", 4: "quadruple-doubles"}[v]
    x = f"{v * 100:g}%" if STAT[k][2] == "pct" else f"{v:g}"
    name = STAT[k][0]
    if STAT[k][2] == "pct":
        return f"{ {'>=': 'at least ', '>': 'over ', '<': 'under ', '<=': 'at most ', '=': 'exactly '}[op]}{x} {'shooting' if k == 'fgp' else name.replace(' percentage', '')}"
    if v == 1:
        name = name[:-1] if name.endswith("s") and k != "pra" else name
    return {"=": f"{'no' if v == 0 else 'exactly ' + x} {name}", ">=": f"{x}+ {name}" if v > 1 else f"at least {x} {name}", ">": f"more than {x} {name}", "<": f"fewer than {x} {name}", "<=": f"{x} or fewer {name}"}[op]


def conds_text(cs):
    lo = {c["k"]: c for c in cs if c["op"] == ">="}
    used, out = set(), []
    for i, c in enumerate(cs):
        if c["op"] == "<=" and c["k"] in lo:
            continue
        hi = next((x for x in cs if x["k"] == c["k"] and x["op"] == "<="), None) if c["op"] == ">=" else None
        out.append(f"{c['v']}–{hi['v']} {STAT[c['k']][0]}" if hi else cond_text(c))
    return andlist(out)


def alt_text(a):
    """One part of an "or" in words: "30+ points at home"."""
    if a.get("opp") in ("east", "west"):
        a = {**a, "opp": EAST if a["opp"] == "east" else WEST}
    has = {k for k in a if k != "conds"}
    said = [t for k, _, t in parts({"kind": "stat", "players": [], "ty": 2, **{k: v for k, v in a.items() if k not in F.KEYS}}) if k in has] + [F.phrase(k, a[k], True)[1] for k in F.used(a)]
    return " ".join([*([conds_text(a["conds"])] if a.get("conds") else []), *said]).replace("(only the wins among them)", "in wins")


F.WORDS = alt_text


def opp_text(o):
    return "Eastern Conference teams" if sorted(o) == EAST else "Western Conference teams" if sorted(o) == WEST else "the " + andlist(TEAM[t] for t in o)


QN = {1: "first", 2: "second", 3: "third", 4: "fourth"}
CHIP = {}


def parts(q, pid=None):
    """Every limit in the query as (key, chip label, wording for the sentence)."""
    out, cur = F.parts(q, bool(pid or q["players"])), espn.current_season()
    add = lambda k, chip, text: out.append((k, chip, text))
    ty = q.get("ty", 2)
    N = {1: "rookie", 2: "second", 3: "third"}
    unit = lambda n: ("game" + "s" * (n > 1) if not q.get("pre") or "win" not in q else "win" + "s" * (n > 1) if q["win"] else "loss" + "es" * (n > 1))
    if q.get("exc"):
        t = andlist(nm(p) for p in q["exc"]).replace(" and ", " or ")
        add("exc", f"Not {t}", f"other than {t}")
    if q.get("first"):
        add("first", f"First {q['first']} {unit(2)}", f"over {'his' if pid else 'their'} first {q['first']} {'playoff ' if ty == 3 else ''}{unit(q['first'])}")
    if q.get("last"):
        add("last", f"Last {q['last']} {unit(2)}", f"over {'his' if pid else 'their'} last {q['last']} {'playoff ' if ty == 3 else ''}{unit(q['last'])}")
    if q.get("each"):
        ts = [next(z for z in parts({**q, "each": None, "career": None, **e}, p) if z[0] in ("seasons", "nth", "dates", "age")) for p, e in zip(q["players"], q["each"])]
        add("seasons", " vs. ".join(z[1] for z in ts), andlist(f"{re.sub('^in his ', 'in ' + possess(last(p)) + ' ', z[2])}" if z[0] == "nth" else f"{z[2]} for {last(p)}" for p, z in zip(q["players"], ts)))
    elif q.get("nth"):
        a, b = q["nth"]
        t = f"{N.get(a, ordinal(a))} season" if a == b else f"first {b} seasons" if a == 1 else f"{N.get(a, ordinal(a))} to {N.get(b, ordinal(b))} seasons"
        y = q.get("seasons")
        league = not pid and not q["players"] and y
        add("nth", t[0].upper() + t[1:], f"in {'his' if pid else 'their' if a != b or q['players'] else 'a'} {t}" + (f" ({season_label(y[0])})" if a == b and pid and y else ""))
        if league:
            add("seasons", season_label(y[0]) if y[0] == y[1] else f"{season_label(y[0])} to {season_label(y[1])}", f"in {season_label(y[0])}" if y[0] == y[1] else f"from {season_label(y[0])} to {season_label(y[1])}")
        elif not pid and not q["players"] and q["kind"] in ("best", "find", "streak", "leaders"):
            add("career", "All seasons", "since 2002-03" if plays(q) else "all-time" if q["kind"] == "leaders" and not (q.get("cnt") or gamey(q)) else f"since {season_label(q.get('lo') or floor(q))}")
    elif q.get("seasons"):
        a, b = q["seasons"]
        if q["players"] and q["kind"] not in ("team", "teams", "leaders"):  # never name a season after he retired
            z = max(S.names.by[p]["z"] for p in q["players"])
            b = min(b, z) if a <= z else b
        t = season_label(a) if a == b else f"{season_label(a)} to {season_label(b)}" if a > 1947 else f"Before {season_label(b + 1)}"
        add("seasons", t, ("in " if a == b else "from " if a > 1947 else "") + (t if a > 1947 else t.lower()))
    if q.get("dates") and not q.get("age"):  # also beside a season: "in the 2024 playoffs before May 21"
        a, b = q["dates"]
        t = day(a) if a == b else f"Since {day(a)}" if not b else f"Before {day((datetime.date.fromisoformat(b) + datetime.timedelta(1)).isoformat())}" if not a else f"{day(a)} to {day(b)}"
        add("dates", t, ("on " + t if a == b else "since " + t[6:] if not b else "before " + t[7:] if not a else "from " + t))
    elif not any(q.get(k) for k in ("each", "nth", "seasons", "first", "last")):
        k = q["kind"]
        pbp = plays(q)
        add("career", "Career" if pid or q["players"] else "All seasons", "in his career" if pid else "in their careers" if q["players"] else "since 2002-03" if pbp else f"since {season_label(q.get('lo') or floor(q))}" if k in ("best", "find", "streak", "team", "teams") or q.get("cnt") or gamey(q) else "all-time")
    if q.get("age"):
        a, b = q["age"]
        t = f"at age {a}" if a == b else f"before turning {b + 1}" if a == 0 else f"from age {a} on" if b >= 60 else f"from age {a} to {b}"
        add("age", t[0].upper() + t[1:], t)
    if ty == 3 or ty == 23:
        rn = {1: "First round", 2: "Second round", 3: "Conference finals", 4: "NBA Finals"}.get(q.get("rnd"))
        g = q.get("gn")
        one = g and q["kind"] in ("stat", "compare") and q.get("seasons") and q["seasons"][0] == q["seasons"][1]
        add("ty", rn or ("Playoffs" if ty == 3 else "Regular season + playoffs"), ("of " if one and rn else "in ") + f"the {rn if rn == 'NBA Finals' else rn.lower()}" if rn else "in the playoffs" if ty == 3 else "counting the playoffs")
        if g:
            add("gn", f"Game {g}", f"in Game {g}" if one else f"in Game {g}s")
    else:
        add("ty", "Regular season", "")
    if q.get("team"):
        add("team", club(q, q["team"]), f"for the {club(q, q['team'])}")
    if q.get("opp"):
        t = opp_text(q["opp"])
        add("opp", "vs. " + t.replace("the ", ""), "against " + t)
    if q.get("h2h"):
        add("h2h", "vs. " + nm(q["h2h"]), "when facing " + nm(q["h2h"]))
    if "home" in q:
        add("home", "Home" if q["home"] else "Away", "at home" if q["home"] else "on the road")
    if q.get("months"):
        t = andlist(datetime.date(2000, m, 1).strftime("%B") for m in q["months"])
        add("months", t, "in " + t)
    if q.get("xmas"):
        add("xmas", "Christmas", "on Christmas")
    if q.get("part"):
        t = f"{q['part'][0]} {'the All-Star break' if q['part'][1] == 'asb' else 'Christmas'}"
        add("part", t[0].upper() + t[1:], t)
    if q.get("lead"):
        side, n, k = q["lead"]
        by, at = f" by {n}+" if n > 1 or not k else "", {1: " after the first quarter", 2: " at halftime", 3: " after three quarters"}.get(k, "")
        t = f"{'trailing' if side == 'trail' else 'leading'}{by}{at}"
        add("lead", t[0].upper() + t[1:] + ("" if k else " at any point"), f"when {t}" if k else f"in games they {'trailed' if side == 'trail' else 'led'}{by} at some point")
    if "win" in q:
        add("win", "Wins" if q["win"] else "Losses", ("" if q.get("pre") else "(only the wins among them)" if q["win"] else "(only the losses among them)") if (q.get("first") or q.get("last")) and q["kind"] != "teams" else "in wins" if q["win"] else "in losses")
    if q.get("margin"):
        a, b = q["margin"]
        t = f"decided by {b} or fewer" if a <= 1 else f"decided by {a} or more" if b >= 99 else f"decided by {a} to {b}"
        add("margin", t[0].upper() + t[1:], f"in games {t}")
    if q.get("mins"):
        a, b = q["mins"]
        t = f"{a}+ minutes" if b >= 99 else f"{b} or fewer minutes" if a == 0 else f"{a} to {b} minutes" if a != b else f"exactly {a} minutes"
        add("mins", t, f"when playing {t}")
    if "start" in q:
        add("start", "As a starter" if q["start"] else "Off the bench", "as a starter" if q["start"] else "off the bench")
    if q.get("rest"):
        a, b = q["rest"]
        t = "on back-to-backs" if b == 0 else f"on {a}+ days of rest" if b >= 99 else f"on {a} day{'s' * (a != 1)} of rest"
        add("rest", t[3].upper() + t[4:], t)
    if q.get("wi"):
        add("wi", f"With {nm(q['wi'])}", f"with {nm(q['wi'])} playing")
    if q.get("wo"):
        add("wo", f"Without {nm(q['wo'])}", f"without {nm(q['wo'])}")
    if q.get("clutch"):
        add("clutch", "Clutch", "in the clutch")
    if q.get("score"):
        a, b = q["score"]
        t = ("with the score tied" if a == b == 0 else f"with the score within {b}" if a == -b else f"with his team ahead by {a}{'+' if b >= 60 else f' to {b}' if b != a else ''}" if a > 0 else f"with his team behind by {-b}{'+' if a <= -60 else f' to {-a}' if b != a else ''}" if b < 0
             else "with his team ahead or tied" if a == 0 and b >= 60 else "with his team behind or tied" if b == 0 and a <= -60 else f"with the score between {abs(a)} {'down' if a < 0 else 'up'} and {abs(b)} {'down' if b < 0 else 'up'}")
        t = t if pid or q["players"] else t.replace("his team", "their team")
        add("score", t[5:][0].upper() + t[6:], t)
    if q.get("left"):
        t = f"last {q['left']} minutes" if q["left"] > 1 else "last minute"
        add("left", t[0].upper() + t[1:], f"in the {t} of " + ("the fourth quarter" if q.get("qs") == [4] else "games"))
    if q.get("asof"):
        add("asof", f"As of {day(q['asof'])}", f"through {day(q['asof'])}")
    if q.get("qs") and not q.get("unit"):
        t = {(1, 2): "first half", (3, 4): "second half", (5,): "overtime"}.get(tuple(q["qs"])) or andlist({5: "overtime"}.get(x) or QN[x] for x in q["qs"]) + " quarter" * (q["qs"][-1] != 5)
        add("qs", t[0].upper() + t[1:], "" if q.get("left") and q["qs"] == [4] else f"in {'the ' * (t != 'overtime')}{t}")
    if q.get("garb") == 1:
        add("garb", "No garbage time", "without garbage time")
    if q.get("garb") == 2:
        add("garb", "Garbage time only", "in garbage time")
    drops = [t for k, t in (("inj", "injury exits"), ("pull", "games he was pulled from"), ("blow", "blowouts he sat late in")) if q.get(k)]
    for k, t in (("inj", "injury exits"), ("pull", "pulled games"), ("blow", "blowouts")):
        if q.get(k):
            add(k, f"No {t}", "")
    if drops:
        out.append(("", "", "leaving out " + andlist(drops)))
    return out


SAY = [*F.PLAYER, "exc", "lead", "clutch", "score", "left", "qs", "gn", "ty", "first", "last", "opp", "h2h", "home", "start", "win", "margin", "mins", "rest", "wi", "wo", "months", "xmas", *F.GAME, "part", "garb", ""]


def scope_text(q, pid=None, skip=()):
    ps = [x for x in parts(q, pid) if x[2] and x[0] not in skip]
    return " ".join(t for k, _, t in sorted(ps, key=lambda x: SAY.index(x[0]) if x[0] in SAY else 90))


BASIS = {"game": "per game", "36": "per 36 minutes", "100": "per 100 possessions"}


def called(q, k):
    """A stat's name. Win Shares and VORP lose their "per" when they are added up."""
    return {"ws": "Win Shares", "vorp": "VORP"}[k] if k in ("ws", "vorp") and q.get("agg") == "total" else STAT[k][0]


def beside(q, g, k):
    """The other reading of an average: ", 1,021 in all" next to 33.1 a game, or ", 33.1 per game" next to 1,021."""
    if q.get("basis", "game") != "game" or g["g"] < 2 or k in ("ws", "vorp") and len(g["ss"]) > 1 or not (k in ("ws", "vorp") or STAT[k][2] == "avg" and k != "pm"):
        return ""
    total = q.get("agg") == "total"
    t = value({**q, "agg": "avg" if total else "total"}, g, k)[1]
    unit = {"ws": "per 48 minutes", "vorp": "per 82 games"}.get(k, "per game")
    return "" if t == "–" else f"{t} {unit}" if total else f"{t} {'in all' if known(g, k) == g['g'] else 'on record'}"


def metric_phrase(q, g, k):
    """'averaged 24.3 points per game', 'shot 36.1% on threes'..."""
    _, t = value(q, g, k)
    has = "has " if espn.current_season() in g["ss"] and not (q.get("dates") and q["dates"][1]) else ""
    name, kind = called(q, k), STAT[k][2]
    if t == "–":
        return f"has no {name} on record"
    if k == "rec":
        return f"{'is' if has else 'was'} {t}"
    if k == "gp":
        return f"{has}played {t} games"
    if kind == "cnt":
        return f"{has or ''}{'had' if has else 'had'} {t} {name}" if t != "1" else f"{has}had 1 {name[:-1]}"
    if k == "pm" and q.get("agg") != "total":
        return f"{has}averaged {t} plus/minus {BASIS[q.get('basis', 'game')]}"
    if kind == "avg":
        if q.get("agg") == "total":
            return {"pts": f"{has}scored {t} points", "min": f"{has}played {t} minutes", "f3": f"{has}made {t} threes", "fgm": f"{has}made {t} field goals", "ftm": f"{has}made {t} free throws"}.get(k, f"{has}{'had' if has else 'had'} {t} {name}")
        return f"{has}averaged {t} {name} {'per game' if k == 'min' else BASIS[q.get('basis', 'game')]}"
    if k in ("ws", "vorp") and q.get("agg") == "total":
        return f"{'has' if has else 'had'} {t} {name}"
    if k == "ws":
        return f"{has}averaged {t} {name}"
    return {"fgp": f"{has}shot {t} from the field", "f3p": f"{has}shot {t} on threes", "f2p": f"{has}shot {t} on twos", "ftp": f"{has}shot {t} on free throws"}.get(k) or (f"{'has' if has else 'had'} a {name} of {t}" if name[0] not in "aeo" or name[:3] in ("eff",) and False else f"{'has' if has else 'had'} an {name} of {t}")


# ---------- filling in what wasn't said ----------
def settle(q, tick):
    """Fill in defaults, and remember which ones were assumed so the page can show them."""
    q, cur, kind = dict(q), espn.current_season(), q["kind"]
    a = set(q.get("assumed", []))
    P = q["players"]
    timed = any(k in q for k in ("each", "seasons", "nth", "dates", "first", "last", "career", "age"))
    if not timed:
        a.add("seasons")
        live = lambda p: S.names.by[p]["z"] >= cur
        if kind in ("stat",) and P and live(P[0]) and not any(k in q for k in ("wo", "wi")) and q.get("ty", 2) == 2 and not q.get("by") and not F.used(q):
            q["seasons"] = [cur, cur]
        elif q.get("by") == "season" and kind in ("team", "teams", "leaders"):
            q["career"] = 1
        elif kind == "team" and not q.get("xmas"):
            q["seasons"] = [cur, cur]
        elif kind in ("leaders", "find") and not P and (set(F.used(q)) - {"conf"} or any(q.get(z) for z in ("whole", "group", "exc")) or q.get("order") in ODDEST):
            q["career"] = 1
        elif kind in ("leaders", "find", "teams") and not P and not q.get("per") and not q.get("rankof") and q.get("ty", 2) != 3 or q.get("rankof"):
            q["seasons"] = [cur, cur]
        elif kind in ("leaders", "teams") and q.get("ty") == 3 and not q.get("per"):
            y = cur if fetch(f"select 1 from box where s={cur} and ty=3 limit 1") else cur - 1
            q["seasons"] = [y, y]
        else:
            q["career"] = 1
    if "months" in q and not timed and q.get("seasons") == [cur, cur] and not fetch(f"select 1 from box where s={cur} and month(d) in ({','.join(map(str, q['months']))}) limit 1"):
        q["seasons"] = [cur - 1, cur - 1]
    if q.get("part", ["before"])[0] != "before" and not timed and q.get("seasons") == [cur, cur] and not fetch(f"select 1 from box b where s={cur} and " + ("exists(select 1 from brk z where z.s=b.s and b.d>=z.d1)" if q["part"][1] == "asb" else "d>=make_date(s-1,12,25)") + " limit 1"):
        q["seasons"] = [cur - 1, cur - 1]  # it hasn't come yet this season
    if "ty" not in q:
        a.add("ty")
        q["ty"] = 23 if kind == "find" and P or kind == "h2h" or q.get("dates") and kind == "find" else 2
    if kind == "team" and not q["metrics"]:
        q["metrics"] = ["pts"] if q.get("garb") else ["rec"]
    if kind == "best" and not q["metrics"]:
        q["metrics"] = ["pts"]
    if kind == "leaders" and not q["metrics"] and not q.get("cnt") and not q.get("shot"):
        q["metrics"] = [q["having"][0]["k"]] if q.get("having") else ["pts"]
    if q["metrics"][:1] == ["f3p"] and kind == "leaders" and q.get("agg") == "total":
        q.pop("agg")
    a = {k for k in a if k in ("seasons", "ty")}
    q["assumed"] = sorted(a)
    if "each" not in q and "seasons" not in q and "dates" not in q and "nth" not in q and "age" not in q and "first" not in q and "last" not in q:
        q["career"] = 1
    return q


def for_player(q, p, tick, i=None):
    """The same query with anything relative to a player ('rookie season', 'at age 25', 'injury exits') pinned down."""
    q = dict(q)
    if q.get("each"):
        q |= q.pop("each")[q["players"].index(p) if i is None else i]
    by = S.names.by[p]
    if q.get("nth"):
        ys = [r["s"] for r in fetch(f"select s from box where pid={p} and ty=2 union select s from old where pid={p} and ty=2 order by 1")]
        a, b = q["nth"]
        if len(ys) < a:
            raise Unsure(f"{by['n']} hasn’t played {a} seasons.")
        q["seasons"] = [ys[a - 1], ys[min(b, len(ys)) - 1]]
    if q.get("age"):
        if p > 10**9:
            raise Unsure(f"I don’t have a birth date for {by['n']}.")
        m = re.match(r"(\d+)/(\d+)/(\d+)", espn.bio(p).get("dob") or "")
        if not m:
            raise Unsure(f"I don’t have a birth date for {by['n']}.")
        born = lambda n: datetime.date(int(m[3]) + n, int(m[2]), min(int(m[1]), 28) if int(m[2]) == 2 else int(m[1]))  # ESPN writes day/month/year
        lo, hi = q["age"]
        q["dates"] = [born(lo).isoformat() if lo else None, (born(hi + 1) - datetime.timedelta(1)).isoformat() if hi < 60 else None]
    if any(q.get(k) for k in ("inj", "pull", "blow")):
        q["drop"] = tagged(q, p, tick)
    return q


def tagged(q, p, tick):
    """Games the comparison page would drop as injury exits, benchings or blowouts, from the page's own rows and reason checks."""
    import app, concurrent.futures as cf, fast, reasons
    tys = (2, 3) if q.get("ty") == 23 else (q.get("ty", 2),)
    pid, asks = str(p), []
    if S.names.by[p]["a"] >= data.FIRST_PBP and q.get("first") and not any(k in q for k in ("seasons", "opp", "home", "months", "dates", "team")):
        asks = [("first", q["first"], tys[0])]
    else:
        sql, P = where({k: v for k, v in q.items() if k not in ("drop", "conds", "clutch", "qs", "unit", "score", "garb", "left")}, [p])
        for r in fetch(f"select distinct s,ty from ({sql}) order by 1", P):
            if r["s"] < data.FIRST_PBP:
                raise Unsure("Injury exits can only be spotted from 2002-03 on, when play-by-play starts.")
            asks.append(("season", r["s"], r["ty"]))
    games = []
    for a in asks:
        got, failed = fast.pieces({(y, e): [pid] for y, e, _ in app.picks_of(pid, *a)}, lambda i, n: tick(f"Checking {nm(p)}’s games for early exits ({i} of {n})"))
        try:
            games += app.player(pid, *a, got, set(failed))["games"]
        except HTTPException as e:
            if e.status_code == 404:
                continue  # none of that kind; the answer itself says so
            raise Unsure(e.detail)

    def look(g):
        try:
            z = reasons.review(p, int(g["id"]), g["s"], g["ty"], g["review"])
        except Exception:
            return
        if z.get("tag") and (not g.get("tag") or not g.get("confirmed") or z.get("confirmed")):
            g.update(z)
    todo = [g for g in games if g.get("review")]
    if todo:
        tick(f"Reading game reports for {nm(p)}")
        with cf.ThreadPoolExecutor(6) as ex:
            list(ex.map(look, todo))
    return [int(g["id"]) for g in games if g.get("tag") and q.get(g["tag"])] or [0]


# ---------- answers ----------
MAIN = ["pts", "reb", "ast", "stl", "blk", "fgp", "f3p", "ftp", "ts"]


def stat_cols(q, extra):
    base = ["min", *MAIN]
    return [*dict.fromkeys([*(k for k in extra if k != "rec"), *base])]


def head(k, q):
    t = STAT[k][1]
    if k in ("ws", "vorp") and q.get("agg") == "total":
        return "Win Shares" if k == "ws" else "VORP"
    return "Total " + t if q.get("agg") == "total" and STAT[k][2] == "avg" else t


def table(q, G, labels, metrics, first="Season", title=None):
    ks = stat_cols(q, metrics)
    wl = all(g["w"] is not None for g in G)
    qa = {**q, "agg": None}
    tot = q.get("agg") == "total"
    asked = [k for k in ks if k in metrics]
    return {"title": title, "cols": [first, "G", *(["W–L"] if wl else []), *(head(k, q if k in asked else qa) for k in ks)], "hl": [2 + wl + ks.index(k) for k in asked],
            "rows": [[lab, str(g["g"]), *([value(q, g, "rec")[1]] if wl else []), *(value(q if k in asked else qa, g, k)[1] for k in ks)] for lab, g in zip(labels, G)]}


def game_table(q, rows, title, metrics=(), who=False, shown=25):
    extra = [k for k in metrics if k in LINE and k not in ("pts", "reb", "ast", "min") and k != "dbl"]
    extra += [k for k in dict.fromkeys(c["k"] for c in asked(q)) if k in LINE and k not in ("pts", "reb", "ast", "min", "dbl", "fgp", "f3p", "ftp") and k not in extra]
    part = q.get("unit")
    cols = [*(["Player"] if who else []), "Date", "Game", "Result", *(["Quarter" if part == "quarter" else "Half"] if part else []), "MIN", "PTS", "REB", "AST", *(STAT[k][1] for k in extra), "FG", "3P", "FT"]
    out = []
    for r in rows:
        x = lambda k: "–" if r[k] is None else str(int(r[k]))
        ex = lambda k: "–" if (v := line_value(r, k)) is None else f"{data.dec(v * 100)}%" if STAT[k][2] == "pct" else f"{v:+.0f}".replace("-", "−") if k == "pm" else f"{data.dec(v)}" if k == "gmsc" else f"{v:.0f}"
        out.append([*([r["n"]] if who else []), day(r["d"]), f"{'vs.' if r['h'] else 'at'} {r['opp']}" + (" (playoffs)" if r["ty"] == 3 and q.get("ty") != 3 else ""), f"{'W' if r['win'] else 'L'} {r['sc']}–{r['osc']}", *([ordinal(r["part"])] if part else []),
                    "–" if r["sec"] is None else data.dec(r["sec"] / 60, 0), x("pts"), x("trb"), x("ast"), *map(ex, extra), f"{x('fg')}-{x('fga')}", f"{x('f3')}-{x('f3a')}", f"{x('ft')}-{x('fta')}"])
    hl = [cols.index(STAT[k][1]) for k in dict.fromkeys([*metrics, *(c["k"] for c in asked(q))]) if k in STAT and STAT[k][1] in cols]
    at = 1 + (who and not hl == [])  # the stat asked about goes right after who and when, where a phone shows it
    order = [*range(at), *hl, *(i for i in range(at, len(cols)) if i not in hl)]
    return {"title": title, "cols": [cols[i] for i in order], "rows": [[r[i] for i in order] for r in out], "hl": [*range(at, at + len(hl))], "shown": shown}


def line_value(r, k):
    f = {c: None if r[c] is None else float(r[c]) for c in COLS}
    if k == "dunk":
        return r.get("dunk")
    if k in LIN:
        return None if any(f[c] is None for c in LIN[k]) else sum(f[c] * w for c, w in LIN[k].items())
    if k == "min":
        return None if r["sec"] is None else r["sec"] / 60
    if k == "gmsc":
        return None if f["tov"] is None or f["orb"] is None else f["pts"] + .4 * f["fg"] - .7 * f["fga"] - .4 * (f["fta"] - f["ft"]) + .7 * f["orb"] + .3 * f["drb"] + f["stl"] + .7 * f["ast"] + .7 * f["blk"] - .4 * f["pf"] - f["tov"]
    if any(f[c] is None for c in RATIO[k]):
        return None
    a, b = {"fgp": lambda: (f["fg"], f["fga"]), "f3p": lambda: (f["f3"], f["f3a"]), "ftp": lambda: (f["ft"], f["fta"]), "f2p": lambda: (f["fg"] - f["f3"], f["fga"] - f["f3a"]), "efg": lambda: (f["fg"] + .5 * f["f3"], f["fga"]), "ts": lambda: (f["pts"] / 2, f["fga"] + .44 * f["fta"])}[k]()
    return a / b if b else None


EARLY_GAPS = "Many box scores from before 1955-56 are lost, so some of those games are missing here."


def flaws(pid, ss, ks, ty=2):
    """A line about seasons whose games don't add up to a player's official totals."""
    cs = {c for k in ks for c in (("pts", "trb", "ast") if k in ("dbl", "dd", "td") else inputs(k) if k in LIN or k in RATIO or k == "min" else ("pts",))}
    if not ss or min(ss) >= data.FIRST or not cs:
        return []
    n = fetch(f"select count(distinct s) n from flaw where pid={int(pid)} and s in ({','.join(map(str, ss))}) and ty in ({'2,3' if ty == 23 else ty}) and k in ({','.join(map(repr, sorted(cs)))})", [])[0]["n"]
    return [f"Old box scores from {n} of these seasons don’t add up exactly to {nm(pid)}’s official totals, so this can be slightly off." if n > 1 else f"The old box scores from one of these seasons don’t add up exactly to {nm(pid)}’s official totals, so this can be slightly off."] if n else []


def gaps(x, p, ks):
    """What the box scores behind a search through one player's games don't have."""
    out, (sql, P) = [], where({k: v for k, v in x.items() if k not in ("conds", "mins")} | {"conds": []}, [p])
    cols = sorted({c for k in ks for c in (("trb", "ast") if k == "dbl" else inputs(k))} - {"f3", "f3a"} | ({"m"} if "mins" in x else set()))
    if not cols or S.names.by[p]["a"] > 1985 or sources(x) != "full":
        return out
    r = fetch(f"select count(*) g,min(s) s,list(distinct s) ss," + ",".join(f"count({c}) {c}" for c in cols) + f" from ({sql})", P)[0]
    if r["s"] and r["s"] < 1956:
        out.append(EARLY_GAPS)
    names = {"pts": "Points", "trb": "Rebounds", "ast": "Assists", "stl": "Steals", "blk": "Blocks", "tov": "Turnovers", "m": "Minutes", "fga": "Shot attempts", "fta": "Free throw attempts", "orb": "Offensive rebounds", "drb": "Defensive rebounds", "pf": "Fouls", "pm": "Plus/minus"}
    miss = {c: r["g"] - r[c] for c in cols if r[c] < r["g"] and c in names and r[c] / r["g"] < .999}
    if miss:
        c = max(miss, key=miss.get)
        out.append(f"{names[c]} are missing from the box scores of {miss[c]:,} of these {r['g']:,} games, so games may be left out.")
    return out + flaws(p, r["ss"], ks, x.get("ty", 2))


def notes_for(q, G, ks):
    out = []
    if not q["players"] and (gone := sum(g.get("all", g["g"]) - g["g"] for g in G)):
        out.append(f"{gone:,} game{'s' * (gone != 1)} without play-by-play {'are' if gone != 1 else 'is'} left out.")
    for k in ks:
        for g in G:
            n, name = known(g, k), STAT[k][0]
            if n == g["g"]:
                continue
            name = name[0].upper() + name[1:]
            if value(q, g, k)[0] is None:
                out.append(f"{BEGAN.get(NEEDS.get(k), f'{name} can’t be worked out for all of those games')}, so {'it isn’t' if n else 'there is nothing to'} show{'n' if n else ''} here.")
            else:
                pc = k in PAIR
                out.append(f"{'Shot attempts' if pc and k != 'ftp' else 'Free throw attempts' if pc else name} were recorded in {n:,} of these {g['g']:,} games" + (", so the real total is higher." if q.get("agg") == "total" else f", and the {'percentage' if pc else 'average'} uses those."))
    if gamey(q) and any(min(g["ss"]) < 1956 for g in G if g["ss"]):
        out.append(EARLY_GAPS)
    if gamey(q) and sources(q) == "full" and q["players"]:
        out += [z for g in G if g.get("pid") for z in flaws(g["pid"], g["ss"], ks, q.get("ty", 2))]
    if sources(q) != "full":
        if sources(q) == "seg" and not q.get("unit"):
            out.append("A game counts only if he played in that part of it, the way NBA.com does it.")
        if q.get("garb"):
            out.append("Garbage time starts in the fourth quarter once the lead is too big for the time left and a team has pulled its starters, the same rule as the comparison page." + (" Only games with garbage-time minutes are counted." if sources(q) == "trash" else ""))
        if q.get("clutch"):
            out.append("Clutch means the last five minutes of the fourth quarter or overtime with the score within five points.")
        if q.get("left"):
            out.append("The last minutes of the fourth quarter are counted, not overtime." if q.get("qs") == [4] else "The last minutes of the fourth quarter and of every overtime are counted.")
        elif q.get("qs") or q.get("unit"):
            out.append("Counted from play-by-play.")
        if not q["players"] and (q.get("career") or q.get("cut")):
            out.append(since(q))
    return out


def by_player(q, tick):
    """One group per player in the question, each with his own version of the query."""
    return gather(q, [(p, for_player(q, p, tick, i)) for i, p in enumerate(q["players"])], tick)


def newest(items, sep=", "):
    """The last three seasons in words: "28.4 in 2026-27, 26.6 in 2025-26 ... and earlier seasons below." items: (season, text), newest first."""
    said = [f"{t} in {season_label(y)}" for y, t in items[:3]]
    return (sep.join(said) + sep + "and earlier seasons below" if len(items) > 3 else andlist(said) if sep == ", " else sep.join(said)) + "."


def gather(q, asks, tick):
    out = []
    for p, x in asks:
        G = groups(x, [p], "pid", tick)
        if not G:
            out.append((p, x, None))
            continue
        if set(q["metrics"]) & ADV or q.get("basis") == "100":
            advanced(x, G, [p], "pid")
            if not G:
                raise Unsure(f"That needs play-by-play, which starts in 2002-03, and {nm(p)} has none for those games.")
        measure(x, G)
        out.append((p, x, next(iter(G.values()))))
    return out


def none_found(q, p=None, near=None):
    if p:
        i = q["players"].index(p) if q.get("each") and p in q["players"] else None
        mine = q if i is None else q["each"][i]  # in a comparison each player can have his own season
        D = mine.get("dates") or [None, None]
        a, b = mine.get("seasons") or [season_of(D[0]) or 0, season_of(D[1]) or 9999]
        A, Z = S.names.by[p]["a"], S.names.by[p]["z"]
        if a > Z or b < A:  # before or after his career: say when that was, and offer the nearest season of it when that has an answer
            more = []
            z = {k: v for k, v in (near or q).items() if k not in (*FOUND, "seasons", "dates", "career", "nth", "asof", "bare", "each", "months", "part", "rnd", "gn", "assumed", "_key", "text")}
            fit = lambda o, e: [min(max(y, S.names.by[o]["a"]), S.names.by[o]["z"]) for y in e.get("seasons") or [a, b]]
            each = (near or q).get("each") or [mine] * len(q["players"])
            own = [fit(o, e) for o, e in zip(q["players"], each)] if q["kind"] == "compare" and all(e.get("seasons") for e in each) else []  # only plain seasons can be moved
            if len({*map(tuple, own)}) > 1:
                z = {k: v for k, v in z.items() if k != "by"} | {"each": [{"seasons": y} for y in own]}
            else:
                z["seasons"] = own[0] if own else fit(p, mine)
            try:
                r = answer_one(settled(z), lambda t: None)[1] if own or len(q["players"]) == 1 else {"empty": 1}
                more = [{"t": title(z), "q": check(z)}] if not r.get("empty") and r.get("n") != 0 and r.get("value") != 0 else []
            except Unsure:
                pass
            s = (f"{nm(p)} {'had retired by then' if Z < espn.current_season() - 1 else 'hasn’t played since'}: his last NBA season was {season_label(Z)}." if a > Z else f"My records start in 1949-50, so I have none of {nm(p)}’s earlier games." if A == 1950 else f"{nm(p)} wasn’t in the NBA yet: his first NBA season was {season_label(A)}.")
            return {"sentence": s, "tables": [], "notes": [], "empty": 1, "suggestions": more}
    if q["kind"] == "teams" and q.get("team") and q.get("rank") == "diff":
        return {"sentence": f"I found no {'loss' if q.get('low') else 'win'} by the {TEAM[q['team']]} {scope_text(q, None, ('team',))}.", "tables": [], "notes": [], "empty": 1}
    who = nm(p) if p else f"the {TEAM[q['team']]}" if q.get("team") else "anyone"
    return {"sentence": f"I found no games for {who} {scope_text(q, p, () if p else ('team',))}{' with ' + conds_text(q['conds']) if q['conds'] else ''}.".replace("  ", " "), "tables": [], "notes": [], "empty": 1}


def a_stat(q, tick):
    p = q["players"][0]
    if q.get("shot"):
        return a_shots(q, tick)
    ks = q["metrics"] or ["pts", "reb", "ast"]
    (_, x, g), = by_player({**q, "metrics": ks}, tick)
    if not g:
        return none_found(q, p)
    ex = {"ss": g["ss"]}
    con = f" when he has {conds_text(q['conds'])}" if q["conds"] else ""
    sc = scope_text(x, p)
    avg = [k for k in ks if STAT[k][2] == "avg" and k not in ("pm", "min")]
    if g["g"] == 1 and q.get("basis", "game") == "game" and set(ks) <= {*avg, "min"}:  # one game has a stat line, not an average
        s = f"{nm(p)} had {andlist(value({**x, 'agg': 'total'}, g, k)[1] + ' ' + (STAT[k][0][:-1] if value({**x, 'agg': 'total'}, g, k)[1] == '1' and STAT[k][0].endswith('s') else STAT[k][0]) for k in ks)}"
    elif len(avg) > 1 and q.get("agg") != "total":
        has = "has " if espn.current_season() in g["ss"] else ""
        rest = [k for k in ks if k not in avg]
        s = f"{nm(p)} {has}averaged {andlist(value(x, g, k)[1] + ' ' + STAT[k][0] for k in avg)} {BASIS[q.get('basis', 'game')]}" + "".join(f" and {metric_phrase(x, g, k)}" for k in rest)
    else:
        s = f"{nm(p)}{'’s teams' if ks == ['rec'] else ''} " + re.sub(r"(,| and) (?:has )?shot (?=[\d.]+%)", r"\1 ", andlist(metric_phrase(x, g, k) for k in ks))
        if ks == ["rec"]:
            s = s.replace("’s teams is", "’s teams are").replace("’s teams was", "’s teams were")
    counted = f"{g['g']} game{'s' * (g['g'] != 1)}"
    if len(ks) == 1 and (ks == avg or ks == ["min"]) and g["g"] > 1 and q.get("basis", "game") == "game":  # the total beside an average, and the other way round
        total = q.get("agg") == "total"
        other = value({**x, "agg": "avg" if total else "total"}, g, ks[0])[1]
        if other != "–":
            counted += f", {other} per game" if total else f", {other} {STAT[ks[0]][0]} {'in all' if known(g, ks[0]) == g['g'] else 'on record'}"
    if len(ks) == 1 and len(RATIO.get(ks[0], "")) == 2 and known(g, ks[0]) == g["g"]:
        counted += f", {comma(g['tot'][RATIO[ks[0]][0]])} of {comma(g['tot'][RATIO[ks[0]][1]])}"
    said_n = q.get("first") == g["g"] or q.get("last") == g["g"] or "gp" in ks or ks == ["rec"]
    s = f"{s}{con} {sc}" + ("" if said_n else f" ({counted})") + "."
    notes = notes_for(x, [g], ks)
    tables = []
    by = q.get("by") or ("season" if len(g["ss"]) > 1 else None)
    if by:
        key = {"season": "s", "month": "month(d)", "opp": "oid", "home": "h", "win": "win", "quarter": None, **{k: v[0] for k, v in SPLIT.items()}}[by]
        if key:
            G = groups(x, [p], key if by != "season" else "s", tick)
            if set(ks) & ADV or q.get("basis") == "100":
                advanced(x, G, [p], key)
            measure(x, G)
            items = sorted(G.items(), key=lambda kv: (kv[0] - 9) % 12 if by == "month" else -kv[1]["g"] if by == "opp" else -(kv[0] or 0) if by == "dow" else -kv[1]["g"] if by in SPLIT else kv[0] if by == "season" else -int(kv[0]))
            lab = {"season": lambda k: f"{season_label(k)} {'/'.join(G[k]['tms'])}", "month": lambda k: datetime.date(2000, k, 1).strftime("%B"), "opp": lambda k: TEAM.get(k, "Other"), "home": lambda k: "Home" if k else "Away", "win": lambda k: "Wins" if k else "Losses", "num": lambda k: k or "Not known", "pos": lambda k: k or "Not known", "dow": lambda k: F.DAYS[k - 1]}[by]
            items = items[::-1] if by == "dow" else items
            if by == "season" and q.get("by") and len(items) > 1:
                one = len(ks) == 1
                what = andlist(called(q, k) if q["metrics"] else STAT[k][0] for k in ks) + (f" {BASIS[q.get('basis', 'game')]}" if any(STAT[k][2] == "avg" for k in ks) and q.get("agg") != "total" else "")
                s = f"{possess(nm(p))} {'total ' if one and q.get('agg') == 'total' and STAT[ks[0]][2] == 'avg' else ''}{what} by season{con}{(' ' + z) if (z := scope_text(x, p, ('career', 'seasons', 'nth'))) else ''}: " + newest([(k_, "/".join(value(x, v, k)[1] for k in ks)) for k_, v in items[::-1]])
                items = items[::-1]
            tables.append(table(x, [v for _, v in items] + ([g] if len(items) > 1 else []), [lab(k) for k, _ in items] + (["All"] if len(items) > 1 else []), ks, {"season": "Season", "month": "Month", "opp": "Opponent", "home": "", "win": "", **{k: v[1] for k, v in SPLIT.items()}}[by]))
            if by in SPLIT:
                when = spells(x, p, key)
                said = [k for k, _ in items]
                for row, k in zip(tables[-1]["rows"], said):
                    row.insert(1, ", ".join(f"{a:%b %Y} – {b:%b %Y}" for a, b in (when[k] if by != "dow" else [(min(a for a, _ in when[k]), max(b for _, b in when[k]))])))
                for row in tables[-1]["rows"][len(said):]:
                    row.insert(1, "")
                tables[-1] |= {"cols": [tables[-1]["cols"][0], "When", *tables[-1]["cols"][1:]], "hl": [h + 1 for h in tables[-1]["hl"]]}
                each = lambda k: "/".join(value(x, G[k], z)[1] for z in ks)
                what = "/".join(called(q, z) for z in ks) + (f" {BASIS[q.get('basis', 'game')]}" if any(STAT[z][2] == "avg" for z in ks) and q.get("agg") != "total" else "")
                s = f"{possess(nm(p))} {what} by {F.NAME[{'pos': 'posn'}.get(by, by)]}{con} {sc}: " + ", ".join(f"{each(k)} {'in ' if by != 'dow' else 'on '}{lab(k) + 's' * (by == 'dow') if k else 'an unknown one'} ({G[k]['g']} games)" for k in said) + "."
                notes += F.notes({"num": ["1"]} if by == "num" else {"posn": ["C"]} if by == "pos" else {})
            if by in ("month", "opp") and len(ks) == 1 and len(items) > 1:
                few = max(1, round(.05 * g["g"])) if by == "month" else min(5, max(v["g"] for _, v in items))
                top = sorted(((value(x, v, ks[0]), k_, v["g"]) for k_, v in items if v["g"] >= few and value(x, v, ks[0])[0] is not None), key=lambda z: -z[0][0])
                if top:
                    s += f" The most is {'in' if by == 'month' else 'against the'} {lab(top[0][1])}: {top[0][0][1]} ({top[0][2]} game{'s' * (top[0][2] != 1)})" + (f", then {lab(top[1][1])} ({top[1][0][1]})" if len(top) > 1 else "") + (f", among opponents he played at least {few} times" if by == "opp" and few > 1 else "") + "."
            if by in ("home", "win") and len(items) == 2:
                k = ks[0]
                a, b = (value(x, v, k)[1] for _, v in items)
                s = f"{nm(p)}: {a} {STAT[k][0]}{' ' + BASIS[q.get('basis', 'game')] if STAT[k][2] == 'avg' and q.get('agg') != 'total' else ''} {'at home' if by == 'home' else 'in wins'} and {b} {'on the road' if by == 'home' else 'in losses'} {scope_text(x, p)}."
        else:
            items = [(n, groups({**x, "qs": [n]}, [p], "pid", tick)) for n in (1, 2, 3, 4)]
            items = [(n, measure(x, G)[p]) for n, G in items if G]
            tables.append(table(x, [v for _, v in items], [ordinal(n) for n, _ in items], ks, "Quarter"))
    else:
        tables.append(table(x, [g], [season_label(g["s"]) if len(g["ss"]) == 1 else "All"], ks))
        if gamey(x) or g["g"] <= 82:
            sql, P = where(x, [p])
            rows = fetch(f"{sql} order by d desc,gid desc limit 400", P)
            if rows and (gamey(q) or len(rows) <= 100):
                tables.append(game_table(x, rows, "The games", ks, shown=10))
    if "seasons" in q.get("assumed", []) and q.get("seasons") and not q["conds"] and not gamey(q):
        c = {**{k: v for k, v in q.items() if k != "seasons"}, "career": 1, "metrics": ks}
        (_, cx, cg), = by_player(c, tick)
        if cg and len(cg["ss"]) > 1:
            s = s[:-1] + f". Career: {andlist(value(cx, cg, k)[1] + ('' if STAT[k][2] != 'avg' or len(ks) == 1 else ' ' + STAT[k][0]) for k in ks)}."
            tables[0]["rows"].append(table(cx, [cg], ["Career"], ks)["rows"][0])
    return {"sentence": s, "tables": tables, "notes": notes, "value": {k: value(x, g, k)[0] for k in ks}, "n": g["g"]}


def spells(x, p, key):
    """{number, position or weekday: [(first day, last day), ...]}, a new pair every time it changed and came back."""
    sql, P = where(x, [p])
    out, was = {}, object()
    for r in fetch(f"select {key} k,d from ({sql}) order by d,gid", P):
        z = out.setdefault(r["k"], [])
        if r["k"] != was:
            z.append([r["d"], r["d"]])
        z[-1][1], was = r["d"], r["k"]
    return out


def left_out(q, tick):
    """How many players or games are left out because a fact the question uses isn't known for them, everything else matching."""
    ks, team = F.used(q), q["kind"] in ("team", "teams")
    if not ks or not set(ks) - {"dow", "mday"}:
        return []
    n = {k: [set(), set()] for k in (*ks, "mixed")}
    for i, p in enumerate(q["players"] or [None]):
        x = {k: v for k, v in (for_player(q, p, tick, i) if p else q).items() if k not in ("first", "last")} | {"_unknown": 1}
        sql, P = where(x, [p] if p else None)
        rows = fetch(f"select pid,gid,s,{','.join(f'({F.test(k, q[k])}) is null no_{k}' for k in ks)},nums is not null worn from b where (gid,pid) in (select (gid,pid) from ({sql}))", P)
        if not p and not gamey(q):  # whole careers from before the box scores
            a, z = q.get("seasons") or (0, 9999)
            rows += fetch(f"select distinct o.pid,0 gid,0 s,{','.join(f'({F.test(k, q[k])}) is null no_{k}' for k in ks)},false worn from old o left join bio using(pid) where o.s between {a} and {z} and o.ty{'>0' if q['ty'] == 23 else '=' + str(q['ty'])} and ({' and '.join(F.test(k, q[k]) for k in ks)}) is null")
        for r in rows:
            for k in ks:
                if r["no_" + k]:
                    if k in ("any", "not"):
                        n[k][0].add(r["pid"])
                    elif k == "num" and r["worn"]:
                        n["mixed"][0].add((r["pid"], r["s"]))
                    else:
                        n[k][k in F.GAME and k != "bday"].add(r["gid"] if k in F.GAME and k != "bday" else r["pid"])
    out, done = [], set()
    for k in ks:
        who, games = n[k]
        if (who or games) and F.NAME[k] not in done:
            done.add(F.NAME[k])
            t = f"{len(games):,} game{'s' * (len(games) != 1)}" if games else f"{len(who):,} player{'s' * (len(who) != 1)}" if not q["players"] else andlist(nm(p) for p in who)
            out.append(f"Left out: {t}, with too little on record to tell." if k in ("any", "not") else f"Left out: {t} with no {F.NAME[k]} on record.")
    if m := n["mixed"][0]:
        out.append(f"Left out: {len(m)} player-season{'s' * (len(m) != 1)} with more than one number for the same team, where not all of them fit.")
    return out


def side_note(q, p, f):
    """'He also has 3 in the playoffs' when a count or best left the playoffs out by default."""
    if "ty" in q.get("assumed", []) and q["ty"] == 2 and not q.get("first") and not q.get("last"):
        return f({**q, "ty": 3})


def n_games(x, p, tick):
    """How many games (or quarters, or halves) there were to count from."""
    y = {**x, "conds": []}
    return len(fetch(*where(y, [p]))) if x.get("unit") else sum(g["g"] for g in groups(y, [p], "pid", tick).values())


def things(q):
    """"triple-doubles", "games with 40+ points", "quarters with 20+ points"."""
    what, u = conds_text(q["conds"]), {"quarter": "quarters", "half": "halves"}.get(q.get("unit"), "games")
    return what if u == "games" and all(c["k"] in ("dbl", "win") for c in q["conds"]) else f"{u} with {what}"


def a_count(q, tick):
    p = q["players"][0]
    x = for_player(q, p, tick)
    n_all = n_games(x, p, tick)
    if not n_all:
        return none_found({**x, "conds": []}, p, q)
    sql, P = where(x, [p])
    rows = fetch(f"{sql} order by d desc,gid desc", P)
    thing = things(q)
    if len(rows) == 1:
        thing = re.sub("^games with", "game with", re.sub("^quarters with", "quarter with", re.sub("^halves with", "half with", thing))) if " with " in thing else thing[:-1]
    has = "has" if espn.current_season() <= (q.get("seasons") or [0, 9999])[1] and S.names.by[p]["z"] >= espn.current_season() and not q.get("dates") else "had"
    s = f"{nm(p)} {has} {len(rows) or 'no'} {thing} {scope_text(x, p)} ({len(rows)} of {n_all})."
    notes = notes_for(x, [{"ss": {q.get("seasons", [2003])[0]}, "cnt": collections.defaultdict(lambda: 1), "g": 0}], [])
    if q.get("show"):
        s = s[:s.rindex(" (")] + "."
    elif rows and len(q["conds"]) == 1 and q["conds"][0]["k"] in LIN and not isinstance(q["conds"][0]["v"], str):
        k = q["conds"][0]["k"]
        top = max(rows, key=lambda r: line_value(r, k) or 0)
        s = s[:-1] + f"; the most was {line_value(top, k):.0f} on {day(top['d'])}."
    notes += gaps(x, p, [c["k"] for c in asked(q)])
    m = side_note(x, p, lambda z: len(fetch(*where(z, [p]))))
    if m:
        notes.insert(0, f"He also has {m} in the playoffs.")
    t = [game_table(x, rows, "The games", q["metrics"])] if rows else []
    if rows and q.get("show") == "dates":
        s = s[:-1] + f": {andlist(day(r['d']) for r in rows[:6])}{f', and {len(rows) - 6} more below' if len(rows) > 6 else ''}." if len(rows) <= 6 else s[:-1] + f": {', '.join(day(r['d']) for r in rows[:6])} and {len(rows) - 6} more, listed below."
    if rows and q.get("show") == "opp":
        c = collections.Counter(("the " + club(x, r["oid"])) if r["oid"] in TEAM else r["opp"] for r in rows).most_common()
        said = [f"{a} ({b})" if b > 1 else a for a, b in c]
        s = s[:-1] + f", against {andlist(said) if len(said) <= 8 else ', '.join(said[:6]) + f' and {len(said) - 6} more teams, listed below'}."
        t.insert(0, {"title": "By opponent", "cols": ["Opponent", "How many"], "rows": [[a.removeprefix("the "), str(b)] for a, b in c], "hl": [1], "shown": 12})
    if q.get("by") or rows and len({r["s"] for r in rows}) > 1:
        c = collections.Counter(r["s"] for r in rows)
        if q.get("by"):
            sql, P = where({k: v for k, v in x.items() if k not in ("conds", "unit", "cnt")} | {"conds": []}, [p])
            c.update({r["s"]: 0 for r in fetch(f"select distinct s from ({sql})", P)})  # a season he played without one is a real zero
            s = f"{nm(p)} {has} {len(rows):,} {thing} {scope_text(x, p)}: " + newest([(k, str(v)) for k, v in sorted(c.items(), reverse=True)] if sum(v > 0 for v in c.values()) > 3 else [(k, str(v)) for k, v in sorted(c.items(), reverse=True) if v] or [(max(c), "0")])
        t.insert(0 if q.get("by") else len(t), {"title": "By season", "cols": ["Season", "How many"], "rows": [[season_label(k), str(v)] for k, v in sorted(c.items(), reverse=True)], "hl": [1]})
    return {"sentence": s, "tables": t, "notes": notes, "value": len(rows), "n": n_all}


ODDEST = {"youngest": ("d-born", "born", "Age"), "oldest": ("born-d", "born", "Age"), "tallest": ("-ht", "ht", "Height"), "shortest": ("ht", "ht", "Height")}


def a_oddest(q, tick):
    """The youngest, oldest, tallest or shortest player with such a game: each player's first one (his last for the oldest)."""
    how, need, col = ODDEST[q["order"]]
    sql, P = where(q)
    rows = fetch(f"select * from (select *,row_number() over (partition by pid order by d {'desc' if q['order'] == 'oldest' else ''},gid) nth_ from ({sql})) where nth_=1 and {need} is not null order by {how},d limit 100", P)
    if not rows:
        return none_found(q)

    def show(r):
        if need == "ht":
            return F.feet(r["ht"])
        b, d = r["born"], r["d"]
        y = d.year - b.year - ((d.month, d.day) < (b.month, b.day))
        last = datetime.date(b.year + y, b.month, b.day) if (b.month, b.day) != (2, 29) else datetime.date(b.year + y, 3, 1) if (d.month, d.day) >= (3, 1) or (d.month, d.day) < (2, 29) else datetime.date(b.year + y, 2, 28)
        return f"{y} years, {(d - last).days} days"
    r, what = rows[0], conds_text(q["conds"]) if q["conds"] else ""
    tie = [z for z in rows if need == "ht" and z["ht"] == r["ht"]]
    t = game_table(q, rows, None, q["metrics"], who=True, shown=max(10, q.get("limit", 0)))
    t["cols"].insert(1, col)
    for z, w in zip(t["rows"], rows):
        z.insert(1, show(w))
    t["hl"] = [1, *(h + 1 for h in t["hl"])]
    s = f"The {q['order']} player to have a {('' if what else 'game') if not what else what[:-1] if all(c['k'] == 'dbl' for c in q['conds']) else 'game with ' + what} {scope_text(q, None, ('career', 'ty') if q.get('ty') == 2 else ('career',))} {'is' if not tie[1:] else 'is a tie:'} {andlist(z['n'] for z in tie[:4]) if tie[1:] else r['n']}{f' and {len(tie) - 4} more' if len(tie) > 4 else ''}, {show(r)}{' old' if need == 'born' else ''}" + (f", on {day(r['d'])} {'against' if r['h'] else 'at'} {r['opp']}: {r['pts']} points, {r['trb']} rebounds and {r['ast']} assists" if not tie[1:] else "") + "."
    return {"sentence": re.sub(r"\s+", " ", s).replace(" ,", ","), "tables": [t], "notes": [f"One row per player: {'his last such game' if q['order'] == 'oldest' else 'his first such game'}.", *([since(q)] if q.get("career") or q.get("cut") else []), *lacks(q)], "value": show(r), "n": len(rows)}


def a_find(q, tick):
    if q.get("order") in ODDEST:
        return a_oddest(q, tick)
    who = q["players"]
    x = for_player(q, who[0], tick) if who else q
    sql, P = where(x, who[:1] or None)
    lim = q.get("limit", 1)
    first = q.get("order") == "first"
    rows = fetch(f"{sql} order by d {'' if first else 'desc'},gid {'' if first else 'desc'},pts desc limit {500 if not who else max(lim, 1)}", P)
    if not rows:
        return none_found(q, who[0] if who else None)
    what = conds_text(q["conds"]) if q["conds"] else ""
    thing = (what[:-1] if what.endswith("s") else what) if q["conds"] and all(c["k"] == "dbl" for c in q["conds"]) else f"game with {what}" if what else "game"
    r = rows[0]
    line = f"{r['pts']} points, {r['trb']} rebounds and {r['ast']} assists"
    if who:
        sc = scope_text(x, who[0], ("career", "ty", "last", "first"))
        s = f"{nm(who[0])}’s {'first' if first else 'most recent'} {thing} {sc} was on {day(r['d'])} {'against' if r['h'] else 'at'} {'the ' + team_then(r['oid'], r['d']) if r['oid'] in TEAM else r['opp']}{' in the playoffs' if r['ty'] == 3 else ''}: {line} in a {'win' if r['win'] else 'loss'}, {r['sc']}–{r['osc']}.".replace("  ", " ")
        if lim > 1 and len(rows) > 1:
            s = s.replace("was on", "came on")
        return {"sentence": s, "tables": [game_table(x, rows[:lim], "The games" if lim > 1 else None, q["metrics"])], "notes": notes_for(x, [], []) + gaps(x, who[0], [c["k"] for c in asked(q)]), "value": str(r["d"]), "n": len(rows[:lim])}
    if lim == 1:
        s = f"The {'first' if first else 'most recent'} {thing} {scope_text(x, None, ('career', 'ty'))} was by {r['n']} on {day(r['d'])} {'against' if r['h'] else 'at'} {r['opp']}: {line}.".replace("  ", " ")
        rows = rows[:10]
    else:
        names = list(dict.fromkeys(r["n"] for r in rows))
        s = f"There {'was 1' if len(rows) == 1 else f'were {len(rows)}' + ('+' if len(rows) == 500 else '')} {thing if len(rows) == 1 else (what if thing + 's' == what else 'games with ' + what)} {scope_text(x, None, ('ty',))}: {andlist(names[:4]) if len(names) <= 4 else ', '.join(names[:3]) + f' and {len(names) - 3} more'}."
    return {"sentence": s, "tables": [game_table(x, rows, None, q["metrics"], who=True)], "notes": ([since(q)] if q.get("career") or q.get("cut") else []) + lacks(q), "value": str(r["d"]), "n": len(rows)}


def each_stat(f, q, ks, tick):
    """The same question for every stat it names, one after the other."""
    out = [f({**q, "metrics": [k]}, tick) for k in ks]
    return {**out[0], "sentence": " ".join(o["sentence"] for o in out), "tables": [{**o["tables"][0], "title": STAT[k][0][0].upper() + STAT[k][0][1:]} for k, o in zip(ks, out) if o["tables"]], "notes": list(dict.fromkeys(n for o in out for n in o["notes"])), "value": {k: o.get("value") for k, o in zip(ks, out)}}


def a_best(q, tick):
    if len(q["metrics"]) > 1:
        return each_stat(a_best, q, q["metrics"], tick)
    who, k = q["players"], next((k for k in q["metrics"] if k in LINE), "pts")
    x = for_player(q, who[0], tick) if who else q
    att = {"fgp": "fga>=10", "f3p": "f3a>=5", "ftp": "fta>=8", "ts": "fga>=10", "efg": "fga>=10", "f2p": "fga>=10"}.get(k, "true")

    def run(z, n):
        sql, P = where(z, who[:1] or None)
        return fetch(f"select * from ({sql}) where {sql_line(k)} is not null and {att} order by {sql_line(k)} {'asc' if q.get('low') else 'desc'},d desc limit {n}", P)
    pos = q.get("pos", 1)
    rows = run(x, max(10, pos, q.get("limit", 10)))
    if not rows:
        return none_found(q, who[0] if who else None)
    if pos > len(rows):
        raise Unsure(f"There {'is' if len(rows) == 1 else 'are'} only {len(rows)} game{'s' * (len(rows) != 1)} {scope_text(x, who[0] if who else None)}, so there is no number {pos}.", [ordinal(pos)])
    r = rows[pos - 1]
    v = line_value(r, k)
    vt = f"{data.dec(v * 100)}%" if STAT[k][2] == "pct" else f"{v:+.0f}" if k == "pm" else f"{data.dec(v)}" if k == "gmsc" else f"{v:.0f}"
    ties = [t for t in rows if line_value(t, k) == v]
    name = STAT[k][0] if v != 1 else STAT[k][0].removesuffix("s")
    unit = f"in a {QN[q['qs'][0]] + ' ' if len(q.get('qs') or []) == 1 and q['qs'][0] < 5 else ''}{q['unit']}" if q.get("unit") else "in a game"
    word = "fewest" if q.get("low") else "highest" if STAT[k][2] in ("pct", "val") else "most"
    title = f"{ordinal(pos) + '-' if pos > 1 else ''}{word} {STAT[k][0]} {unit}"
    where_ = f"on {day(r['d'])} {'against' if r['h'] else 'at'} {'the ' + team_then(r['oid'], r['d']) if r['oid'] in TEAM else r['opp']}{' in the playoffs' if r['ty'] == 3 and q['ty'] != 3 else ''}"
    vtext = vt
    if who:
        s = f"{nm(who[0])}’s {title} {scope_text(x, who[0])} is {vtext}, {where_}" + (f", which he has done {len(ties)} times" if pos == 1 and 1 < len(ties) < len(rows) else "") + "."
    else:
        s = f"The {title} {scope_text(x)} is {vtext} by {r['n']}, {where_}" + (f", matched by {andlist(others)}" if pos == 1 and len(ties) < 5 and (others := [*dict.fromkeys(t['n'] for t in ties if t['n'] != r['n'])]) else "") + "."
    notes = notes_for(x, [], []) + (gaps(x, who[0], [k]) if who else [])
    if not who and (q.get("career") or q.get("cut")) and sources(q) == "full":
        notes.insert(0, since(q))
    notes += lacks(q)
    m = side_note(x, None, lambda z: run(z, 1))
    if m and pos == 1 and (line_value(m[0], k) > v) != bool(q.get("low")) and line_value(m[0], k) != v:
        w = line_value(m[0], k)
        notes.insert(0, f"The playoffs would change that: {f'{data.dec(w * 100)}%' if STAT[k][2] == 'pct' else f'{w:g}'}{'' if who else ' by ' + m[0]['n']} on {day(m[0]['d'])}.")
    if att != "true":
        notes.append(f"Only games with at least {att[-2:].strip('=')} attempts count.")
    return {"sentence": s, "tables": [{**game_table(x, rows[:max(pos, q.get("limit", 10))], None, [k], who=not who), **({"mark": pos - 1} if pos > 1 else {})}], "notes": notes, "value": v, "n": len(rows)}


def a_streak(q, tick):
    who = q["players"]
    if not who and not q.get("team"):
        x, pids = q, None
    elif who:
        x, pids = for_player(q, who[0], tick), who[:1]
    else:
        return a_team(q, tick)
    cs = q["conds"]
    if not cs:
        raise Unsure("A streak of what? Try “20+ point games”, “double-doubles” or “wins”.", ["streak"])
    if q.get("unit"):
        raise Unsure("Streaks here are counted in games, not quarters or halves.", [q["unit"]])
    P1 = []
    test = conds(q, P1)
    sql, P = where({**x, "conds": []}, pids)
    base = f"select *,({test}) ok2,row_number() over (partition by pid order by d,gid) a,row_number() over (partition by pid order by d desc,gid desc) z from ({sql})"
    runs = f"select pid,arg_max(n,d) n,count(*) len,min(d) d0,max(d) d1,min(z) z from (select *,sum(case when ok2 then 0 else 1 end) over (partition by pid order by a) grp from ({base})) where ok2 group by pid,grp"
    # the grouped window reuses the condition once, so its parameters come first
    rows = fetch(f"{runs} order by {'z,' if q.get('now') and who else ''}len desc,d1 desc limit 10" if who or not q.get("now") else f"select * from ({runs}) where z=1 order by len desc limit 10", [*P1, *P])
    what = conds_text(cs)
    unit = what if all(c["k"] in ("dbl", "win") for c in cs) else f"games with {what}"
    if who:
        now = next((r for r in rows if r["z"] == 1), None) or next(iter(fetch(f"select * from ({runs}) where z=1", [*P1, *P])), None)
        best = next(iter(fetch(f"{runs} order by len desc,d1 desc limit 1", [*P1, *P])), None)
        if q.get("now"):
            s = f"{nm(who[0])}’s current streak is {now['len']} straight {unit}, going back to {day(now['d0'])}." if now else f"{nm(who[0])} has no active streak of {unit}: his most recent game broke it."
            if best and (not now or best["len"] > now["len"]):
                s += f" His longest {scope_text(x, who[0])} is {best['len']}."
            val = now["len"] if now else 0
            rows.sort(key=lambda r: -r["len"])
        else:
            if not best:
                return none_found(q, who[0])
            s = f"{nm(who[0])}’s longest streak of {unit} {scope_text(x, who[0])} is {best['len']}, from {day(best['d0'])} to {day(best['d1'])}" + (", and it’s still going" if best["z"] == 1 and S.names.by[who[0]]["z"] == espn.current_season() and not gamey({**q, "conds": []}) else "") + "."
            val = best["len"]
    else:
        if not rows:
            return none_found(q)
        r = rows[0]
        s = f"{'The longest current streak' if q.get('now') else 'The longest streak'} of {unit} {scope_text(x)} is {r['len']} by {r['n']}, from {day(r['d0'])} to {day(r['d1'])}."
        val = r["len"]
    return {"sentence": s, "tables": [{"title": "Longest streaks", "cols": [*([] if who else ["Player"]), "Games", "From", "To"], "rows": [[*([] if who else [r["n"]]), str(r["len"]), day(r["d0"]), day(r["d1"])] for r in rows[:q.get("limit", 10)]], "hl": [0 if who else 1]}],
            "notes": notes_for(x, [], []) + ([since(q)] if not who and (q.get("career") or q.get("cut")) else []) + lacks(q) + (gaps(x, who[0], [c["k"] for c in cs]) if who else []) + ["Games he missed don’t break a streak."], "value": val, "n": len(rows)}


def a_shots(q, tick):
    """Anything about where or how shots were taken, for one player or as a ranking."""
    who, sh = q["players"], q["shot"]
    w, name = [], []
    if sh.get("kind"):
        w.append(f"kind='{sh['kind']}'")
        name.append(SHOTNAME[sh["kind"]])
    if sh.get("x"):
        raise Unsure("ESPN’s play-by-play doesn’t reliably mark alley-oops, so I can’t count them. Dunks work.", ["alley-oop"])
    if "three" in sh:
        w.append(f"three={sh['three']}")
    if sh.get("corner") is not None:
        w.append(f"{'' if sh['corner'] else 'not '}(abs(x-25)>=21 and y<=9)")
        w.append("three=1")
        name.insert(0, "corner" if sh["corner"] else "above-the-break")
    if sh.get("paint"):
        w.append("x between 17 and 33 and y<=14 and y>-6")
        name.append("in the paint")
    if "ast" in sh:
        w.append(f"made=1 and s0.ast={sh['ast']}")
        name.insert(0, "assisted" if sh["ast"] else "unassisted")
    if "lo" in sh:
        w.append(f"s0.d>={int(sh['lo'])}")
    if "hi" in sh:
        w.append(f"s0.d between 0 and {int(sh['hi'])}")
    if q.get("clutch"):
        w.append("clutch=1")
    if q.get("qs"):
        w.append(f"q in ({','.join(str(i) for i in q['qs'])})" if 5 not in q["qs"] else f"(q>4 or q in ({','.join(str(i) for i in q['qs'])}))")
    if q.get("garb") in (1, 2):
        w.append(f"garb={q['garb'] - 1}")
    if q.get("left"):
        w.append(f"q>=4 and 2880+300*greatest(q-4,0)-t<={60 * int(q['left'])}")
    three = sh.get("three")
    noun = "threes" if three == 1 else "twos" if three == 0 else "shots"
    pre = [n for n in name if not n.startswith("in the")]
    if pre and pre[-1] in ("dunk", "layup", "floater", "hook shot"):
        label = " ".join(pre) + "s"
    else:
        label = " ".join([*pre, noun])
    dist = "at the rim" if sh.get("hi") == 3 and three == 0 else "from midrange" if sh.get("lo") == 10 and three == 0 and "hi" not in sh else f"from {sh['lo']} to {sh['hi']} feet" if "lo" in sh and "hi" in sh else f"from {sh['lo']}+ feet" if "lo" in sh else f"from within {sh['hi']} feet" if "hi" in sh else ""
    if dist in ("at the rim", "from midrange"):
        label = "shots" if label == "twos" else label
    if sh.get("paint"):
        label, dist = "shots" if label == "twos" else label, "in the paint"
    label = f"{label} {dist}".strip()
    x = for_player(q, who[0], tick) if who else q
    gq = {k: v for k, v in x.items() if k not in ("clutch", "qs", "unit", "garb", "left")}
    sql, P = where(gq, who or None)
    fs = pbp_files("shots", x.get("seasons"))
    pf = f" and s0.pid in ({','.join(map(str, who))})" if who else ""
    base = f"select s0.*,g.s,g.n,g.d gd,g.opp,g.h,g.ty,g.tm,g.oid,g.win,g.sc,g.osc from {fs} s0 join ({sql}) g on g.gid=s0.gid and g.pid=s0.pid where {' and '.join(w) or 'true'}{pf}"
    notes = ["Shot distances come from ESPN’s play-by-play, which starts in 2002-03. Missed heaves at the buzzer aren’t counted."]
    if sh.get("kind") in ("step", "fade", "float", "turn", "pull", "dunk") and (q.get("seasons") or [0])[0] < 2013:
        notes.insert(0, "Before 2012-13 ESPN marked about a third of dunks as something else, so earlier totals are too low." if sh["kind"] == "dunk" else f"ESPN only began to name {SHOTNAME[sh['kind']]} shots in 2012-13, and not all of them in the first years, so earlier ones are missing.")
    if sh.get("far"):
        rows = fetch(f"{base} and made=1 order by s0.d desc,gd desc limit 10", P)
        if not rows:
            return none_found(q, who[0] if who else None)
        r = rows[0]
        return {"sentence": f"{nm(who[0]) + '’s longest made' if who else 'The longest made'} {'three' if three else 'shot'} {scope_text(x, who[0] if who else None)} is {r['d']} feet{'' if who else ' by ' + r['n']}, on {day(r['gd'])} {'against' if r['h'] else 'at'} {r['opp']}.", "notes": notes, "value": r["d"], "n": len(rows),
                "tables": [{"title": None, "cols": [*([] if who else ["Player"]), "Date", "Game", "Feet"], "rows": [[*([] if who else [r["n"]]), day(r["gd"]), f"{'vs.' if r['h'] else 'at'} {r['opp']}", str(r["d"])] for r in rows], "hl": [2 if who else 3]}]}
    if who:
        rows = fetch(f"select s,count(*) a,sum(made) m,count(distinct gid) g,sum(made*(2+three)) p from ({base}) group by 1 order by 1", P)
        allg = {r["s"]: r["g"] for r in fetch(f"select z.s,count(*) g from ({sql}) z join gar using(gid,pid) where gar.ok group by 1", P)}
        n = sum(allg.values())
        if not n:
            return none_found(q, who[0])
        a, m = sum(r["a"] for r in rows), sum(int(r["m"]) for r in rows)
        tot = fetch(f"select count(*) a from {fs} s0 join ({sql}) g on g.gid=s0.gid and g.pid=s0.pid where true{pf}", P)[0]["a"]
        sc = scope_text(x, who[0])
        has = "has " if max(allg) == espn.current_season() else ""
        kind = q.get("smetric")
        only = "ast" in sh or label == "dunks" and kind != "pct"
        s = f"{nm(who[0])} {has}made {comma(m)} {label} {sc}" + ("" if only else f" on {comma(a)} attempts ({data.dec(100 * (m / a))}%)" if a else "") + f", {data.dec(m / n)} a game." if only or kind != "pct" or not a else f"{nm(who[0])} {has}shot {data.dec(100 * (m / a))}% on {label} {sc} ({comma(m)} of {comma(a)})."
        if kind == "att" and a:
            s = f"{nm(who[0])} {has}taken {comma(a)} {label} {sc}, {data.dec(a / n)} a game, and made {data.dec(100 * (m / a))}%.".replace("Doncic taken", "Doncic took") if has else f"{nm(who[0])} took {comma(a)} {label} {sc}, {data.dec(a / n)} a game, and made {data.dec(100 * (m / a))}%."
        if kind == "pts":
            pts = sum(int(r["p"]) for r in rows)
            s = f"{nm(who[0])} {has}scored {comma(pts)} points on {label} {sc}, {data.dec(pts / n)} a game" + ("" if only or not a else f", making {data.dec(100 * (m / a))}% of them") + "."
        if q.get("by") and len(rows) > 1:
            s = f"{possess(nm(who[0]))} {label} by season: " + newest([(r["s"], f"{data.dec(100 * (r['m'] / r['a']))}% ({comma(r['m'])} of {comma(r['a'])})" if kind == "pct" else comma({"att": r["a"], "pts": r["p"]}.get(kind, r["m"])) + {"att": " taken", "pts": " points"}.get(kind, " made")) for r in rows[::-1]])
        rr = [[season_label(r["s"]), str(allg[r["s"]]), comma(r["m"]), *([] if only else [comma(r["a"]), f"{data.dec(100 * (r['m'] / r['a']))}%"]), f"{data.dec(r['m'] / allg[r['s']])}"] for r in rows]
        if len(rr) > 1:
            rr.append(["All", str(n), comma(m), *([] if only else [comma(a), f"{data.dec(100 * (m / a))}%"]), f"{data.dec(m / n)}"])
        if "ast" not in sh and a:
            notes.insert(0, f"That is {data.dec(100 * (a / max(1, tot)), 0)}% of his shots.")
        return {"sentence": s, "tables": [{"title": None, "cols": ["Season", "G", "Made", *([] if only else ["Taken", "%"]), "Made a game"], "rows": rr, "hl": [2 if kind != "pct" else 4]}], "notes": notes, "value": m / a if kind == "pct" and a else a if kind == "att" else sum(int(r["p"]) for r in rows) if kind == "pts" else m, "n": n}
    kind = q.get("smetric") or "made"
    each = q.get("agg") == "avg" and kind != "pct"
    vt_ = lambda v: f"{data.dec(v)}"
    ql = q.get("quals", [])
    if any(c["k"] not in ("gp", "att", "made") for c in ql):
        raise Unsure("For shot rankings I can set a minimum number of games, attempts or makes, but not that.", ["minimum"])
    played = {r["pid"]: r["g"] for r in fetch(f"select z.pid,count(*) g from ({sql}) z join gar using(gid,pid) where gar.ok group by 1", P)}
    rows = fetch(f"select pid,arg_max(n,gd) n,arg_max(tm,gd) tm,count(*) a,sum(made)::int m,sum(made*(2+three))::int p from ({base}) group by 1", P)
    rows = [{**r, "g": played.get(r["pid"], 1)} for r in rows]
    top = max((r["a"] for r in rows), default=0)
    need = max(5, round(top * .25)) if kind == "pct" and not any(c["k"] != "gp" for c in ql) else 0
    few = round(max(played.values(), default=1) * .5) if each and not ql else 0
    of = lambda r, k: {"gp": r["g"], "att": r["a"], "made": r["m"]}[k]
    rank = lambda r: r["m"] / r["a"] if kind == "pct" else {"att": r["a"], "pts": r["p"]}.get(kind, r["m"]) / (r["g"] if each else 1)
    rows = [r for r in rows if r["a"] >= need and r["g"] >= few and all(of(r, c["k"]) / (r["g"] if c.get("per") else 1) >= c["v"] for c in ql)]
    rows = sorted(rows, key=rank, reverse=not q.get("low"))[:q.get("limit", 10)]
    if not rows:
        return none_found(q)
    r = rows[0]
    vt = f"{data.dec(100 * (rank(r)))}%" if kind == "pct" else f"{data.dec(rank(r))}" if each else comma(rank(r))
    most = "worst" if q.get("low") and kind == "pct" else "best" if kind == "pct" else "fewest" if q.get("low") else "most"
    did = {"pct": f"shot the {most} percentage on", "att": f"took the {most}", "pts": f"scored the {most} points on"}.get(kind, f"made the {most}")
    s = f"{r['n']} {did} {label} {'per game ' if each else ''}{scope_text(x)}: {vt}{f' ({r['m']} of {r['a']})' if kind == 'pct' else ''}."
    least = [f"{c['v']} {({'gp': 'game', 'att': 'attempt', 'made': 'make'}[c['k']] + 's' * (c['v'] != 1))}{' per game' if c.get('per') else ''}" for c in ql] + [f"{need} attempts"] * bool(need) + [f"{few} games"] * bool(few)
    if least:
        notes.insert(0, f"Players with at least {andlist(least)}.")
    return {"sentence": s, "tables": [{"title": None, "cols": ["", "Player", "Team", "G", "Made", "Taken", "%", "PTS", *(["Per game"] if each else [])], "rows": [[str(i + 1), r["n"], r["tm"], str(r["g"]), comma(r["m"]), comma(r["a"]), f"{data.dec(100 * (r['m'] / r['a']))}%", comma(r["p"]), *([vt_(rank(r))] if each else [])] for i, r in enumerate(rows)], "hl": [8 if each else {"pct": 6, "att": 5, "pts": 7}.get(kind, 4)]}], "notes": notes, "value": vt, "n": len(rows)}


def threes_pace(s):
    """Made threes the league asked of a percentage leader, per game of an 82-game season."""
    return (25 if s < 1991 else 50 if s < 1995 else 82 if s < 1997 else 55 if s < 2014 else 82) / 82


def qualify(q, G, k, per):
    """Who counts in a ranking. Explicit minimums win; otherwise the league's own rules, scaled to games played so far."""
    ql = q.get("quals", [])
    if ql:
        most = max((g["g"] for g in G.values()), default=1)
        few = max(2, round(most * .25)) if all(c.get("per") for c in ql) and most > 3 else 0  # a per-game minimum alone would let one hot night win

        def ok(g):
            if g["g"] < few:
                return False
            for c in ql:
                key = c["k"]
                if k == "f2p" and key in ("att", "made"):
                    v = g["tot"]["fga"] - g["tot"]["f3a"] if key == "att" else g["tot"]["fg"] - g["tot"]["f3"]
                    if (v / g["g"] if c.get("per") else v) < c["v"]:
                        return False
                    continue
                if key == "att":
                    key = {"f3p": "f3a", "ftp": "fta", "f3": "f3a", "ftm": "fta"}.get(k, "fga")
                if key == "made":
                    key = {"f3p": "f3", "ftp": "ftm"}.get(k, "fgm")
                v = g["g"] if key == "gp" else g["sec"] / 60 if key == "min" else sum(g["tot"][x] * w for x, w in LIN[key].items())
                if (v / g["g"] if c.get("per") else v) < c["v"]:
                    return False
            return True
        t = []
        for c in ql:
            u = {"gp": "games", "min": "minutes", "made": "makes"}.get(c["k"]) or ({"f3p": "three-point attempts", "ftp": "free throw attempts"}.get(k, "attempts") if c["k"] == "att" else STAT[c["k"]][0])
            t.append(f"at least {c['v']} {u}{' per game' if c.get('per') else ''}")
        return ok, "Players with " + andlist(t) + (f", who played at least {few} games" if few else "") + "."
    if STAT[k][2] in ("cnt",) or q.get("agg") == "total" or q.get("cnt"):
        return (lambda g: True), None
    big = max((g["g"] for g in G.values()), default=1)
    if (q.get("seasons") or [0, 1])[0] == (q.get("seasons") or [0, 1])[1] and q.get("ty", 2) == 2:  # a traded player can get to 84
        big = min(big, 82)
    plain = not gamey(q) and q.get("ty", 2) == 2
    rate = {"f3p": ("f3", 1.0), "fgp": ("fg", 300 / 82), "ftp": ("ft", 125 / 82), "f2p": ("fg", 300 / 82)}.get(k)
    if sources(q) in ("seg", "trash") and (rate or k in ("ts", "efg", "rts", "tpar", "ftr", "atr", "tovp") or q.get("basis") == "36"):  # a few minutes a game: a quarter of what the busiest player has there
        timed = q.get("basis") == "36" or k in ("atr", "tovp")
        c, name = rate and (rate[0], {"f3p": "threes", "ftp": "free throws"}.get(k, "shots")) or (None, "")
        had = (lambda g: g["tot"][c] - (g["tot"]["f3"] if k == "f2p" else 0)) if c else (lambda g: g["sec"] / 60) if timed else (lambda g: g["tot"]["fga"])
        m = max(5, round(.25 * max(map(had, G.values()), default=0)))
        return (lambda g: had(g) >= m), f"Players with at least {m} {'made ' + name if c else 'minutes' if timed else 'shots'} there."
    if per == "all" or per == "range" and not plain:
        n = 400 if plain else max(5, round(big * .25))
        # A percentage needs makes, not games: the usual career minimums, the usual ones for the playoffs, or a share of them for a part of the games.
        made = {"f3p": ("f3", 250, 55), "fgp": ("fg", 2000, 150), "ftp": ("ft", 1200, 100), "f2p": ("fg", 2000, 150)}.get(k)
        if made:
            m = made[1] if plain else made[2] if not gamey(q) else min(made[1], max(min(15, max(5, round(rate[1] * big))), round(made[1] * big / 1600)))
            return (lambda g: g["tot"][made[0]] - (g["tot"]["f3"] if k == "f2p" else 0) >= m), f"Players with at least {m:,} makes."
        if k in ("ts", "efg", "rts", "tpar", "ftr"):
            return (lambda g: g["g"] >= n and g["tot"]["fga"] >= 5 * g["g"]), f"Players with at least {n} games and 5 shots a game."
        return (lambda g: g["g"] >= n), f"Players with at least {n} game{'s' * (n != 1)}."
    team = 82 if per == "season" else big
    n = min(400, max(1, round((.5 if per == "range" else .7) * team)))  # over several seasons, half as many games as the busiest player, never more than a career ranking asks
    if per == "season":
        need = lambda g: .7 * {2012: 66, 1999: 50, 2020: 72, 2021: 72}.get(g["s"], 82) if g["s"] < espn.current_season() else .7 * cur_games()
        text = "Players who played at least 70% of their team’s games."
        if q.get("ty") == 3:
            need, text = (lambda g: 5), "Players with at least 5 games."
        elif gamey(q):  # home games, one month: half or less of a season's games
            most = {}
            for g in G.values():
                most[g["s"]] = max(most.get(g["s"], 1), g["g"])
            need, text = (lambda g: .7 * most[g["s"]]), "Players with at least 70% as many such games as the busiest player that season."
        base = need
    else:
        base, text = (lambda g: n), f"Players with at least {n} game{'s' * (n != 1)}."
    if rate and per != "season":
        m = min({"f3p": 250, "ftp": 1200}.get(k, 2000), max(1, round((threes_pace(q["seasons"][0]) if k == "f3p" and one_season(q) else rate[1]) * big)))
        return (lambda g: g["tot"][rate[0]] - (g["tot"]["f3"] if k == "f2p" else 0) >= m), f"Players with at least {m} made {'threes' if k == 'f3p' else 'free throws' if k == 'ftp' else 'shots'}, the league’s own pace for a title. Say “min 5 attempts” to change that."
    if rate:
        return (lambda g: g["tot"][rate[0]] - (g["tot"]["f3"] if k == "f2p" else 0) >= (threes_pace(g["s"]) if k == "f3p" and q.get("ty") != 3 else rate[1]) * (10 if q.get("ty") == 3 and g["s"] < espn.current_season() else need(g)) / .7), "Players on the league’s own pace for a title."
    if k in ("ts", "efg", "rts", "tpar", "ftr"):
        return (lambda g: g["g"] >= base(g) and g["tot"]["fga"] >= 5 * g["g"]), text[:-1] + " and at least 5 shots a game."
    if k in ADV or q.get("basis") in ("36", "100") or k in ("atr", "tovp"):
        return (lambda g: g["g"] >= base(g) and g["sec"] / 60 >= 18 * g["g"]), text[:-1] + " and at least 18 minutes a game."
    return (lambda g: g["g"] >= base(g)), text


def cur_games():
    return fetch(f"select max(c) c from (select tid,count(distinct gid) c from box where s={espn.current_season()} and ty=2 group by 1)")[0]["c"] or 1


WIDE = ["min", "pts", "reb", "orb", "drb", "ast", "stl", "blk", "tov", "fgp", "f3p", "ftp", "ts"]
MOST = 2000  # rows of a ranking sent to the page


def merged(G):
    """Every group of a ranking as one."""
    out = {**next(iter(G.values())), "pid": None, "ss": set(), "sums": [], "tot": dict.fromkeys(COLS, 0), "cnt": dict.fromkeys(COLS, 0), "pair": {k: [0, 0] for k in PAIR}, **dict.fromkeys(("g", "sec", "act", "n_sec", "w", "dd", "td"), 0)}
    out.pop("raw", None)
    for g in G.values():
        out["ss"] |= g["ss"]
        out["sums"] += g["sums"]
        for k in ("g", "sec", "act", "n_sec", "w", "dd", "td"):
            out[k] = None if out[k] is None or g[k] is None else out[k] + g[k]
        for z in ("tot", "cnt"):
            for c in COLS:
                out[z][c] += g[z][c]
        for k, v in g["pair"].items():
            out["pair"][k] = [a + b for a, b in zip(out["pair"][k], v)]
    return out


def league(q, x, G, k, sc):
    """The whole group in one number, before the ranking: its total, or what its players did together. (sentence, notes)"""
    whole, n = merged(G), len(G)
    games = fetch(f"select count(distinct gid) n from ({(z := where(x, None))[0]})", z[1])[0]["n"] if q.get("cnt") or gamey(q) else 0
    by = f"{n:,} player{'s' * (n != 1)}" + (f" in {games:,} game{'s' * (games != 1)}" if games and not q.get("cnt") else "")
    if q.get("cnt"):
        return f"{whole['g']:,} {things(q)} {sc}, by {by}.", []
    if STAT[k][2] not in ("avg", "cnt") and k != "rec" or k not in LIN and k not in ("min", "gp", "dd", "td", "w", "rec"):
        measure(x, {0: whole})
    t = value(x, whole, k)[1]
    if t == "–":
        return "", []
    notes = notes_for({**x, "players": [0]}, [{**whole, "pid": None}], [k]) if known(whole, k) < whole["g"] else []
    if k == "gp":
        return f"{n:,} player{'s' * (n != 1)} {sc.replace('among players ', '', 1)}{f', in {games:,} games' if games else ''}.", notes
    if q.get("agg") == "total" or STAT[k][2] == "cnt":
        return f"{t} {called(q, k)} {sc}, by {by}.", notes
    return f"All {by} together: {t} {called(q, k)}{' ' + BASIS[q.get('basis', 'game')] if STAT[k][2] == 'avg' else ''}.", notes


def fact_cols(q, show, per):
    """What was filtered on, next to each player: the numbers he wore in these games, his height, his college."""
    ks = [k for k in F.used(q, F.PLAYER) if k in F.HEAD]
    ids = ",".join(str(int(g["pid"])) for g in show)
    if not ks or not ids:
        return [], {}
    span_ = f" and b.s between {q['seasons'][0]} and {q['seasons'][1]}" if q.get("seasons") else ""
    ok = " and ".join(F.test(k, q[k]) for k in ks)
    put = {"num": "array_to_string(list_sort(list_distinct(flatten(list(nums)))),', ')", "posn": "string_agg(distinct lp,', ' order by lp)", "ht": "any_value(ht)", "wt": "any_value(wt)", "born": "any_value(born)", "college": "any_value(college)", "country": "any_value(country)", "dy": "any_value(dy)", **{k: f"any_value({k})" for k in ("dr", "dp", "hand", "state", "town", "hs")}, "conf": "string_agg(distinct conf,'/' order by conf)"}
    src = f"b where pid in ({ids}) and {ok}{span_}" if set(ks) & F.WORN else f"bio where pid in ({ids})"
    one = per == "season" and set(ks) & F.WORN
    text = lambda k, v: "–" if v is None else F.feet(v) if k == "ht" else day(v) if k == "born" else v.title() if k == "conf" else str(v) or "None"
    return [F.HEAD[k] for k in ks], {(r["pid"], r["s"]): [text(k, r[k]) for k in ks] for r in fetch(f"select pid,{'s' if one else '0 s'},{','.join(f'{put[k]} {k}' for k in ks)} from {src} group by 1,2")}


GROUP = {"num": ("jersey number", "Number", "array_to_string(nums,',')"), "posn": ("position", "Position", "lp"), "team": ("team", "Team", "tid"), "college": ("college", "College", "college"), "country": ("country", "Country", "country"), "dy": ("draft year", "Draft", "dy"), "dp": ("draft pick", "Pick", "dp"), "ht": ("height", "Height", "ht"), "hand": ("shooting hand", "Hand", "hand"), "state": ("home state", "Born in", "state"), "town": ("hometown", "Born in", "town"), "hs": ("high school", "High school", "hs"), "conf": ("conference", "Conference", "conf"), "dow": ("weekday", "Day", "isodow(d)"), "month": ("month", "Month", "month(d)"), "opp": ("opponent", "Opponent", "oid"), "arena": ("arena", "Arena", "arena"), "city": ("city", "City", "city")}  # name, column, SQL over a game line
HISOWN = {"college", "country", "dy", "dp", "ht", "hand", "state", "town", "hs"}  # the same in every game of a player, so whole careers can use the published totals


def a_groups(q, tick):
    """Everyone's games added up by jersey number, college, team, weekday and so on, instead of by player."""
    by = q["group"]
    name, col, sql_ = GROUP[by]
    many = {"y": "ies"}.get(name[-1], name[-1] + "s")
    many = name[:-1] + many
    k = None if q.get("cnt") else q["metrics"][0]
    if k in ADV or q.get("basis") == "100":
        raise Unsure(f"I can rank {many} by box score numbers, not by that one.", [STAT[k][0] if k else "per 100"])
    words = lambda v: ([] if v in (None, "") else [F.DAYS[v - 1]] if by == "dow" else [datetime.date(2000, v, 1).strftime("%B")] if by == "month" else [TEAM.get(v)] if by in ("team", "opp") else [v] * (v != "" and "," not in v) if by == "num" else [F.SPOT.get(z, z) for z in v.split("-")] if by == "posn" else [z for z in v.split(F.NAMED[by]) if z] if by in ("college", "hs") else [v.title()] if by == "conf" else [F.feet(v)] if by == "ht" else [str(v)])
    sql, P = where(q)
    line = "count(*)" if not k or k == "gp" else f"sum({sql_line(k)})" if k in LIN or k == "min" else None
    if by in HISOWN and not gamey(q):
        of = {r["pid"]: words(r["v"]) for r in fetch(f"select pid,{sql_} v from bio")}
        G, B, P_ = groups(q, None, "pid", tick), {}, collections.defaultdict(list)
        for i, g in G.items():
            for z in of.get(i, []):
                B.setdefault(z, []).append(g)
                P_[z].append(((g["g"] if not k or k == "gp" else sum(g["tot"][c] * w for c, w in LIN[k].items()) if k in LIN else g["sec"]) if line else 0, g["n"]))
        R = {z: merged(dict(enumerate(v))) for z, v in B.items()}
    else:
        G, B, P_ = groups(q, None, sql_, tick), {}, collections.defaultdict(list)
        for v, g in G.items():
            for z in filter(None, words(v)):
                B.setdefault(z, []).append(g)
        R = {z: merged(dict(enumerate(v))) for z, v in B.items()}
        got = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, ""]))
        for r in fetch(f"select {sql_} v,pid,arg_max(n,d) n,{line or 0} t from ({sql}) group by 1,2", P):
            for z in filter(None, words(r["v"])):
                got[z][r["pid"]][0] += float(r["t"] or 0)
                got[z][r["pid"]][1] = r["n"]
        P_ = {z: list(map(tuple, v.values())) for z, v in got.items()}
    if not R:
        return none_found(q)
    n = {z: len(v) for z, v in P_.items()}
    notes, rate = [], k and STAT[k][2] in ("pct", "val") or k and STAT[k][2] == "avg" and q.get("agg") != "total"
    if rate:
        least = max(1, round(.02 * sum(g["g"] for g in R.values())))
        R = {z: g for z, g in R.items() if g["g"] >= min(least, max(x["g"] for x in R.values()))}
        notes.append(f"{many[0].upper() + many[1:]} with at least {least:,} player games.")
    measure(q, R)
    L = [(z, g, g["g"], f"{g['g']:,}") if not k else (z, g, *value(q, g, k)) for z, g in R.items()]
    L = sorted((r for r in L if r[2] is not None), key=lambda r: (r[2] if q.get("low") else -r[2], r[0]))
    if not L:
        return none_found(q)
    what = things(q) if not k else called(q, k) + (f" {BASIS[q.get('basis', 'game')]}" if rate and STAT[k][2] == "avg" else "")
    best = {z: max(v)[1] for z, v in P_.items()} if line and not rate else {}
    say = lambda z: ("the " + z if by in ("team", "opp") else "number " + z if by == "num" else "the " + F.ordinal(int(z)) + " pick" if by == "dp" else "the " + z + " draft" if by == "dy" else F.phrase("country", [z], False)[1].removeprefix("from ") if by == "country" else "the " + z if by == "conf" else z + "-handers" if by == "hand" else z + ("s" if by in ("posn", "dow") else ""))
    first = say(L[0][0])
    s = f"{first[0].upper() + first[1:]} {'have' if by in ('team', 'opp', 'posn', 'dow', 'hand') else 'has'} the {'lowest' if q.get('low') and rate else 'fewest' if q.get('low') else 'highest' if rate else 'most'} {what} by {name}{(' ' + t) if (t := scope_text(q)) else ''}: {L[0][3]}" + (f" by {n[L[0][0]]:,} player{'s' * (n[L[0][0]] != 1)}" if not rate else "") + (f", most of all {best[L[0][0]]}" if best and n[L[0][0]] > 1 else "") + (f". Next {'are' if len(L) > 2 or by == 'hand' else 'is'} {andlist(f'{say(z)} ({t})' for z, _, _, t in L[1:3])}" if len(L) > 1 else "") + "."
    rest, tot = [z for z in WIDE if z != k], not rate and k not in (None,)
    qa = {**q, "agg": "total" if tot or not k else None}
    body = [[str(i + 1), z, f"{n[z]:,}", *([f"{g['g']:,}"] if k and k != "gp" else []), t, *([best[z]] if best else []), *(value(qa, g, j)[1] for j in rest)] for i, (z, g, _, t) in enumerate(L)]
    if by == "conf":
        notes.append("The conference is the one his team was in that season. The two began in 1970-71.")
    if by in ("posn", "college", "hs"):
        notes.append(f"A player with more than one {name} counts for each, so the rows add up to more than the league.")
    if by == "num":
        notes.append("Seasons in which a player had more than one number for the same team aren’t counted, because nobody recorded which games.")
    if q.get("career") or q.get("cut"):
        notes += [since(q)] * gamey(q)
    if gamey(q):
        notes += lacks(q)
    return {"sentence": s, "tables": [{"title": "Totals" if tot or not k else "Per player game", "cols": ["", col, "Players", *(["Player games", head(k, q)] if k and k != "gp" else ["Player games"] if k else ["How many"]), *(["Leader"] if best else []), *(STAT[z][1] for z in rest)], "rows": body, "hl": [4 if k and k != "gp" else 3], "shown": max(25, q.get("limit", 0)), "mark": None}], "notes": notes, "value": L[0][2], "leader": L[0][0], "n": len(L)}


def a_leaders(q, tick):
    if q.get("group"):
        return a_groups(q, tick)
    if q.get("shot"):
        return a_shots(q, tick)
    if len(q["metrics"]) > 1 and not q.get("having"):
        return each_stat(a_leaders, q, q["metrics"], tick)
    who, per = q["players"], "season" if q.get("per") else "all" if q.get("career") else "range" if (q.get("seasons") or [0, 0])[0] != (q.get("seasons") or [0, 0])[1] else "one"
    if not who and per in ("one", "all") and (q.get("nth") or q.get("age")) and not q.get("seasons"):
        per = "range" if q.get("nth") else "all"  # a rookie season is one season: half of it, not the 400 games of a career
    x = for_player(q, who[0], tick) if who else q
    if any(q.get(z) for z in ("inj", "pull", "blow")) and not who:
        raise Unsure("Injury exits are checked one player at a time, so they can’t be left out of a league ranking.", ["injury exits"])
    key = "pid::varchar||'-'||s" if per == "season" else "pid"
    pids, notes = who or None, []
    if q.get("cnt"):
        G = groups(x, pids, key, tick)
        if not G:
            return none_found(q)
        R = sorted(((g["g"], str(g["g"]), g) for g in G.values()), key=lambda r: (-r[0], r[2]["n"]))
        what = things(q)
        col, k = "How many", None
    else:
        k = q["metrics"][0]
        if k == "min" and q.get("agg") is None:
            pass
        G = groups(x, pids, key, tick)
        if not G:
            return none_found(q)
        if (q.get("clutch") or q.get("left") or q.get("score")) and "agg" not in q and STAT[k][2] == "avg" and q.get("basis", "game") == "game":
            q["agg"] = x["agg"] = "total"
            notes.append("Ranked by total. Ask for “per game” to rank by average.")
        big = {i: g for i, g in G.items()}
        ok, text = qualify(x, big, k, per if not who else "season" if per == "season" else "one")
        if text and not q.get("quals") and not q.get("having") and not any(map(ok, big.values())):
            ok, text = (lambda g: True), "Nobody played often enough for the usual minimum, so everyone is ranked."
        if q.get("having") and (q.get("quals") or all(h.get("sum") for h in q["having"])):
            text = text if q.get("quals") else None
            ok = ok if text else lambda g: True  # season totals are their own minimum
        elif q.get("having"):
            ok, text = (lambda g: g["g"] >= min(400, max(1, .5 * max(z["g"] for z in big.values())))) if per != "season" else ok, "Players who played at least half as many games as the league leader, or 400." if per != "season" else text
        if q.get("having") and not q.get("quals"):  # a percentage in the question keeps its own minimum, so nobody gets in on one shot
            for z in dict.fromkeys([k, *(h["k"] for h in q["having"])]):
                if STAT[z][2] in ("pct", "val"):
                    more, said = qualify({**x, "agg": "avg"}, big, z, per if not who else "season" if per == "season" else "one")
                    ok, text = (lambda g, a=ok, b=more: a(g) and b(g)), text if not said or said in (text or "") else " ".join(filter(None, (text, said)))
        keep = {i: g for i, g in big.items() if ok(g) or q.get("rankof") == g["pid"]}
        if set(q["metrics"]) & ADV or q.get("basis") == "100" or any(h["k"] in ADV for h in q.get("having", [])):
            keep = advanced(x, keep, pids if per != "one" or pids else None, key)
            if per == "season" or per == "all":
                notes.append("Play-by-play starts in 2002-03, so earlier games aren’t included.")
        quick = (k in LIN or k == "min") and q.get("basis") != "100" and not any(h["k"] not in LIN for h in q.get("having", []))
        if not quick:
            measure(x, keep)
        lowbest = bool(q["low"]) if "low" in q else k == "drt"  # a "leader" in turnovers has the most of them; only defensive rating is better low
        R = [(*value(x, g, k), g) for g in keep.values() if g["g"] == (n := known(g, k)) or q.get("agg") == "total" or n >= min(400, .5 * g["g"])]
        for h in q.get("having", []):
            f = {">=": lambda a, b: a >= b, ">": lambda a, b: a > b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, "=": lambda a, b: a == b}[h["op"]]
            R = [r for r in R if (v := value({**x, "agg": "total" if h.get("sum") else "avg", "basis": "game"}, r[2], h["k"])[0]) is not None and f(float(data.dec(v, 3 if STAT[h["k"]][2] == "pct" else 1)), h["v"])]
        R = sorted((r for r in R if r[0] is not None), key=lambda r: r[0], reverse=not lowbest)
        if text:
            notes.append(text)
        col = head(k, q)
        if not R and q.get("having"):
            return {"sentence": f"No one {scope_text(x)} has numbers like that.", "tables": [], "notes": notes, "empty": 1, "value": 0}
        if not R and text:
            return {"sentence": f"No one {scope_text(x)} reaches the minimum for this ranking.", "tables": [], "notes": notes, "empty": 1, "value": 0}
        if not R:
            return none_found(q)
    if not who and (q.get("career") or q.get("cut")) and (q.get("cnt") or gamey(q)) and sources(q) == "full":
        notes.append(since(q))
    if q.get("cnt") or gamey(q):
        notes += lacks(q)
    pos = q.get("pos", 1)
    if pos > len(R):
        raise Unsure(f"Only {len(R)} player{'s' * (len(R) != 1)} qualified, so there is no number {pos}.", [str(pos)])
    lim = max(pos, q.get("limit", 10))
    sc = scope_text(x, who[0] if who else None, ("career",) if per == "season" and not q.get("cnt") and not gamey(q) else ())
    r = R[0]
    lab = lambda g: f"{g['n']}" + (f", {season_label(g['s'])}" if per == "season" else "")
    if q.get("rankof"):
        i = next((i for i, z in enumerate(R) if z[2]["pid"] == q["rankof"]), None)
        if i is None:
            return none_found(q, q["rankof"])
        name = called(q, k) if k else what
        s = f"{nm(q['rankof'])} ranks {ordinal(i + 1)} {'on the ' + TEAM[q['team']] if q.get('team') else 'in the league'} in {name}{'' if not k or STAT[k][2] != 'avg' or q.get('agg') == 'total' else ' ' + BASIS[q.get('basis', 'game')]} {scope_text(x, None, ('team',))} with {R[i][1]}."
        show = [(j, R[j]) for j in sorted({*range(min(lim, len(R))), *range(max(0, i - 2), min(len(R), i + 3))})]
    elif k:
        name = called(q, k) + (f" {BASIS[q.get('basis', 'game')]}" if STAT[k][2] == "avg" and q.get("agg") != "total" and k != "min" else " per game" if k == "min" and q.get("agg") != "total" else "")
        show = list(enumerate(R[:lim]))
        if q.get("having"):
            ht = andlist(f"{ {'>=': '', '>': 'more than ', '<': 'fewer than ', '<=': 'at most ', '=': 'exactly '}[h['op']]}{h['v'] * 100 if STAT[h['k']][2] == 'pct' else h['v']:g}{'%' if STAT[h['k']][2] == 'pct' else ''}{'+' if h['op'] == '>=' else ''} {STAT[h['k']][0]}{' in all' if h.get('sum') else ' per game' if STAT[h['k']][2] == 'avg' else ''}" for h in q["having"])
            s = f"{len(R)} {'player-seasons have' if per == 'season' else 'player' + ('s have' if len(R) != 1 else ' has')} {'had' if all(h.get('sum') for h in q['having']) else 'averaged'} {ht} {sc}, led by {lab(r[2])}{f" in {STAT[k][0]}" if k not in {c["k"] for c in q["having"]} else ""} at {r[1]}."
        elif per == "season" and pos > 1:
            z = R[pos - 1]
            s = f"{nm(who[0]) + '’s' if who else 'The'} {ordinal(pos)}-{'lowest' if lowbest else 'highest' if k in LOWER else 'best'} season for {name} {sc} {'is ' + season_label(z[2]['s']) if who else 'is by ' + lab(z[2])}: {z[1]}. {season_label(r[2]['s']) if who else lab(r[2])} is first with {r[1]}."
        elif per == "season":
            s = f"{nm(who[0]) + '’s' if who else 'The'} {'lowest' if q.get('low') else 'best' if k not in LOWER else 'lowest' if lowbest else 'highest'} season for {name} {sc} {'is ' + season_label(r[2]['s']) if who else 'is by ' + lab(r[2])}: {r[1]}.".replace("  ", " ")
        else:
            verb = "has the lowest" if lowbest else "leads"
            measure(x, {0: r[2]}) if "raw" not in r[2] else None
            both = beside(x, r[2], k)
            s = f"{r[2]['n']} {verb} {'the ' + TEAM[q['team']] + ' in ' if q.get('team') and verb == 'leads' else 'in ' if verb == 'leads' else ''}{name} {scope_text(x, None, ('team',) if verb == 'leads' else ())} with {r[1]}" + f" ({both})" * bool(both) + (f", ahead of {R[1][2]['n']} ({R[1][1]})" if len(R) > 1 else "") + "."
            if lowbest:
                s = s.replace(", ahead of ", ", then ")
            if pos > 1:
                s = f"{R[pos - 1][2]['n']} is {ordinal(pos)} in {'fewest ' if lowbest and k != 'drt' else ''}{name} {scope_text(x)} with {R[pos - 1][1]}. {r[2]['n']} is first with {r[1]}."
            if x.get("seasons") and x["seasons"][1] < espn.current_season():
                s = s.replace(" is ", " was ") if pos > 1 else s
                s = s.replace(" leads ", " led ").replace(" has the lowest ", " had the lowest ").replace(" has the highest ", " had the highest ")
    else:
        show = list(enumerate(R[:lim]))
        tie = [z for z in R if z[0] == r[0]]
        s = f"{andlist(lab(z[2]) for z in tie[:3])} {'has' if len(tie) == 1 else 'have'} the most {what} {sc}: {r[0]}" + (f". Next is {lab(R[len(tie)][2])} with {R[len(tie)][0]}" if len(tie) < len(R) and len(tie) <= 3 else "") + "."
        if pos > 1:
            s = f"{lab(R[pos - 1][2])} is {ordinal(pos)} in {what} {sc} with {R[pos - 1][0]}. {lab(r[2])} is first with {r[0]}."
        if (x.get("seasons") or [0, 9999])[1] < espn.current_season():
            s = s.replace(" has the most", " had the most").replace(" have the most", " had the most")
    if not who and not q.get("rankof"):
        if (F.used(q) or q.get("whole")) and k not in ADV and q.get("basis") != "100" and not q.get("having"):
            t, more = league(q, x, G, k, sc)
            if t and pos == 1 and per != "season" and (not k or q.get("agg") == "total" or STAT[k][2] == "cnt"):  # the total answers the question, so the ranking after it can be short
                s = f"{r[2]['n']} has the {'fewest' if q.get('low') else 'most'}, {r[1]}" + (f", then {R[1][2]['n']} ({R[1][1]})" if len(R) > 1 else "") + (f" and {R[2][2]['n']} ({R[2][1]})" if len(R) > 2 else "") + "."
                s = f"{t} {s}"
            elif t:
                s += " " + t
            notes += more
        if not q.get("_short"):  # everyone, for the page to sort
            show = list(enumerate(R[:max(MOST, lim)]))
            notes += [f"The table has the first {MOST:,} of {len(R):,}."] if len(R) > MOST else []
    rest, per_ = [z for z in WIDE if z != k], bool(k) and q.get("agg") == "total"
    qa = {**q, "agg": "total" if per_ else None}
    measure(x, {i: z[2] for i, z in show if "raw" not in z[2]})
    facts, his = fact_cols(q, [z[2] for _, z in show], per)
    team_ = lambda g: "/".join(g["tms"]) if len(g["tms"]) < 3 else f"{len(g['tms'])} teams"
    cols = ["", "Player", "Team", *(["G", col] if k and k != "gp" else ["G"] if k else ["How many"]), *facts, *(STAT[z][1] for z in rest)]
    part = lambda g, j: per_ and j in LIN and 0 < known(g, j) < g["g"]
    cell = lambda g, j: value(qa, g, j)[1] + "+" * part(g, j)
    if any(part(z[2], j) for _, z in show for j in rest):
        notes.append("A + after a total means some of those box scores don’t have that number, so the real total is higher.")
    body = lambda i, z: [str(i + 1), lab(z[2]), team_(z[2]), *([str(z[2]["g"])] if k and k != "gp" else []), z[1], *(his.get((z[2]["pid"], z[2]["s"] if per == "season" and set(F.used(q)) & F.WORN else 0)) or ["–"] * len(facts)), *(cell(z[2], j) for j in rest)]
    title_ = "Totals" if per_ else {"36": "Per 36 minutes", "100": "Per 100 possessions"}.get(q.get("basis"), "Per game") + (", in those games" if not k else "")
    return {"sentence": s, "tables": [{"title": title_, "cols": cols, "rows": [body(i, z) for i, z in show], "hl": [4 if k and k != "gp" else 3], "shown": max(lim, 10) if q.get("rankof") else max(lim, 25) if "limit" not in q else lim, "mark": next((j for j, (i, z) in enumerate(show) if z[2]["pid"] == q.get("rankof") or pos > 1 and i == pos - 1), None)}],
            "notes": list(dict.fromkeys(notes + notes_for(x, [], []))), "value": R[pos - 1][0], "leader": R[pos - 1][2]["n"], "n": len(R)}


def a_compare(q, tick):
    P = q["players"]
    if q.get("cnt"):
        out = []
        for i, p in enumerate(P):
            x = for_player(q, p, tick, i)
            all_ = n_games(x, p, tick)
            if not all_:
                return none_found({**x, "conds": []}, p, q)
            out.append((p, len(fetch(*where(x, [p]))), all_))
        out.sort(key=lambda r: -r[1])
        what = things(q)
        a, b = out[0], out[1]
        s = f"{nm(a[0])} has more {what} {scope_text(q)}: {a[1]} to {nm(b[0])}’s {b[1]}." if a[1] != b[1] else f"They’re tied with {a[1]} {what} {scope_text(q)}."
        return {"sentence": s, "tables": [{"title": None, "cols": ["Player", "How many", {"quarter": "Quarters", "half": "Halves"}.get(q.get("unit"), "Games"), "Share"], "rows": [[nm(p), str(n), str(g), f"{data.dec(100 * (n / max(1, g)))}%"] for p, n, g in out], "hl": [1]}], "notes": notes_for(q, [], []), "value": {nm(p): n for p, n, _ in out}, "n": len(out)}
    if q.get("shot"):
        r = [a_shots({**for_player(q, p, tick, i), "players": [p]}, tick) for i, p in enumerate(P)]
        return {"sentence": " ".join(z["sentence"] for z in r), "tables": [{**z["tables"][0], "title": nm(p)} for p, z in zip(P, r) if z["tables"]], "notes": r[0]["notes"][-1:], "value": {nm(p): z.get("value") for p, z in zip(P, r)}, "n": len(P)}
    ks = q["metrics"] or ["pts", "reb", "ast"]
    if q.get("by"):
        got = []
        for i, p in enumerate(P):
            x = for_player({**q, "metrics": ks}, p, tick, i)
            G = groups(x, [p], "s", tick)
            if not G:
                return none_found(q, p)
            if set(ks) & ADV or q.get("basis") == "100":
                advanced(x, G, [p], "s")
            got.append((p, x, measure(x, G)))
        cell = lambda x, G, y: "/".join(value(x, G[y], k)[1] for k in ks) if y in G else "–"
        ys = sorted({y for *_, G in got for y in G}, reverse=True)
        what = andlist(called(q, k) for k in ks) + (f" {BASIS[q.get('basis', 'game')]}" if any(STAT[k][2] == "avg" for k in ks) and q.get("agg") != "total" else "")
        both = [y for y in ys if all(y in G for *_, G in got)] or ys
        s = f"{what[0].upper() + what[1:]} by season, {' and '.join(nm(p) for p in P)}: " + newest([(y, " and ".join(cell(x, G, y) for _, x, G in got)) for y in both], "; ")
        return {"sentence": s, "tables": [{"title": None, "cols": ["Season", *(last(p) if len({last(z) for z in P}) == len(P) else nm(p) for p in P)], "rows": [[season_label(y), *(cell(x, G, y) for _, x, G in got)] for y in ys]}], "notes": notes_for(q, [], ks), "value": None, "n": len(ys)}
    r = by_player({**q, "metrics": ks}, tick)
    gone = [p for p, _, g in r if not g]
    if gone:
        return none_found(q, gone[0])
    show = [*dict.fromkeys([*ks, "min", *MAIN, *((["usg", "bpm"] if all(g.get("adv") for _, _, g in r) else []))])]
    rows = []
    for k in show:
        v = [value(x, g, k) for _, x, g in r]
        nums = [z[0] for z in v]
        best = None if None in nums or len(set(z[1] for z in v)) == 1 or k in ("min",) else nums.index((min if k in LOWER else max)(nums))
        rows.append([called(q, k)[0].upper() + called(q, k)[1:], *(z[1] for z in v), best])
    basis = BASIS[q.get("basis", "game")] if q.get("agg") != "total" else "in total"
    bits = []
    for p, x, g in r:
        if q["metrics"]:
            both = beside(x, g, ks[0]) if len(ks) == 1 else ""
            bits.append(f"{nm(p)} {' and '.join(metric_phrase(x, g, k) for k in ks)}" + f" ({both})" * bool(both))
        else:
            bits.append(f"{nm(p)} averaged {andlist(value(x, g, k)[1] + ' ' + STAT[k][0] for k in ks)}")
    sc = scope_text(q)
    s = f"{sc[0].upper() + sc[1:]}{'' if q['metrics'] else ' and ' + basis if ' ' in sc and False else ''}: {'; '.join(bits)}{'' if q['metrics'] else ' ' + basis}." if sc else f"{'; '.join(bits)}."
    s = s.replace("In their careers:", "Careers so far:")
    if len(r) == 2 and len(ks) == 1 and ks[0] in LIN and q.get("agg") == "total":  # "how many more"
        x, y = (value(x, g, ks[0])[0] for _, x, g in r)
        if None not in (x, y) and x != y:
            s += f" That’s {comma(round(abs(x - y)))} more for {nm(r[x < y][0])}."
    out = {"sentence": s, "tables": [{"title": f"Averages {basis}" if q.get("agg") != "total" else "Totals", "cols": ["", *(last(p) if len({last(z) for z in P}) == len(P) else nm(p) for p in P)], "rows": [["Games", *(str(g["g"]) for *_, g in r)], *(z[:-1] for z in rows)], "best": [None, *(None if z[-1] is None else z[-1] + 1 for z in rows)]}],
           "notes": notes_for(q, [g for *_, g in r], ks), "value": {nm(p): {k: value(x, g, k)[0] for k in ks} for p, x, g in r}, "n": len(r)}
    if len(P) == 2:
        out["open"] = page_link(q, r)
    return out


def page_link(q, r):
    """Settings that make the comparison page show exactly these games, or None when it can't."""
    P = q["players"]
    if any(k in q for k in ("clutch", "qs", "unit", "left", "score")) or q.get("garb") == 2 or q["ty"] == 23 or any(p > 10**9 for p in P):
        return None
    st = {"a": str(P[0]), "b": str(P[1]), "ty": q["ty"], "basis": q.get("basis", "game"), "n": 0, "sa": 0, "sb": 0, **{k: int(bool(q.get(k))) for k in ("garb", "inj", "pull", "blow")}}
    ss = [sorted(g["ss"]) for *_, g in r]
    if any(a["gid"] <= 0 for p, x, _ in r for a in fetch(*where(x, [p]))):
        return None  # a game ESPN lost and Basketball-Reference has: the comparison page can't show it
    extra = [k for k in (*F.KEYS, "dates", "months", "xmas", "opp", "home", "start", "rnd", "gn", "asof", "rest", "part", "wi", "wo", "h2h", "win", "margin", "mins", "last", "team", "age") if k in q or any(k in x for _, x, _ in r)] or q["conds"]
    if q.get("first") and not q.get("seasons") and not q.get("each") and not (set(extra or []) - {"win", "margin", "mins"} if not q["conds"] else 0):
        st |= {"mode": "first", "n": q["first"]}
    elif all(len(y) == 1 for y in ss):
        st |= {"mode": "season", "sa": ss[0][0], "sb": ss[1][0]}
        if q.get("first"):
            extra = [*(extra or []), "first"]
    elif q.get("career"):
        st |= {"mode": "career"}
    else:
        return None
    if min(y for z in ss for y in z) < data.FIRST_PBP:
        return None
    if extra:  # uncheck the games the question leaves out
        over = {}
        for p, x, g in r:
            z = {k: v for k, v in x.items() if k in ("ty", "players")} | {"conds": []}
            z |= {"first": q["first"]} if st["mode"] == "first" else {"seasons": x["seasons"]} if st["mode"] == "season" and x.get("seasons") else {"seasons": [min(g["ss"])] * 2} if st["mode"] == "season" else {}
            keep = {(a["gid"]) for a in fetch(*where({k: v for k, v in x.items() if k != "drop"}, [p]))}
            over |= {f"{a['gid']}{a['tm']}": False for a in fetch(*where(z, [p])) if a["gid"] not in keep}
        if len(over) > 170:
            return None
        st["over"] = over
    return st


def a_h2h(q, tick):
    a, b = q["players"]
    r = []
    xa = {**for_player(q, a, tick), "h2h": b}
    picked = [z["d"] for z in fetch(*where(xa, [a]))]  # home, wins and the like are the first player's; the second gets the very same games
    part = {k: q[k] for k in ("clutch", "qs", "left", "score", "garb", "basis", "agg", "metrics", "ty") if k in q}
    few = ""
    if picked and sources(q) != "full":  # in part of a game, only the games where both of them played in it
        both = {z["d"] for z in fetch(*where({"kind": "h2h", "players": q["players"], "conds": [], **part, "h2h": a, "only": picked}, [b]))}
        few = f"{'One game' if len(picked) - len(both) == 1 else f'{len(picked) - len(both)} games'} where only one of them played in that part {'is' if len(picked) - len(both) == 1 else 'are'} left out." if len(both) < len(picked) else ""
        picked = [d for d in picked if d in both]
        xa["only"] = picked
    for p, x in ((a, xa), (b, {"kind": "h2h", "players": q["players"], "conds": [], **part, "h2h": a, "only": picked})):
        (_, x, g), = gather(q, [(p, x)], tick) if picked else ((p, x, None),)
        G = {p: g} if g else {}
        if not G:
            return {"sentence": f"{nm(a)} and {nm(b)} haven’t played against each other {scope_text(q, None, ('career', 'ty'))}".strip() + ".", "tables": [], "notes": [], "empty": 1, "value": 0}
        r.append((p, x, G[p]))
    ga, gb = r[0][2], r[1][2]
    ks = [k for k in q["metrics"] if k not in ("rec", "w")] or ["pts", "reb", "ast"]
    lead = f"{nm(a)}’s teams lead {ga['w']}–{ga['g'] - ga['w']}" if ga["w"] * 2 > ga["g"] else f"{nm(b)}’s teams lead {gb['w']}–{gb['g'] - gb['w']}" if gb["w"] * 2 > gb["g"] else f"They’ve split the games {ga['w']}–{gb['w']}"
    s = f"{nm(a)} and {nm(b)} have played each other {ga['g']} time{'s' * (ga['g'] != 1)}{' with both on the floor in that part of the game' if sources(q) != 'full' else ''}, playoffs included. {lead}. " .replace(", playoffs included", ", playoffs included" if q["ty"] == 23 else " in the playoffs" if q["ty"] == 3 else " in the regular season") + "; ".join(f"{last(p)} averaged {andlist(value(x, g, k)[1] + ' ' + STAT[k][0] for k in ks)}" for p, x, g in r) + "."
    if mine := scope_text(xa, None, ("career", "ty", "h2h", "clutch", "qs", "left", "score", "garb", "only")):
        s += f" These are only {possess(last(a))} games {mine}."
    if part_ := scope_text({k: v for k, v in part.items() if k != "ty"} | {"kind": "h2h", "players": [], "first": 0, "career": None, "seasons": None}, None, ("career", "ty")):
        s += f" Stats are {part_}."
    (sql, P), (sql2, P2) = where(r[0][1], [a]), where(r[1][1], [b])
    A, B = fetch(sql + " order by d desc", P), {z["d"]: z for z in fetch(sql2, P2)}
    f = lambda z: f"{z['pts']}/{z['trb']}/{z['ast']}"
    return {"sentence": s, "tables": [table(q, [ga, gb], [nm(a), nm(b)], ks, "Player"), {"title": "The games (points/rebounds/assists)", "cols": ["Date", last(a), last(b), f"{last(a)}’s result"], "rows": [[day(z["d"]), f(z), f(B[z["d"]]), f"{'W' if z['win'] else 'L'} {z['sc']}–{z['osc']}"] for z in A if z["d"] in B], "shown": 15}], "notes": [few] * bool(few) + notes_for(r[0][1], [ga], ks), "value": ga["w"], "n": ga["g"]}


NO_REC = "A win or a loss belongs to the whole game, so there is no record without garbage time. I can leave it out of a team’s points, points allowed, point difference and net rating."


def a_team(q, tick):
    t = q.get("team")
    if not t:
        raise Unsure("Which team?")
    x = {k: v for k, v in q.items()}
    if q["kind"] == "streak":
        if any(c["k"] != "win" for c in q["conds"]):
            raise Unsure("Team streaks here are wins or losses only.", ["streak"])
        if q.get("garb"):
            raise Unsure("A win or a loss belongs to the whole game, so garbage time can’t be left out of a streak.", ["garbage time"])
        x["conds"] = []
    if q["conds"] and q["kind"] != "streak" or any(k in q for k in ("clutch", "qs", "unit", "score", "start", "mins")):
        raise Unsure("For teams I can give the record, points scored and points allowed, but not that breakdown.")
    ks, garb = q["metrics"], q.get("garb")
    box = [k for k in ks if k in TEAM_BOX] or (ks if ks == ["pts"] and (q.get("vs") or q.get("agg") == "total") and q.get("by") in (None, "season") and not (garb or q.get("lead")) else [])
    if box and (garb or q.get("lead") or q.get("by") not in (None, "season") or q["kind"] == "streak"):
        raise Unsure(f"For {STAT[box[0]][0]} by a team I can use whole games, all together or season by season.", ["that split"])
    if "pts" in ks and not box and q.get("agg") == "total":
        raise Unsure("I can add up a team’s points over whole games, all together or season by season. For that split I have the average.", ["in total"], near=[{z: v for z, v in q.items() if z != "agg"}])
    if box and (more := set(ks) - {"pts", *TEAM_BOX}):
        raise Unsure(f"I can’t give {STAT[more.pop()][0]} and {STAT[box[0]][0]} by a team in one answer. Ask for them one at a time.", ["both at once"])
    if odd := set(ks) - {"rec", "pts", "gp", "w", "diff", "on", "ort", "drt", *TEAM_BOX}:
        raise Unsure(f"For teams I can give the record, points scored and allowed, the point difference and ratings, but not {STAT[odd.pop()][0]}.")
    if garb and {"rec", "w"} & set(ks):
        raise Unsure(NO_REC, ["garbage time"])
    if garb and q.get("lead"):
        raise Unsure("I can use the score during a game or leave garbage time out, but not both at once.", ["garbage time"])
    if q.get("by") == "quarter":
        raise Unsure("I can split a team’s results by season, month, opponent, home and away, or wins and losses, but not by quarter.", ["that split"])
    n = x.pop("last", None)
    f = x.pop("first", None)
    x.pop("garb", None)  # that and the score during a game are looked at once the games are picked
    lead, rest = x.pop("lead", None), x.pop("rest", None)
    won = x.pop("win", None) if (n or f) and not x.get("pre") else None  # the wins among their last ten games, not their last ten wins
    sql, P = where(x, None)
    rows = fetch(f"select gid,any_value(d) d,any_value(s) s,any_value(ty) ty,any_value(h) h,any_value(opp) opp,any_value(sc) sc,any_value(osc) osc,any_value(win) win from ({sql}) group by gid order by d desc,gid desc", P)
    cut = lambda rows: [r for r in (rows[:n] if n else rows[-f:] if f else rows) if won is None or bool(r["win"]) == bool(won)]  # the last game they led at halftime, not whether they led in the last game
    if rest:  # days since the team's own last game, not since each player's
        off = {r["gid"]: r["r"] for r in fetch(f"select gid,datediff('day',lag(d) over (order by d,gid),d)-1 r from (select distinct gid,d from box where tid={int(t)})")}
        rows = [r for r in rows if off[r["gid"]] is not None and rest[0] <= off[r["gid"]] <= rest[1]]
    rows = rows if lead else cut(rows)
    if not rows and not (rest or lead or n or f) and "win" in q and (all_ := fetch(f"select count(distinct gid) n from ({(o := where({k: v for k, v in x.items() if k != 'win'}, None))[0]})", o[1])[0]["n"]):
        rest = {k: v for k, v in q.items() if k not in ("win", "team")}
        return {"sentence": f"None: the {TEAM[t]} {'lost' if q['win'] else 'won'} {'all ' + str(all_) + ' games' if all_ > 1 else 'the one game'} {scope_text(rest)}.", "tables": [], "notes": [], "value": 0}
    if not rows:
        return none_found(q)
    notes, picked_n, per = [], len(rows), set(ks) & {"on", "ort", "drt"}
    def without(gone, what):  # up to 1 game in 10 may be missing, and the answer says so
        if gone * 10 > picked_n:
            raise Unsure(f"{what} is missing for {gone:,} of these {picked_n:,} {TEAM[t]} games, too many for a fair answer.", [parts_name(q)])
        return [f"{what} is missing for {gone:,} of their {picked_n:,} games, so {'that one isn’t' if gone == 1 else 'those aren’t'} counted."] if gone else []
    ids = ",".join(str(r["gid"]) for r in rows)
    if lead:
        seen = {r["gid"]: r for r in fetch(f"select * from lead where gid in ({ids})")}
        notes += without(picked_n - len(seen), "The score during the game")
        side, by, at = lead
        rows = [r for r in rows if (z := seen.get(r["gid"])) and (z["dn" if (side == "trail") == bool(r["h"]) else "up"] >= by if not at else (z[f"m{at}"] or 0) * (1 if (side == "ahead") == bool(r["h"]) else -1) >= by)]
        rows = cut(rows)
        if not rows:
            return none_found(q)
    if garb or per:  # the official score less what the plays have in garbage time, and possessions
        S.team_plays()
        got = {r["gid"]: r for r in fetch(f"select * from tp where tid={int(t)} and gid in ({ids})")}
        if garb:
            notes += without(sum(not (got.get(r["gid"]) or {}).get("has") for r in rows), "Play-by-play")
        rows = [{**r, "sc": z["ga"] if garb == 2 else r["sc"] - z["ga"] * bool(garb), "osc": z["gb"] if garb == 2 else r["osc"] - z["gb"] * bool(garb), "np": z["gn"] if garb == 2 else z["n"] - z["gn"] * bool(garb), "nop": z["gm"] if garb == 2 else z["m"] - z["gm"] * bool(garb), "ok": z["ok"], "full": (r["sc"], r["osc"])} for r in rows if (z := got.get(r["gid"])) and (z["has"] or not garb)]
        if per and garb != 2 and (n_est := sum(not r["ok"] for r in rows)) * 50 > len(rows):
            notes.append(f"Possessions are estimated from the box score in {n_est:,} of these games, where the play-by-play isn’t complete.")
        if garb == 2:
            rows = [r for r in rows if r["np"] + r["nop"]]
            notes.append("Only games that had garbage time are counted.")
            if odd := sum(not r["ok"] for r in rows):
                notes.append(f"The play-by-play leaves out some baskets in {odd} of these games, so this can be slightly off.")
        if garb:
            notes.append("Garbage time starts in the fourth quarter once the lead is too big for the time left and a team has pulled its starters, the same rule as the comparison page.")
        if not rows:
            return none_found(q)
    if box:
        return team_box(q, t, rows, ks, {**q, **({"last": n} if n else {})})
    now_ = rows[0]["s"] == espn.current_season()
    w = sum(r["win"] for r in rows)
    pf, pa = sum(r["sc"] for r in rows) / len(rows), sum(r["osc"] for r in rows) / len(rows)
    q2 = {**q, **({"last": n} if n else {})}
    sc = scope_text(q2, None, ("team",))
    name = f"The {club(q, t)}"
    if q["kind"] == "streak":
        want, best, run, start = bool(q["conds"][0]["v"]), (0, None, None), 0, None
        for r in reversed(rows):
            run, start = (run + 1, start or r["d"]) if r["win"] == want else (0, None)
            if run > best[0]:
                best = (run, start, r["d"])
        s = f"{name} {'have' if q.get('now') else 'had'} {'a current ' if q.get('now') else 'a longest '}{'winning' if want else 'losing'} streak of {run if q.get('now') else best[0]} {sc}" + (f", from {day(best[1])} to {day(best[2])}" if best[1] and not q.get("now") else "") + "."
        ended = next((r for r in reversed(rows) if best[2] and r["d"] > best[2]), None) if not q.get("now") else None
        if ended:
            s += f" It ended on {day(ended['d'])} {'against' if ended['h'] else 'at'} {ended['opp']}, {'W' if ended['win'] else 'L'} {ended['sc']}–{ended['osc']}."
        val = run if q.get("now") else best[0]
    elif per:
        k = next(z for z in ks if z in per)
        o, d = 100 * pf * len(rows) / max(1, sum(r["np"] for r in rows)), 100 * pa * len(rows) / max(1, sum(r["nop"] for r in rows))
        now = rows[0]["s"] == espn.current_season()
        val = {"on": o - d, "ort": o, "drt": d}[k]
        s = f"{name} {'have' if now else 'had'} {'an' if k == 'ort' else 'a'} { {'on': 'net', 'ort': 'offensive', 'drt': 'defensive'}[k]} rating of {signed(val) if k == 'on' else data.dec(val)} {sc}: {data.dec(o)} points scored and {data.dec(d)} allowed per 100 possessions ({len(rows)} games)."
    elif "diff" in ks and q.get("win") in (0, 1):  # the margin of defeat, or of the wins
        gap = sum(r["sc"] - r["osc"] for r in rows) / len(rows)
        lost = not q["win"]
        s = f"{name} {'have ' if now_ else ''}{'lost' if lost else 'won'} by {data.dec(abs(gap))} points on average {scope_text(q2 if q.get('pre') else {z: v for z, v in q2.items() if z != 'win'}, None, ('team',))} ({len(rows)} {('loss' + 'es' * (len(rows) != 1)) if lost else 'win' + 's' * (len(rows) != 1)})."
        val = gap
    elif "diff" in ks:
        t0 = sum(r["sc"] - r["osc"] for r in rows)
        did = "outscored opponents by" if t0 > 0 else "been outscored by" if rows[0]["s"] == espn.current_season() else "were outscored by"
        have = "have " if rows[0]["s"] == espn.current_season() else ""
        s = f"{name} {have}{did} {abs(t0):,} points {sc}, {signed(t0 / len(rows))} per game ({len(rows)} games)." if t0 else f"{name} and their opponents {have}scored exactly the same {sc} ({len(rows)} games)."
        val = t0 / len(rows)
    elif "pts" in q["metrics"]:
        s, val = f"{name} average{'' if rows[0]['s'] == espn.current_season() else 'd'} {data.dec(pf)} points per game and allow{'' if rows[0]['s'] == espn.current_season() else 'ed'} {data.dec(pa)} {sc} ({len(rows)} games).", pa if q.get("vs") else pf
    elif "w" in ks and not lead and not {"home", "opp", "last", "first"} & set(q):
        s, val = f"{name} {'have won' if now_ else 'won'} {w:,} and lost {len(rows) - w:,} of their {len(rows):,} games {sc}, scoring {data.dec(pf)} points per game and allowing {data.dec(pa)}.", w
    else:
        s, val = f"{name} {'are' if rows[0]['s'] == espn.current_season() else 'were'} {w}–{len(rows) - w} {sc}, scoring {data.dec(pf)} points per game and allowing {data.dec(pa)}.", f"{w}–{len(rows) - w}"
    tables = []
    full = lambda r: r.get("full", (r["sc"], r["osc"]))
    if q.get("by") or len({r["s"] for r in rows}) > 1 and q["kind"] != "streak":
        by = {}
        split = q.get("by") if q.get("by") != "season" and q["kind"] != "streak" else None
        group = {"month": lambda r: str(r["d"])[:7], "opp": lambda r: r["opp"], "home": lambda r: "Home" if r["h"] else "Away", "win": lambda r: "Wins" if r["win"] else "Losses", "dow": lambda r: F.DAYS[r["d"].weekday()] + "s"}.get(split, lambda r: r["s"])
        lab_ = (lambda y: f"{datetime.date.fromisoformat(y + '-01'):%b %Y}") if split == "month" else (lambda y: y) if split else season_label
        for r in rows:
            by.setdefault(group(r), []).append(r)
        order = sorted(by.items(), key=lambda z: F.DAYS.index(z[0][:-1])) if split == "dow" else sorted(by.items(), reverse=not split) if split != "home" else [(z, by[z]) for z in ("Home", "Away") if z in by]
        rated = lambda z: [100 * sum(r["sc"] for r in z) / max(1, sum(r["np"] for r in z)), 100 * sum(r["osc"] for r in z) / max(1, sum(r["nop"] for r in z))]
        line = lambda lab, z: [lab, f"{sum(r['win'] for r in z)}–{sum(not r['win'] for r in z)}", *((lambda o, d: [data.dec(o), data.dec(d), signed(o - d)])(*rated(z)))] if per else [lab, f"{sum(r['win'] for r in z)}–{sum(not r['win'] for r in z)}", data.dec(sum(r["sc"] for r in z) / len(z)), data.dec(sum(r["osc"] for r in z) / len(z)), signed(sum(r["sc"] - r["osc"] for r in z) / len(z))]
        cols, body = [{"month": "Month", "opp": "Opponent", "home": "Where", "win": "Result", "dow": "Day"}.get(split, "Season"), "W-L", *(["Off.", "Def.", "Net"] if per else ["Scored", "Allowed", "Diff"])], [line(lab_(y), z) for y, z in order] + ([line("All", rows)] if len(by) > 1 else [])
        cut = (lambda z: [z[0], *z[2:]]) if garb else (lambda z: z)
        tables.append({"title": None, "cols": cut(cols), "rows": [cut(z) for z in body], "hl": [(at := {"rec": 1, "w": 1, "pts": 2, "ort": 2, "drt": 3}.get(k if per else next((z for z in ("rec", "w", "pts") if z in ks), ""), 4)) - (1 if garb else 0)], "shown": 60})
        if q.get("by") and len(by) > 1:
            pair = at == 2 and not per
            val_ = lambda b: f"{b[2]} and {b[3]}" if pair else b[at].lstrip("−+") if at == 4 and q.get("win") in (0, 1) else b[at]
            what = {1: "record", 2: "offensive rating" if per else "points per game", 3: "defensive rating", 9: "points scored and allowed per game", 4: "net rating" if per else ("average margin of defeat" if q.get("win") == 0 else "point difference per game")}[9 if pair else at]
            if split:
                s = s[:-1] + ". By " + {"month": "month", "opp": "opponent", "home": "place", "win": "result", "dow": "weekday"}[split] + ": " + ", ".join(f"{b[0]} {val_(b)}" for b in body[:len(by)][:8]) + (", and more below." if len(by) > 8 else ".")
            else:
                s = f"{name[4:]} {what} by season{(' ' + z) if (z := scope_text(q2, None, ('team', 'career', 'seasons', *(('win',) if at == 4 else ())))) else ''}: " + newest([(int(y), val_(b)) for y, b in zip(sorted(by, reverse=True), body)], "; " if pair else ", ")
    cols = ["Date", "Game", "Result", *(["In garbage time" if garb == 2 else "Without garbage time"] if garb else [])]
    tables.append({"title": "The games", "cols": cols, "rows": [[day(r["d"]), f"{'vs.' if r['h'] else 'at'} {r['opp']}", f"{'W' if r['win'] else 'L'} {full(r)[0]}–{full(r)[1]}", *([f"{r['sc']}–{r['osc']}"] if garb else [])] for r in rows[:400]], "shown": 10})
    return {"sentence": s, "tables": tables, "notes": notes + ([since(q)] if q.get("career") or q.get("cut") else []) + lacks(q), "value": val, "n": len(rows)}



TEAM_RANK = {"rec": "Record", "w": "Wins", "l": "Losses", "pts": "Points scored", "allow": "Points allowed", "diff": "Point difference", "net": "Net rating", "ort": "Offensive rating", "drt": "Defensive rating"}
RATED = ("net", "ort", "drt")


def parts_name(q):
    return "garbage time" if q.get("garb") else "the score during a game"


def fair(q, sql, P, test, what):
    """A ranking needs nearly every game of every team: otherwise the team with the most games on file wins. Returns the line about the few that are missing."""
    side = " where " + side_sql(q["side"]) if q.get("side") else ""
    r = fetch(f"select tid,s,gid,not ({test}) gone from (select gid,tid,any_value(s) s from ({sql}){side} group by 1,2) z left join tp using(gid,tid)", P)
    teams, r = r, collections.defaultdict(lambda: {"n": 0, "gone": 0})
    for z in teams:
        g = r[z["tid"], z["s"] if q.get("per") == "season" else 0]
        g["n"] += 1
        g["gone"] += z["gone"]
    r = r.values()
    if any(z["gone"] * 20 > z["n"] for z in r):
        a, b = q.get("seasons") or [data.FIRST_PBP, espn.current_season()]
        near = [{**{z: v for z, v in q.items() if z not in (*FOUND, "career", "assumed")}, "seasons": [data.SOLID, b]}] if b >= data.SOLID > a and not q.get("dates") else []
        raise Unsure(f"{what} is missing for too many games of some teams {scope_text(q, None, ('lead', 'garb'))}, so ranking them wouldn’t be fair. From {season_label(data.SOLID)} on it is nearly complete.", [parts_name(q)], near=near)
    gone, n = len({z["gid"] for z in teams if z["gone"]}), len({z["gid"] for z in teams})
    return [f"{what} is missing for {gone:,} of these {n:,} games, so {'that one isn’t' if gone == 1 else 'those aren’t'} counted."] if gone else []


TEAM_BOX = ("reb", "orb", "drb", "ast", "stl", "blk", "tov", "pf", "f3", "f3a", "fgm", "fga", "ftm", "fta", "fgp", "f3p", "f2p", "ftp", "efg", "ts")
CMP = {">=": lambda a, b: a >= b, ">": lambda a, b: a > b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, "=": lambda a, b: a == b}


def over(k):
    """A stat as (top, bottom): what is added up over the players of a team, and what it is divided by (None: games)."""
    ft = lambda c: f"sum({c})"
    return {"efg": ("sum(fg+.5*f3)", ft("fga")), "ts": ("sum(pts)", "sum(2*(fga+.44*fta))")}.get(k) or (tuple(map(ft, PAIR[k])) if k in PAIR else ("sum(" + "+".join(f"{w}*{c}" for c, w in LIN[k].items()) + ")", None))


def team_text(k, v, tot=False):
    if v is None:
        return "–"
    if k == "rec":
        return data.dec(v, 3).lstrip("0")
    if k in ("fgp", "f3p", "f2p", "ftp", "efg", "ts"):
        return f"{data.dec(100 * v)}%"
    if tot and k == "diff":
        return f"{v:+,.0f}".replace("-", "−")
    return signed(v) if k in ("diff", "net") else comma(v) if tot or k in ("w", "l") else data.dec(v)


def team_box(q, t, rows, ks, q2):
    """What a team's players did together in the games already picked."""
    ids = ",".join(str(r["gid"]) for r in rows)
    foe, now = q.get("vs"), rows[0]["s"] == espn.current_season()
    side = f"tid{'<>' if foe else '='}{int(t)}"
    put = ",".join(f"{a} a{i},{b or f'count(distinct gid) filter ({inputs(k)[0]} is not null)'} b{i}" for i, k in enumerate(ks) for a, b in [over(k)])
    got = fetch(f"select s,count(distinct gid) g,{put} from box where gid in ({ids}) and {side} group by grouping sets ((),(s)) order by s nulls first", ())
    for r in got if "pts" in ks else []:  # the official score, not the sum of the box score
        z = [x["osc" if foe else "sc"] for x in rows if r["s"] in (None, x["s"])]
        r |= {f"a{ks.index('pts')}": sum(z), f"b{ks.index('pts')}": len(z)}
    val = lambda r, i: r[f"a{i}"] / r[f"b{i}"] if r[f"b{i}"] and r[f"a{i}"] is not None else None
    a, name = got[0], f"The {club(q, t)}" if not foe else f"Opponents of the {club(q, t)}"

    def say(i, k):
        v, n = val(a, i), STAT[k][0]
        if v is None:
            return f"no {n} on file"
        return f"a {team_text(k, v)} {n} ({a[f'a{i}']:,.0f} of {a[f'b{i}']:,.0f})" if k in PAIR else f"a {team_text(k, v)} {n}" if STAT[k][2] == "pct" else f"{data.dec(v)} {n} per game ({a[f'a{i}']:,.0f} in all)"
    s = f"{name} {'have averaged' if now else 'averaged'} {andlist(say(i, k) for i, k in enumerate(ks))} {scope_text(q2, None, ('team',))} ({a['g']:,} games)."
    ys = got[1:]
    within = scope_text(q2, None, ("team", "seasons", "career"))
    within = f" {within}" if within else ""
    if q.get("by") and len(ys) > 1:
        s = f"{name}, {STAT[ks[0]][0]}{'' if STAT[ks[0]][2] == 'pct' else ' per game'} by season{within}: " + newest([(r["s"], team_text(ks[0], val(r, 0))) for r in reversed(ys)])
    tot = q.get("agg") == "total"
    if tot and STAT[ks[0]][2] != "pct":
        s = f"{name} {'have' if now else 'had'} {andlist(f'{a[f'a{i}'] or 0:,.0f} {STAT[k][0]}' if STAT[k][2] != 'pct' else say(i, k) for i, k in enumerate(ks))} {scope_text(q2, None, ('team',))} ({a['g']:,} games)."
        if q.get("by") and len(ys) > 1:
            s = f"{name}, {STAT[ks[0]][0]} by season{within}: " + newest([(r["s"], f"{r['a0'] or 0:,.0f}") for r in reversed(ys)])
    cell = lambda r: [str(r["g"]), *(z for i, k in enumerate(ks) for z in ([team_text(k, val(r, i))] if STAT[k][2] == "pct" else [team_text(k, val(r, i)), f"{r[f'a{i}'] or 0:,.0f}"]))]
    return {"sentence": s, "tables": [{"title": None, "cols": ["Season", "G", *(z for k in ks for z in ([STAT[k][1]] if STAT[k][2] == "pct" else [STAT[k][1], "Total"]))], "rows": [[season_label(r["s"]), *cell(r)] for r in reversed(ys)] + ([["All", *cell(a)]] if len(ys) > 1 else []), "hl": [3 if tot and STAT[ks[0]][2] != "pct" else 2], "shown": 40}],
            "notes": (["Added up from the players’ box scores" + (", so turnovers charged to the team itself aren’t counted." if "tov" in ks else ".")] if ks != ["pts"] else []) + ([since(q)] if q.get("career") or q.get("cut") else []) + lacks({**q, "seasons": [ys[0]["s"], ys[-1]["s"]]}), "value": a["a0"] if tot and STAT[ks[0]][2] != "pct" else val(a, 0), "n": a["g"]}


def team_vals(q, k, one, **new):
    """{(team, season or 0): (games, value, total)} for one number over the games the question picks."""
    x = {z: v for z, v in q.items() if z not in ("metrics", "low", "having", "rank", "vs")} | {z: v for z, v in new.items() if z == "home"}
    sql, P = where(x, None)
    base = f"select gid,tid,any_value(s) s,any_value(sc) sc,any_value(osc) osc,any_value(win)::int w from ({sql}) group by 1,2"
    if k in TEAM_BOX:
        a, b = over(k)
        base = f"select z.*,a,b from ({base}) z join (select gid,tid t2,{a} a,{b or '1'} b from box group by 1,2) y on y.gid=z.gid and y.t2{'<>' if new.get('vs') else '='}z.tid"
        v, t = "sum(a)/nullif(sum(b),0)" if b else "avg(a)", "sum(a)"
    elif k in RATED:
        S.team_plays()
        base = f"select z.*,n,m from ({base}) z join tp on tp.gid=z.gid and tp.tid=z.tid"
        v, t = {"ort": "100*sum(sc)/sum(n)", "drt": "100*sum(osc)/sum(m)", "net": "100*sum(sc)/sum(n)-100*sum(osc)/sum(m)"}[k], "null"
    else:
        e = {"rec": "w", "w": "w", "l": "1-w", "pts": "sc", "allow": "osc", "diff": "sc-osc"}[k]
        v, t = f"{'sum' if k in ('w', 'l') else 'avg'}({e})", f"sum({e})"
    side = " where " + side_sql(q["side"]) if q.get("side") else ""
    return {(r["tid"], r["s"] or 0): (r["n"], r["v"], r["t"], r["w"]) for r in fetch(f"select tid,{'s' if one else '0 s'},count(*) n,{v} v,{t} t,sum(w) w from ({base}){side} group by 1,2", P)}


def team_called(k, vs=0):
    n = TEAM_RANK[k].lower() if k in TEAM_RANK else STAT[k][0]
    return ("opponents’ " if vs else "") + n + (" per game" if k in ("pts", "allow", "diff") or k in STAT and STAT[k][2] == "avg" and k in TEAM_BOX else "")


def having_text(h, tot=False):
    summed = tot and not h.get("than") and countable(h["k"])
    at = lambda z: {1: " at home", 0: " on the road"}.get(z.get("home"), "")
    k, v = h["k"], h.get("v")
    if h.get("than"):
        return f"{ {'>': 'more', '>=': 'at least as many', '<': 'fewer', '<=': 'at most as many', '=': 'as many'}[h['op']] if k != 'rec' and k not in RATED and STAT.get(k, ('', '', ''))[2] != 'pct' else {'>': 'a better', '<': 'a worse', '>=': 'an equal or better', '<=': 'an equal or worse'}.get(h['op'], 'the same') if k == 'rec' else {'>': 'a higher', '<': 'a lower', '>=': 'an equal or higher', '<=': 'an equal or lower'}.get(h['op'], 'the same')} {team_called(k, h.get('vs'))}{at(h)} than{at(h['than'])}"
    if k == "rec" and v == .5 and h["op"] in "<>":
        return f"a {'winning' if h['op'] == '>' else 'losing'} record{at(h)}"
    if k == "diff" or k in RATED or STAT.get(k, ("", "", ""))[2] == "pct":
        name = team_called(k, h.get("vs")).replace(" per game", "" if summed else " per game")
        return f"{'' if h.get('vs') else 'an ' if name[0] in 'aeo' else 'a '}{name} {'above' if h['op'] == '>' else 'below' if h['op'] == '<' else 'of'} { {'>=': 'at least ', '<=': 'at most '}.get(h['op'], '')}{team_text(k, v, summed)}{at(h)}"
    return f"{ {'>=': 'at least ', '>': 'more than ', '<': 'less than ' if k == 'rec' else 'fewer than ', '<=': 'at most ', '=': 'exactly '}[h['op']]}{f'{v:,.10g}' if summed or k in ('w', 'l') else team_text(k, v)} {'win percentage' if k == 'rec' else ''}{'' if k == 'rec' else team_called(k, h.get('vs')).replace(' per game', '' if summed else ' per game')}{at(h)}"


def countable(k):
    """A team number that adds up over a season."""
    return k not in RATED and k != "rec" and (k not in STAT or STAT[k][2] != "pct")


def teams_where(q):
    """Teams ranked by any box-score number, their own or their opponents', and teams that meet several conditions at once."""
    k, one, low, vs, H_ = q["rank"], q.get("per") == "season", q.get("low"), q.get("vs"), q.get("having", [])
    summed = q.get("agg") == "total"
    tot = summed and countable(k)
    V = team_vals(q, k, one, vs=vs)
    if not any(z[1] is not None for z in V.values()):
        return none_found(q)
    cols = [team_vals(q, h["k"], one, **{z: h[z] for z in ("home", "vs") if z in h}) for h in H_]
    than = [team_vals(q, h["k"], one, home=h["than"]["home"], vs=h.get("vs")) if h.get("than") else None for h in H_]
    dec = lambda k, v: float(data.dec(v, 3 if k == "rec" or STAT.get(k, ("", "", ""))[2] == "pct" else 1))
    good = lambda z: all((a := c.get(z)) and a[1] is not None and CMP[h["op"]](a[2], h["v"]) if summed and t is None and countable(h["k"]) else (a := c.get(z)) and a[1] is not None and (b := h["v"] if t is None else (t.get(z) or (0, None))[1]) is not None and CMP[h["op"]](*((dec(h["k"], a[1]), dec(h["k"], b)) if t is None and h["op"] not in ("<", ">") else (round(a[1], 9), round(b, 9)))) for h, c, t in zip(H_, cols, than))
    worth = lambda z: V[z][2] if tot else V[z][1]
    R = sorted((z for z in V if worth(z) is not None and good(z)), key=lambda z: (worth(z), V[z][3]), reverse=not low)
    past = one or (q.get("seasons") or [0, 9999])[1] < espn.current_season()
    text = lambda z: team_text(k, worth(z), tot) if k != "rec" else f"{V[z][3]}–{V[z][0] - V[z][3]}"
    team = lambda z: club(q, z[0], one and z[1]) + (f" in {season_label(z[1])}" if one else "")
    sc = scope_text(q, None) + (f" in the {q['side'].title()}" if q.get("side") else "")
    what = team_called(k, vs).replace(" per game", "") if tot else team_called(k, vs)
    notes = ["Added up from the players’ box scores."] if {k, *(h["k"] for h in H_)} & set(TEAM_BOX) else []
    if H_:
        said = andlist(having_text(h, summed) for h in H_)
        n = min(q.get("limit") or 8, 30)
        s = f"{'No' if not R else len(R)} team{' season' * bool(one and R)}{'s' * (len(R) != 1)} {'had' if past else 'has' if len(R) == 1 else 'have'} {said} {sc}" + (": " + (andlist(f"the {team(z)} ({text(z)})" for z in R) if len(R) <= n else ", ".join(f"the {team(z)} ({text(z)})" for z in R[:n]) + f" and {len(R) - n} more, listed below") + (f", by {what}" if k != "rec" and k not in {h["k"] for h in H_ if bool(h.get("vs")) == bool(vs)} else "") if R else "") + "."
    else:
        pct = STAT[k][2] == "pct" if k in STAT else True
        verb = f"{'had' if past else 'have'} the {'lowest' if low else 'highest'} {what}" if pct else f"{('allowed' if past else 'allow') if vs else 'had' if past else 'have'} the {'fewest' if low else 'most'} {what.replace('opponents’ ', '')}"
        s = f"The {team(R[0])} {verb} {sc}: {text(R[0])}{' in all' if tot else f', {V[R[0]][2]:,.0f} in all' if k in TEAM_BOX and STAT[k][2] != 'pct' else ''}" + (f". Next are the {team(R[1])} with {text(R[1])}" if len(R) > 1 else "") + "."
    head_ = STAT[k][1] if k in TEAM_BOX else TEAM_RANK[k]
    extra = [(h, c, t) for h, c, t in zip(H_, cols, than) if h["k"] != k or "home" in h or bool(h.get("vs")) != bool(vs)]
    line = lambda c, h, z: "–" if z not in c else f"{c[z][3]}–{c[z][0] - c[z][3]}" if h["k"] == "rec" else team_text(h["k"], c[z][2], True) if summed and not h.get("than") and countable(h["k"]) else team_text(h["k"], c[z][1])
    lab = lambda h, z: f"{'W-L' if h['k'] == 'rec' else TEAM_RANK.get(h['k']) or STAT[h['k']][1]}{' allowed' if h.get('vs') else ''}{ {1: ', home', 0: ', road'}.get(z.get('home'), '')}"
    heads = ["", "Team", *(["Season"] if one else []), "W-L", *([] if k == "rec" else [head_ + (" allowed" if vs else "")]), *(c for h, _, t in extra for c in ([lab(h, h)] + ([lab(h, h["than"])] if t else [])))]
    rows = [[str(i + 1), club(q, z[0], one and z[1]), *([season_label(z[1])] if one else []), f"{V[z][3]}–{V[z][0] - V[z][3]}", *([] if k == "rec" else [text(z)]), *(c for h, a, t in extra for c in ([line(a, h, z)] + ([line(t, h, z)] if t else [])))] for i, z in enumerate(R[:max(100, q.get("limit", 0))])]
    return {"sentence": s, "tables": [{"title": None, "cols": heads, "rows": rows, "hl": [(3 if k != "rec" else 2) + one], "shown": max(q.get("limit", 10), min(len(R), 30) if H_ else 10)}] if R else [], "notes": notes + ([since(q)] if q.get("career") or q.get("cut") else []) + lacks(q), "value": len(R) if H_ else worth(R[0]), "leader": club(q, R[0][0], one and R[0][1]) if R else None, "n": len(R)}


def a_missed(q, tick):
    """The games of his team that a player wasn't in, whatever the reason."""
    p, cur, t = q["players"][0], espn.current_season(), q["ty"]
    who = S.names.by[p]
    a, b = q["seasons"] if q.get("seasons") else (who["a"], cur)
    b = min(b, max(a, who["z"]))
    if a < data.FIRST:
        raise Unsure("Games missed can be worked out from 1993-94 on.", near=[{**{k: v for k, v in q.items() if k not in ("career", "assumed", *FOUND)}, "seasons": [data.FIRST, b]}] if b >= data.FIRST else [])
    tys = "2,3" if t == 23 else str(int(t))
    side = {r["s"]: r for r in fetch(f"select s,arg_min(tid,d) a,arg_max(tid,d) z from box where pid={int(p)} and ty in (2,3) group by s")}
    sat = []
    for y in range(max(a, who["a"]), b + 1):  # a whole season out counts when he was with the same team before and after it
        before, later = max((z for z in side if z < y), default=None), min((z for z in side if z > y), default=None)
        if y not in side and before and later and side[before]["z"] == side[later]["a"]:
            sat.append({"s": y, "tid": side[later]["a"], "from": None, "to": None})
    his = fetch(f"select gid,s,d,tid,ty from box where pid={int(p)} and ty in (2,3) and s between {int(a)} and {int(b)} order by d")  # the regular season also says which team he was with in the playoffs
    kind = {2: "regular season ", 3: "playoff ", 23: ""}[t]
    span = " in his career" if not q.get("seasons") else honors.span(q)
    if not his and not sat:
        return {"sentence": f"{nm(p)} has no games on file{span}, so I can’t tell which team’s games to count.", "tables": [], "notes": [], "value": None, "empty": 1}
    seen, out, n, stints, moved = {r["gid"] for r in his}, [], 0, [], 0
    for r in his:
        if not stints or (stints[-1]["s"], stints[-1]["tid"]) != (r["s"], r["tid"]):
            stints.append({"s": r["s"], "tid": r["tid"], "from": r["d"] if stints and stints[-1]["s"] == r["s"] else None})
        stints[-1]["to"] = r["d"]
    stints = sorted([*stints, *sat], key=lambda z: z["s"])
    for i, z in enumerate(stints):
        left = i + 1 < len(stints) and stints[i + 1]["s"] == z["s"]  # went to another team that season
        g = [r for r in fetch(f"select gid,any_value(s) s,any_value(d) d,any_value(h) h,any_value(opp) opp,any_value(win) win,any_value(sc) sc,any_value(osc) osc from box where tid={int(z['tid'])} and s={int(z['s'])} and ty in ({tys}) group by gid order by 3") if not z["from"] or r["d"] >= z["from"]]
        if left:  # nothing says on which day he was traded, so the games until his first one for the new team belong to nobody
            moved += sum(z["to"] < r["d"] < stints[i + 1]["from"] for r in g)
            g = [r for r in g if r["d"] <= z["to"]]
        n += len(g)
        out += [{**r, "tid": z["tid"]} for r in g if r["gid"] not in seen]
    if not n:
        return {"sentence": f"{andlist(dict.fromkeys('The ' + TEAM[z['tid']] for z in stints))} played no {kind}games{span}, so {nm(p)} missed none.", "tables": [], "notes": [], "value": 0}
    out.sort(key=lambda r: r["d"], reverse=True)
    w, live_, played = sum(r["win"] for r in out), b >= cur, {z["s"] for z in stints}
    off = [y for y in range(max(a, who["a"]), b + 1) if y not in played]
    club = andlist(dict.fromkeys("the " + TEAM[z["tid"]] for z in stints)) if len({z["tid"] for z in stints}) < 4 else "his teams"
    s = f"{nm(p)} {'has ' if live_ else ''}missed {'at least ' * bool(out and moved > 2)}{len(out) or 'none'} of {n:,} {kind}games by {club}{span} and played in {f'{n - len(out):,}' if n > len(out) else 'none'}{', without ' + andlist(map(season_label, off)) + ', when he played for no one' if off else ''}." + (f" They {'are' if live_ else 'were'} {w}–{len(out) - w} without him." if out else "")
    by = collections.Counter(r["s"] for r in out)
    T = [{"title": "By season", "cols": ["Season", "Missed"], "rows": [[season_label(y), str(by[y])] for y in sorted(played, reverse=True)], "hl": [1]}] if len(played) > 1 else []
    if out:
        T.append({"title": "Games without him", "cols": ["Date", "Game", "Result"], "rows": [[day(r["d"]), f"{'vs.' if r['h'] else 'at'} {r['opp']}", f"{'W' if r['win'] else 'L'} {r['sc']}–{r['osc']}"] for r in out[:400]], "shown": 10})
    notes = ["Counts every game he didn’t play in: injury, rest, suspension, coach’s choice, or not being with the team at the time. The box scores don’t say which."]
    if sat:
        notes.append(f"All of {andlist(season_label(z['s']) for z in sat)} counts as missed, because he was with the same team before and after.")
    if off:
        notes.append(f"Nothing says which team he was with in {andlist(map(season_label, off))}, so those games aren’t counted.")
    if len(stints) > len(played):
        notes.append("When he changed teams during a season, the old team’s games count up to his last one there and the new team’s from his first" + (f". The old team’s {moved} game{'s' * (moved != 1)} in between {'isn’t' if moved == 1 else 'aren’t'} counted, because nothing says on which day he moved." if moved else "."))
    return {"sentence": s, "tables": T, "notes": notes, "value": len(out), "n": n}


def conf(t, s):
    """The conference a team was in that season."""
    return next((c for a, b, c in MOVED.get(t, []) if a <= s <= b), "east" if t in EAST else "west")


def side_sql(c, tid="tid"):
    """SQL for the teams of one conference, each season by where they were then. Conferences began in 1970-71."""
    now = f"{tid} in ({','.join(map(str, EAST if c == 'east' else WEST))})"
    was = " or ".join(f"{tid}={t} and s between {a} and {b}" for t, z in MOVED.items() for a, b, _ in z)
    return f"(s>=1971 and ({now})<>({was}))"


def club(q, t, s=None):
    """A team's name in a table of teams: from that season when the row or the question is about one, today's otherwise, so a renamed team stays one team."""
    a, b = q.get("seasons") or (map(season_of, q["dates"]) if q.get("dates") and all(q["dates"]) else (0, 1))
    return team_then(t, s or a) if s or a == b else TEAM[t]


def a_teams(q, tick):
    if q.get("rank") in TEAM_BOX or q.get("having") or q.get("vs"):
        if q.get("garb") or q.get("lead"):
            raise Unsure("Those team numbers come from whole games, so I can’t combine them with garbage time or the score during a game.", [parts_name(q)])
        if not q.get("one"):
            return teams_where(q)
        if q["rank"] not in TEAM_BOX or q.get("having"):
            raise Unsure("I can’t do that for a single game.", ["in a game"])
    if q.get("team") and not q.get("one") and q["rank"] in ("drt", "allow"):
        q = {**q, "low": 1}  # the best defense comes first
    k, one, garb = q["rank"], q.get("per") == "season", q.get("garb")
    if garb and (k in ("rec", "w", "l") or q.get("one")):
        raise Unsure(NO_REC if k in ("rec", "w", "l") else "I can’t leave garbage time out of a single game’s total.", ["garbage time"])
    if garb and q.get("lead"):
        raise Unsure("I can use the score during a game or leave garbage time out, but not both at once.", ["garbage time"])
    x, notes = {z: v for z, v in q.items() if z not in ("metrics", "low", "garb") and (z != "team" or q.get("one"))}, []
    sql, P = where(x, None)
    if garb or q.get("lead") or k in RATED:
        S.team_plays()
    if garb:
        notes += fair(q, sql, P, "coalesce(has,false)", "Play-by-play")
    if q.get("lead"):
        s0, P0 = where({z: v for z, v in x.items() if z != "lead"}, None)
        notes += fair(q, s0, P0, "gid in (select gid from lead)", "The score during the game")
    side = " where " + side_sql(q["side"]) if q.get("side") else ""
    if q.get("one"):
        r = team_games(q, sql, P, side)
        return {**r, "notes": notes + r["notes"]}
    tot = q.get("agg") == "total" and k in ("pts", "allow", "diff")
    g = {1: "-{}", 2: "*0+{}"}.get(garb, "")
    cut = lambda c, z: c + g.format(z)
    need, least = 1, ""
    if (garb == 2 or q.get("lead")) and k not in ("w", "l"):  # a few games, or a few minutes, say nothing about a team
        s0, P0 = where({z: v for z, v in x.items() if z != "lead"}, None)
        z = fetch(f"select count(distinct (gid,tid)) n,count(distinct tid) t,count(distinct s) s from ({s0})", P0)[0]
        need = max(5, round(z["n"] / max(1, z["t"]) / (z["s"] if one else 1) / 10))
        notes.append(f"Teams need at least {need} such games{' and 100 possessions' if garb == 2 else ''}.")
    if garb or k in RATED:
        least = f" and sum(n)>={100 if garb == 2 else 1} and sum(m)>={100 if garb == 2 else 1}"
    base = f"select gid,tid,any_value(s) s,any_value(sc) sc,any_value(osc) osc,any_value(win)::int w from ({sql}) group by 1,2"
    if garb or k in RATED:
        base = f"select z.gid,z.tid,s,w,{cut('sc', 'ga')} sc,{cut('osc', 'gb')} osc,{cut('n', 'gn')} n,{cut('m', 'gm')} m from ({base}) z join tp on tp.gid=z.gid and tp.tid=z.tid" + (" where has" if garb else "") + (" and gn+gm>0" if garb == 2 else "")
    rate = "100*sum(sc)/sum(n) o,100*sum(osc)/sum(m) a" if k in RATED else "null o,null a"
    order = {"rec": "avg(w)", "w": "sum(w)", "l": "sum(1-w)", "pts": "avg(sc)", "allow": "avg(osc)", "diff": "avg(sc-osc)", "net": "o-a", "ort": "o", "drt": "a"}[k].replace("avg", "sum" if tot else "avg")
    rows = fetch(f"select tid,{'s,' if one else ''}count(*) n,sum(w) w,avg(sc) pf,avg(osc) pa,sum(sc)::int tf,sum(osc)::int ta,{rate} from ({base}){side} group by tid{',s' if one else ''} having count(*)>={need}{least} order by {order} {'asc' if q.get('low') else 'desc'},{'avg(w) desc,' if k == 'w' else 'avg(w),' if k == 'l' else ''}count(*) desc", P)
    if not rows:
        return none_found(q)
    seeded = k == "rec" and one_season(q) and not set(q) & {*F.KEYS, "per", "home", "opp", "win", "dates", "months", "xmas", "rnd", "gn", "asof", "part", "margin", "lead"}
    if seeded:
        seed, wins = S.seeds.get(str(q["seasons"][0]), {}), collections.Counter(z["w"] / z["n"] for z in rows)
        rows.sort(key=lambda z: (z["w"] / z["n"], -(seed.get(str(z["tid"])) or 99)), reverse=not q.get("low"))
        if any(n > 1 and any(not seed.get(str(z["tid"])) for z in rows if z["w"] / z["n"] == w) for w, n in wins.items()):
            notes.append("Some teams finished with the same record, and I don’t have the league’s order for them.")
    if q.get("team"):
        return a_place(q, rows, notes, seeded, {"rec": lambda z: z["w"] / z["n"], "w": lambda z: z["w"], "l": lambda z: z["n"] - z["w"], "pts": lambda z: z["pf"], "allow": lambda z: z["pa"], "diff": lambda z: z["pf"] - z["pa"], "net": lambda z: z["o"] - z["a"], "ort": lambda z: z["o"], "drt": lambda z: z["a"]}[k])
    sc, r, low = scope_text(q, None, ("win",) if k == "diff" and "win" in q else ()), rows[0], q.get("low")
    who = f"The {club(q, r['tid'], one and r['s'])}" + (f" in {season_label(r['s'])}" if one else "")
    val = lambda r: {"rec": f"{r['w']}–{r['n'] - r['w']}", "w": f"{r['w']} of {r['n']} games", "l": f"{r['n'] - r['w']} of {r['n']} games", "pts": f"{data.dec(r['pf'])}", "allow": f"{data.dec(r['pa'])}", "diff": f"{signed(r['pf'] - r['pa'])}", **({"net": signed(r["o"] - r["a"]), "ort": data.dec(r["o"]), "drt": data.dec(r["a"])} if k in RATED else {})}[k]
    v = val(r) if not tot else {"pts": comma(r["tf"]), "allow": comma(r["ta"]), "diff": f"{r['tf'] - r['ta']:+,}".replace("-", "−")}[k]
    top, few = "worst" if low else "best", "fewest" if low else "most"
    s = {"rec": f"{who} have the {top} record", "w": f"{who} have the {few} wins", "l": f"{who} have the {few} losses", "pts": f"{who} score the {few} points per game", "allow": f"{who} allow the {few} points per game", "diff": f"{who} have the {top} point difference per game",
         "net": f"{who} have the {'lowest' if low else 'best'} net rating", "ort": f"{who} have the {'lowest' if low else 'best'} offensive rating", "drt": f"{who} have the {'best' if low else 'highest'} defensive rating"}[k]
    if k == "diff" and q.get("win") in (0, 1) and not tot:  # how much they lose by when they lose
        big = bool(low) == (q["win"] == 0)
        s, v = f"{who} {'lose' if q['win'] == 0 else 'win'} by the {'most' if big else 'least'} on average", f"{data.dec(abs(r['pf'] - r['pa']))} points in {r['n']} {'loss' if q['win'] == 0 else 'win'}{('es' if q['win'] == 0 else 's') * (r['n'] != 1)}"
    s = s.replace("per game", "in total") if tot else s
    if one or (q.get("seasons") or [0, 0])[1] != espn.current_season() and not (q.get("dates") and not q["dates"][1]):
        s = s.replace(" have ", " had ").replace(" score ", " scored ").replace(" allow ", " allowed ").replace(" lose ", " lost ").replace(" win by ", " won by ")
    if k in ("w", "l") and (same := [z for z in rows[1:] if val(z).split()[0] == v.split()[0]]) and not one:
        s = s.replace(who, andlist([who, *(("the " + club(q, z["tid"], one and z["s"])) for z in same[:3])]) if len(same) < 4 else who, 1) if len(same) < 4 else s
        v = v.split()[0] + (" each" if len(same) < 4 else f", the same as {len(same)} others")
    rows = rows[:q["limit"]] if q.get("limit") else rows
    three = lambda z: (comma(z["tf"]), comma(z["ta"]), f"{z['tf'] - z['ta']:+,}".replace("-", "−")) if tot else (data.dec(z["o"]), data.dec(z["a"]), signed(z["o"] - z["a"])) if k in RATED else (f"{data.dec(z['pf'])}", f"{data.dec(z['pa'])}", signed(z["pf"] - z["pa"]))
    T = [[str(i + 1), club(q, z["tid"], one and z["s"]), *([season_label(z["s"])] if one else []), f"{z['w']}–{z['n'] - z['w']}", *([] if k in RATED else [data.dec(z['w'] / z['n'], 3).lstrip("0")]), *three(z)] for i, z in enumerate(rows[:100])]
    if garb:
        notes.append("Garbage time starts in the fourth quarter once the lead is too big for the time left and a team has pulled its starters, the same rule as the comparison page. Win and loss columns are whole games.")
    if k in RATED:
        notes.append("Points scored and allowed per 100 possessions." + (" In games whose play-by-play isn’t complete, possessions are estimated from the box score." if (q.get("seasons") or [0])[0] < 2017 and not (q.get("dates") and q["dates"][0] and q["dates"][0] > "2016-08") else ""))
    return {"sentence": f"{s} {sc}{' in the ' + q['side'].title() if q.get('side') else ''}: {v}.", "tables": [{"title": None, "cols": ["", "Team", *(["Season"] if one else []), "W-L", *(("Off.", "Def.", "Net") if k in RATED else ("Win %", "Scored", "Allowed", "Diff"))], "rows": T, "hl": [{"rec": 2, "w": 2, "l": 2, "pts": 4, "allow": 5, "diff": 6, "ort": 3, "drt": 4, "net": 5}[k] + one], "shown": q.get("limit", 10)}],
            "notes": notes + ([since(q)] if q.get("career") or q.get("cut") else []) + lacks(q), "value": v, "leader": club(q, r["tid"], one and r["s"]), "n": len(rows)}


def one_season(q):
    a, b = q.get("seasons") or (0, 1)
    return a == b and q.get("ty", 2) == 2


def a_place(q, rows, notes, seeded, val):
    """Where one team stands in a ranking."""
    k, t, n = q["rank"], q["team"], len(rows)
    i = next((i for i, z in enumerate(rows) if z["tid"] == t), None)
    if i is None:
        raise Unsure(f"The {club(q, t)} weren’t in the {q['side'].title()} then." if q.get("side") and one_season(q) and conf(t, q["seasons"][0]) != q["side"] else f"I found no games of the {club(q, t)} there.", ["that team"])
    r = rows[i]
    same = [z for z in rows if z["tid"] != t and round(val(z), 9) == round(val(r), 9)]
    known = seeded and same and all(S.seeds.get(str(q["seasons"][0]), {}).get(str(z["tid"])) for z in [r, *same]) and (q.get("side") or all(conf(z["tid"], q["seasons"][0]) == conf(t, q["seasons"][0]) for z in same))
    pos = i + 1 if known else 1 + sum(1 for z in rows if (val(z) < val(r) - 1e-9 if q.get("low") else val(z) > val(r) + 1e-9))
    text = f"{r['w']}–{r['n'] - r['w']}" if k in ("rec", "w", "l") else signed(val(r)) if k in ("diff", "net") else data.dec(val(r))
    what = {"rec": "by record", "w": "in wins", "l": "in losses"}.get(k) or "in " + team_called(k)
    over_ = (q.get("seasons") or [0, 0])[1] != espn.current_season()
    s = f"The {club(q, t)} {'were' if over_ else 'are'} {'tied for ' if same and not known else ''}{ordinal(pos)} of {n} teams{' in the ' + q['side'].title() if q.get('side') else ''} {what}{' (fewest first)' if k == 'allow' else ' (best first)' if k == 'drt' else ' (lowest first)' if q.get('low') else ''} {scope_text(q, None, ('team',))}: {text}" + (f" (tied with the {andlist(club(q, z['tid']) for z in same[:3])}{' and others' if len(same) > 3 else ''})" if same else "") + "."
    T = [[str(j + 1), club(q, z["tid"]), f"{z['w']}–{z['n'] - z['w']}", *([] if k in ("rec", "w", "l") else [signed(val(z)) if k in ("diff", "net") else data.dec(val(z))])] for j, z in enumerate(rows)]
    return {"sentence": s, "tables": [{"title": None, "cols": ["", "Team", "W-L", *([] if k in ("rec", "w", "l") else [TEAM_RANK[k]])], "rows": T, "hl": [2 if k in ("rec", "w", "l") else 3], "shown": max(10, min(n, i + 1))}], "notes": notes, "value": pos}


def team_games(q, sql, P, side):
    """The most points (or fewest, or the biggest win) by a team in one game."""
    k = q["rank"]
    by_ = lambda r: "" if q.get("team") else f", by the {team_then(r['tid'], r['d'])}"
    side_ = f"the {club(q, q['team'])}" if q.get("team") else f"a team in the {q['side'].title()}" if q.get("side") else "a team"
    if k in TEAM_BOX:
        a, b = over(k)
        rows = fetch(f"select z.*,a,b,a/nullif(b,0) v from (select gid,tid,any_value(s) s,any_value(d) d,any_value(h) h,any_value(opp) opp,any_value(sc) sc,any_value(osc) osc from ({sql}) group by 1,2) z join (select gid,tid t2,{a} a,{b or '1'} b from box group by 1,2) y on y.gid=z.gid and y.t2{'<>' if q.get('vs') else '='}z.tid {' where ' + side_sql(q['side'], 'z.tid') if q.get('side') else 'where true'} and a is not null and b>={ {"f3p": 10, "ftp": 10, "f2p": 30}.get(k, 40) if b else 1} order by v {'asc' if q.get('low') else 'desc'},b desc,d desc limit {q.get('limit', 10)}", P)
        if not rows:
            return none_found(q)
        r = rows[0]
        return {"sentence": f"The {'fewest' if q.get('low') and STAT[k][2] != 'pct' else 'lowest' if q.get('low') else 'best' if STAT[k][2] == 'pct' else 'most'} {STAT[k][0]} {'allowed ' * bool(q.get('vs'))}by {side_} in a game {scope_text(q, None, ('team',))} is {team_text(k, r['v']) if b else comma(r['v'])}{by_(r)} on {day(r['d'])} {'against' if r['h'] else 'at'} {r['opp']} ({r['sc']}–{r['osc']}).", "tables": [{"title": None, "cols": ["Team", "Date", "Game", STAT[k][1], "Result"], "rows": [[team_then(z["tid"], z["d"]), day(z["d"]), f"{'vs.' if z['h'] else 'at'} {z['opp']}", team_text(k, z["v"]) if b else comma(z["v"]), f"{z['sc']}–{z['osc']}"] for z in rows], "hl": [3]}], "notes": ["Added up from the players’ box scores."] + ([since(q)] if q.get("career") or q.get("cut") else []) + lacks(q), "value": r["v"], "n": len(rows)}
    order = {"pts": "sc", "allow": "osc", "diff": "sc-osc"}.get(k)
    if not order:
        raise Unsure("A record isn’t something a team has in one game. Try points scored, points allowed or point difference.", ["in a game"])
    rows = fetch(f"select * from (select gid,tid,any_value(s) s,any_value(d) d,any_value(h) h,any_value(opp) opp,any_value(oid) oid,any_value(sc) sc,any_value(osc) osc,any_value(ty) ty from ({sql}) group by 1,2){side or ' where true'}{'' if k != 'diff' else ' and sc<osc' if q.get('low') else ' and sc>osc'} order by {order} {'asc' if q.get('low') else 'desc'},d desc limit {q.get('limit', 10)}", P)
    if not rows:
        return none_found(q)
    r = rows[0]
    v = r["sc"] - r["osc"] if k == "diff" else r["sc"] if k == "pts" else r["osc"]
    what = {"pts": f"{'fewest' if q.get('low') else 'most'} points by {side_} in a game", "allow": f"{'fewest' if q.get('low') else 'most'} points allowed by {side_} in a game", "diff": ("biggest loss" if q.get("low") else "biggest win") + (f" by {side_}" if q.get("team") or q.get("side") else "")}[k]
    s = f"The {what} {scope_text(q, None, ('team',))} is {abs(v)}{' points' * (k == 'diff')}{by_(r)} on {day(r['d'])} {'against' if r['h'] else 'at'} the {team_then(r['oid'], r['d'], r['opp'])} ({r['sc']}–{r['osc']})."
    return {"sentence": s, "tables": [{"title": None, "cols": ["Team", "Date", "Game", "Scored", "Allowed"], "rows": [[team_then(z["tid"], z["d"]), day(z["d"]), f"{'vs.' if z['h'] else 'at'} {team_then(z['oid'], z['d'], z['opp'])}", str(z["sc"]), str(z["osc"])] for z in rows], "hl": [{"pts": 3, "allow": 4, "diff": 3}[k]]}], "notes": ([since(q)] if q.get("career") or q.get("cut") else []) + lacks(q), "value": v, "n": len(rows)}


def signed(x):
    t = data.dec(abs(x))
    return t if t == "0.0" else f"{'+' if x > 0 else '−'}{t}"


DATED = {"number": "jersey numbers", "position": "positions", "college": "college", "country": "country", "state": "home state", "town": "birthplace", "hs": "high school", "hand": "shooting hand", "conf": "conference"}  # what "about" answers from the fact tables


def a_conf(q):
    """The conference of a team, or of the team a player is on, with every season it was another one."""
    who, t = q["players"][:1], q.get("team")
    rows = fetch(f"select s,tid,conf,min(d) a,max(d) z from b where {f'pid={who[0]}' if who else f'tid={int(t)}'} and conf is not null and ty in (2,3)" + (f" and s between {q['seasons'][0]} and {q['seasons'][1]}" if q.get("seasons") else "") + " group by 1,2,3 order by a")
    if not rows:
        raise Unsure(f"{nm(who[0]) if who else 'They'} didn’t play then, or it was before the conferences began in 1970-71.", ["conference"])
    runs = []
    for r in rows:
        if runs and (runs[-1]["tid"], runs[-1]["conf"]) == (r["tid"], r["conf"]):
            runs[-1] |= {"z": r["z"], "s1": r["s"]}
        else:
            runs.append({**r, "s1": r["s"]})
    r, side = runs[-1], lambda r: r["conf"].title() + "ern Conference"
    now = r["s1"] == espn.current_season()
    who_ = nm(who[0]) if who else f"The {TEAM[t]}"
    s = f"{who_} {('is' if now else 'was last') if who else ('are' if now else 'were')} in the {side(r)}{f', with the {team_then(r['tid'], r['z'])}' if who else ''}{'' if now else f' ({season_label(r['s1'])})'}."
    if len({x["conf"] for x in runs}) > 1:
        s += f" {'His teams were' if who else 'They were'} in the {'West' if r['conf'] == 'east' else 'East'} {andlist(season_label(x['s']) if x['s'] == x['s1'] else f'from {season_label(x['s'])} to {season_label(x['s1'])}' for x in runs if x['conf'] != r['conf'])}."
    return {"sentence": s, "tables": [{"title": None, "cols": ["Conference", "Team", "From", "To"], "rows": [[x["conf"].title(), team_then(x["tid"], x["a"]), season_label(x["s"]), season_label(x["s1"])] for x in runs[::-1]], "hl": [0], "shown": 40}], "notes": ["The East and West conferences began in 1970-71."] if rows[0]["s"] < 1975 else [], "value": r["conf"], "n": len(runs)}


def a_dated(q, tick):
    """What a player wore and where he was listed, a new row at every change; or his college and country."""
    k = q["what"]
    if k == "conf":
        return a_conf(q)
    p = q["players"][0]
    if k in F.PLAYER and k != "posn":
        v = next((r[k] for r in fetch(f"select {k} from bio where pid={int(p)}")), None)
        if v == "" and k == "college":
            return {"sentence": f"{nm(p)} has no college listed: he didn’t play at one.", "tables": [], "notes": [], "value": ""}
        if k == "hand" and v:
            return {"sentence": f"{nm(p)} shoots {v.lower()}-handed.", "tables": [], "notes": ["That is his shooting hand on Basketball-Reference. Some players write or pass with the other one."], "value": v}
        if v and k in ("hs", "state", "town"):
            return {"sentence": f"{nm(p)} went to {andlist(v.split('; '))}." if k == "hs" else f"{nm(p)} was born in {v}.", "tables": [], "notes": [], "value": v}
        if not v:
            raise Unsure(f"I have no {k} on record for {nm(p)}.")
        return {"sentence": f"{nm(p)} went to {andlist(v.split(', '))}." if k == "college" else f"{nm(p)} is listed as from {v}.", "tables": [], "notes": [], "value": v}
    out = []
    for r in fetch(f"select s,tid,{'array_to_string(nums,chr(44)||chr(32))' if k == 'number' else 'lp'} v,min(d) a,max(d) z,count(*) filter (ty=2) g from b where pid={int(p)} and ty in (2,3) group by 1,2,3 order by a"):
        if out and (out[-1]["v"], out[-1]["tid"]) == (r["v"], r["tid"]):
            out[-1] |= {"z": r["z"], "g": out[-1]["g"] + r["g"]}
        else:
            out.append(r)
    if not any(r["v"] for r in out):
        raise Unsure(f"I have no {DATED[k]} on record for {nm(p)}.")
    runs = []
    for r in out:
        if not r["v"]:
            continue
        if not runs or runs[-1][0] != r["v"]:
            runs.append([r["v"], r["a"], r["z"]])
        runs[-1][2] = r["z"]
    now = S.names.by[p]["z"] >= espn.current_season()
    said = [f"{'number ' if k == 'number' and not i else ''}{v} ({a:%b %Y} – {'now' if now and i == len(runs) - 1 else f'{z:%b %Y}'})" for i, (v, a, z) in enumerate(runs)]
    s = f"{nm(p)} has {'worn' if k == 'number' else 'been listed at'} {', then '.join(said)}."
    return {"sentence": s, "tables": [{"title": None, "cols": ["Number" if k == "number" else "Position", "Team", "From", "To", "G"], "rows": [[r["v"] or "Not known", team_then(r["tid"], r["a"]) if r["tid"] in TEAM else "Other", day(r["a"]), day(r["z"]), str(r["g"])] for r in out], "hl": [0], "shown": 40}],
            "notes": ["Dates are his first and last game in it, playoffs included. G counts regular season games. Numbers are recorded season by season, so a change during a season can’t be dated to the day." if k == "number" else "Positions are listed season by season. Dates are his first and last game, playoffs included."], "value": [v for v, *_ in runs], "n": len(out)}


def a_about(q, tick):
    if q["what"] in DATED:
        return a_dated(q, tick)
    p, k = q["players"][0], q["what"]
    if k not in ("height", "weight", "draft", "dob"):
        return honors.a_about(q, S)
    if p < 0:
        raise Unsure(f"I only have stats for {nm(p)}, not awards or details.")
    tick(f"Looking up {nm(p)}")
    try:
        import bref  # knows everyone who retired before play-by-play
        b = bref.bio(S.slug[p]) if p in S.slug and p >= 10**9 else espn.bio(str(p))
    except Exception:
        raise Unsure(f"I couldn’t load {nm(p)}’s details. Try again in a minute.")
    n = nm(p)
    if k != "dob":
        if not b.get(k):
            raise Unsure(f"I don’t have a {k} for {n}.")
        m = re.match(r"(\d{4}): Rd (\d+), Pk (\d+)(?: \((\w+)\))?", b[k]) if k == "draft" else None
        s = {"height": f"{n} is {b[k].replace(chr(39) + ' ', chr(39))} tall.", "weight": f"{n} weighs {b[k]}.", "draft": f"{n} was picked number {m[3]}{f' by {m[4]}' if m[4] else ''} in round {m[2]} of the {m[1]} draft." if m else f"{n}’s draft: {b[k]}."}[k]
        return {"sentence": s, "tables": [], "notes": [], "value": b[k]}
    if k == "dob":
        born = S.names.by[p].get("dob") or (datetime.date(*map(int, reversed(b["dob"].split("/")))) if re.fullmatch(r"\d+/\d+/\d{4}", b.get("dob") or "") else None)
        if not born:
            raise Unsure(f"I don’t have a birth date for {n}.")
        born, t = datetime.date.fromisoformat(str(born)[:10]), datetime.date.today()
        age = t.year - born.year - ((t.month, t.day) < (born.month, born.day))
        return {"sentence": f"{n} was born on {born:%b} {born.day}, {born.year}, {age} years ago.", "tables": [], "notes": [], "value": age}


RATE_NAME = {"diff": "point difference", "net": "net rating", "ortg": "offensive rating", "drtg": "defensive rating"}
RATING = {"ortg": "points scored", "drtg": "points allowed", "net": "the difference", "diff": "plain points"}


def a_onoff(q, tick):
    """How a player's team did per 100 possessions with him on the floor and off it, in the games he played."""
    p = q["players"][0]
    x = for_player(q, p, tick)
    if q.get("by") == "quarter":
        raise Unsure("I can’t split on and off the floor by quarter. Ask about one quarter at a time, like “in the 4th quarter”.", ["quarter"])
    base = {k: v for k, v in x.items() if k not in ("clutch", "qs", "left", "garb")}
    sql, P = where(base, [p])
    by = {"month": "month(d)", "opp": "oid", "home": "h", "win": "win"}.get(q.get("by"), "s")
    got, whole, notes = {}, sources(x) in ("full", "garb"), []
    k = (q["metrics"] or ["net"])[0]
    odds = fetch(f"select count(*) filter (gar.ok) n,count(*) filter (odd) odd,count(*) filter (odd and m0 is null) dark from ({sql}) p join gar using(gid,pid)", P)[0]
    short = "" if not odds["odd"] else " and not odd" if not whole or k in ("ortg", "drtg") or x.get("garb") == 1 and k == "diff" else " and m0 is not null" if k == "diff" else ""  # what can't be put right is left out: never plain points added up from plays that miss some
    gone = odds["odd"] if short == " and not odd" else odds["dark"] if short else 0
    if gone * 10 > odds["n"]:
        raise Unsure(f"ESPN’s play-by-play leaves out some baskets in {gone:,} of these {odds['n']:,} games, too many to count {'that' if whole else 'part of a game'} with him on and off the floor." + (" I can give the net rating." if whole else ""), [RATE_NAME[k]], near=[{**{z: v for z, v in q.items() if z not in FOUND}, "metrics": ["net"]}] if whole else [])
    if gone:
        sql = f"select p.* from ({sql}) p left join gar g using(gid,pid) where not (coalesce(g.odd,false){'' if short == ' and not odd' else ' and g.m0 is null'})"
        notes.append(f"ESPN’s play-by-play leaves out some baskets in {gone:,} of these {odds['n']:,} games, so {'that game is' if gone == 1 else 'those games are'} left out.")
    if whole:  # whole games: the comparison page's own rows
        a = S.cur().execute(f"select {by} k,pid,gid,s,coalesce(m0,0) m0,coalesce(m1,0) m1,coalesce(gs,0) gs from ({sql}) left join (select gid,pid,m0,m1,gs from gar) using(gid,pid)", P).fetchnumpy()
        for y in pbp_years([int(a["s"].min()), int(a["s"].max())]) if len(a["s"]) else []:
            m = a["s"] == y
            i, ok = S.adv(y, a["pid"][m], a["gid"][m], 0)
            if i is None:
                continue
            for j, z, *miss, late in zip(i[ok], *(a[c][m][ok] for c in ("k", "m0", "m1", "gs"))):
                r = S.rows[y][j]
                if r[2 * SEC] <= 0:
                    continue
                t = got.setdefault(z.item() if hasattr(z, "item") else z, np.zeros(12))
                t[10:] += miss if not (x.get("garb") == 1 and late) else 0  # the comparison page's rule
                for off in (0,) if x.get("garb") == 1 else (0, SEC):
                    g = data.unflat(r[off:off + SEC].astype(float).tolist())
                    on, un = g["on"], g["off"]
                    t[:8] += [on[0][STATS.index("pts")], on[1][STATS.index("pts")], *on[2], un[0][STATS.index("pts")], un[1][STATS.index("pts")], *un[2]]
                    t[8] += r[off + NS]
                t[9] += 1
    else:
        fs = pbp_files("seg", x.get("seasons"))
        rows = fetch(f"""with p as ({sql}), z as (select gid,pid,sum(tp) a,sum(op) b,sum(np) c,sum(nop) e,sum(sec) sec from {fs} where {pieces(x)} and gid in (select gid from p) and (pid={p} or pid<0) group by 1,2)
          select {by} k,count(*) g,sum(coalesce(i.a,0)) a,sum(coalesce(i.b,0)) b,sum(coalesce(i.c,0)) c,sum(coalesce(i.e,0)) e,sum(t.a) ta,sum(t.b) tb,sum(t.c) tc,sum(t.e) te,sum(coalesce(i.sec,0)) sec
          from p join z t on t.gid=p.gid and t.pid=-p.tid left join z i on i.gid=p.gid and i.pid=p.pid group by 1""", P)
        got = {r["k"]: np.array([r["a"], r["b"], r["c"], r["e"], r["ta"] - r["a"], r["tb"] - r["b"], r["tc"] - r["c"], r["te"] - r["e"], r["sec"], r["g"], 0, 0], float) for r in rows}
    if not got:
        return none_found(q, p)

    def rate(t, off):
        a, b, c, e = t[4:8] if off else t[:4]
        miss = t[11 if off else 10]
        return None if not c or not e else {"ortg": 100 * a / c, "drtg": 100 * b / e, "net": 100 * a / c - 100 * b / e + 200 * miss / (c + e), "diff": a - b + miss}
    allt = sum(got.values())
    on, un = rate(allt, 0), rate(allt, 1)
    if not on or not un:
        return none_found(q, p)
    split = k in ("ortg", "drtg") or gone == odds["odd"] or not odds["odd"]  # whether points scored and allowed can be shown apart
    if not split:
        notes.append(f"ESPN’s play-by-play leaves out some baskets in {odds['odd'] - gone:,} of these games." + (f" {'In the ones without garbage time' if x.get('garb') == 1 else 'There'} the box score’s plus/minus is used" if odds["odd"] > odds["dark"] else " No plus/minus was kept then, so this can be slightly off") + ", and points scored and allowed aren’t shown apart.")
    f = lambda v, k: f"{v:+,.0f}".replace("-", "−") if k == "diff" else signed(v) if k == "net" else data.dec(v)
    sc = scope_text(x, p, ("team",))
    tms = {r["tid"] for r in fetch(f"select distinct tid from ({sql})", P)}
    team = f"the {TEAM[tms.pop()]}" if len(tms) == 1 else "his teams"
    say = {"net": lambda r: f"{'outscored' if r['net'] >= 0 else 'were outscored by'} {'opponents by ' if r['net'] >= 0 else ''}{data.dec(abs(r['net']))}", "ortg": lambda r: f"scored {data.dec(r['ortg'])}", "drtg": lambda r: f"allowed {data.dec(r['drtg'])}", "diff": lambda r: ""}[k]
    say2 = lambda r: f(r[k], k)
    first, other = (un, on) if q.get("side") == "off" else (on, un)
    a, b = ("off", "on") if q.get("side") == "off" else ("on", "off")
    s = f"With {nm(p)} {a} the floor, {team} {say(first)} points per 100 possessions {sc}. With him {b} it: {say2(other)}."
    if k == "diff":
        n = int(allt[9])
        one = lambda r: f"{'outscored opponents by' if r['diff'] >= 0 else 'were outscored by'} {abs(r['diff']):,.0f} points ({signed(r['diff'] / n)} per game)"
        s = f"With {nm(p)} {a} the floor, {team} {one(first)} {sc}. With him {b} it, they {one(other)}. That is over {n} game{'s' * (n != 1)} he played."
    if q.get("by") == "season" and len(got) > 1:
        ys = sorted(got, reverse=True)
        s = f"{RATE_NAME[k].capitalize()} for {nm(p)}’s team with him on and off the floor, by season: " + newest([(y, f"{f(u[k], k) if u else '–'} on and {f(v[k], k) if v else '–'} off") for y in ys for u, v in [(rate(got[y], 0), rate(got[y], 1))]], "; ")
    lab = {"s": season_label, "month(d)": lambda m: datetime.date(2000, m, 1).strftime("%B"), "oid": lambda t: TEAM.get(t, "Other"), "h": lambda h: "Home" if h else "Away", "win": lambda w: "Wins" if w else "Losses"}[by]
    order = [k, *(m for m in RATING if m != k and m != "diff" and (split or m == "net"))]  # the one asked about comes first, where a phone shows it
    line = lambda name, t: [name, str(int(t[9])), data.dec(t[8] / 60, 0), *(z for m in order for z in ((lambda u, v: (f(u[m], m) if u else "–", f(v[m], m) if v else "–"))(rate(t, 0), rate(t, 1))))]
    rows = [line(lab(z), t) for z, t in sorted(got.items(), key=lambda z: str(z[0]))]
    if len(rows) > 1:
        rows.append(line("All", allt))
    return {"sentence": s, "tables": [{"title": "On and off the floor" + (": points, then per 100 possessions" if k == "diff" else ", per 100 possessions"), "cols": [{"s": "Season", "month(d)": "Month", "oid": "Opponent"}.get(by, ""), "G", "MIN on", *(f"{ {'ortg': 'Scored', 'drtg': 'Allowed', 'net': 'Net', 'diff': 'Points'}[m]} {z}" for m in order for z in ("on", "off"))], "rows": rows, "hl": [3, 4]}],
            "notes": ["Only games he played in are counted.", *notes, *notes_for(x, [], [])], "value": {"on": on[k], "off": un[k]}, "n": int(allt[9])}


def answer_one(q, tick, **extra):
    """Every answer, and every season of a list of seasons, goes through cover() first."""
    run = {**cover(q, tick), **extra}
    try:
        return run, (each_season if q.get("by") and q["kind"] in ("leaders", "teams", "best") else KINDS[q["kind"]])(run, tick)
    except Unsure as e:
        if e.rate:  # offered for the question as it was asked, not for the part that was being worked out
            e.near = [{**{k: v for k, v in q.items() if k not in FOUND}, "agg": "avg"}]
        raise


def each_season(q, tick):
    """The leaders, the top teams or the best game of every season: the ordinary ranking, asked once a season. The sentence is the newest season's own."""
    a, b = q["seasons"] if q.get("seasons") else [max(q.get("lo") or floor(q), 1956), espn.current_season()]
    x = {k: v for k, v in q.items() if k not in (*FOUND, "by", "career", "seasons", "assumed")}
    n, got, skipped, why, notes, T = q.get("limit", 1), [], [], None, [], None
    for y in range(min(b, espn.current_season()), a - 1, -1):
        tick(f"Looking at {season_label(y)}")
        try:
            _, r = answer_one({**x, "seasons": [y, y]}, tick, _short=1)
        except Unsure as e:
            skipped.append(season_label(y))
            why = e
            continue
        if r.get("empty") or not r["tables"] or not r["tables"][0]["rows"]:
            continue
        got.append(r)
        notes += [z for z in r["notes"] if z not in notes]
        t = r["tables"][0]
        off = 0 if t["cols"][0] or n > 1 else 1  # the place number says nothing when there is one row a season
        who = 0 if t["cols"][0] else 1
        order = [*range(off, who + 1), *(h for h in t["hl"] if h > who)]  # the number asked for right after the name, where a phone shows it
        order += [i for i in range(off, len(t["cols"])) if i not in order]
        T = T or {"title": None, "cols": ["Season", *(t["cols"][i] for i in order)], "hl": [order.index(h) + 1 for h in t["hl"] if h in order], "rows": [], "shown": 80}
        T["rows"] += [[season_label(y), *(z[i] for i in order)] for z in t["rows"][:n]]
    if not got:
        if why:
            raise why
        return none_found(q, *q["players"][:1])
    low, gone = ("Players with at least", "Teams need"), ("The score during", "Play-by-play is missing")
    notes = [z for z in notes if not z.startswith(("Covers ", *low, *gone))] + ["Each season has its own minimum number of games."] * any(z.startswith(low) for z in notes) + ["A few games have no play-by-play, so they aren’t counted."] * any(z.startswith(gone) for z in notes)
    notes += [f"Left out, because too many games lack what this needs: {andlist(skipped)}."] if skipped else []
    return {"sentence": got[0]["sentence"] + (" Every season is in the table." if len(got) > 1 else ""), "tables": [T], "notes": notes, "value": None, "n": len(got)}


def thin(q, tick):
    """The plays of some games leave out a basket or two, which a quarter, clutch time or a shot count can't put right. Say so."""
    if q["kind"] in ("team", "teams", "onoff", "live") or sources(q) not in ("seg", "trash") and not q.get("shot"):
        return []
    if not q["players"]:
        a, b = q.get("seasons") or [0, 9999]
        if q.get("dates"):
            a, b = max(a, season_of(q["dates"][0]) or 0), min(b, season_of(q["dates"][1]) or 9999)
        return ["ESPN’s play-by-play leaves out some baskets, most of them in 2015-16, so numbers from that season can be a little low."] if a <= 2016 <= b else ["ESPN’s play-by-play from 2002-03 to 2005-06 leaves out some baskets, so numbers from then can be a little low."] if a <= 2006 and b >= 2003 else []
    out = []
    for i, p in enumerate(q["players"]):
        x = for_player({k: v for k, v in q.items() if k not in PARTS}, p, tick, i) | {"conds": []}
        sql, P = where(x, [p])
        n, bad = S.cur().execute(f"select count(*),count(*) filter (t.pts<>g.pts) from ({sql}) g join (select gid,sum(pts) pts from {pbp_files('seg', x.get('seasons'))} where pid={int(p)} group by 1) t using(gid)", P).fetchone()
        if bad:
            out.append(f"The play-by-play leaves out some of {possess(nm(p))} points in {bad:,} of these {n:,} games, so his real numbers can be a little higher.")
    return out


def a_reach(q, tick):
    """The game in which a running total got to a number, or went past another player's: by one player, or whoever got there first or in the fewest games."""
    k, ty, one, a = q["metrics"][0], q["ty"], q.get("per") == "season", q.get("seasons") or [0, 9999]
    x = "+".join(f"{w}*coalesce({c},0)" for c, w in LIN[k].items())
    part, name = "pid,s" if one else "pid", STAT[k][0]
    left = []
    base = f"select pid,s,d,gid,oid,h,win,sc,osc,{x} x,sum({x}) over w c,row_number() over w n,sum({x}) over (partition by {part}) fin from box where ty={ty} window w as (partition by {part} order by d,gid)"
    # The official season totals next to what the games add up to: up to 1992-93 some box scores are lost.
    span_ = f"s between {int(a[0])} and {int(a[1])}" if one else "true" if q["players"] else f"s<={int(a[1])}"
    real = f"""(select pid,s,t,g,coalesce(t,0)<>b gap,sum(t) over (partition by {part} order by s) tot,sum(g) over (partition by {part} order by s)-g before,g<>bg miss from
        (select pid,s,o.t,coalesce(o.g,0) g,coalesce(b.t,0) b,coalesce(b.g,0) bg from (select pid,s,sum({x}) t,sum(g) g from old where ty={ty} and s<{data.FIRST} group by all) o full join (select pid,s,sum({x}) t,count(*) g from box where ty={ty} and s<{data.FIRST} group by all) b using(pid,s)
         union all select pid,s,sum({x}),count(*),sum({x}),count(*) from box where ty={ty} and s>={data.FIRST} group by all) where {span_})"""
    if q.get("fewest"):  # then the number of games has to be right as well
        real = real.replace("coalesce(t,0)<>b gap", "(coalesce(t,0)<>b or g<>bg) gap")

    def lost(p, till=9999):
        """True when some of his games up to that season are missing, so a day can't be named."""
        return bool(fetch(f"select 1 from {real} where pid={int(p)} and gap and s<={int(till)} limit 1"))
    where = {2: "", 3: " in the playoffs"}[ty]
    span = f"in {season_label(a[0])}" if one and a[0] == a[1] else "in a season" + (honors.span(q) if one and q.get("seasons") else "") if one else "in his career" + (honors.span(q) if q.get("seasons") and not q["players"] else "")
    asked = lambda y: f"Not{honors.span(q)}: " if q.get("seasons") and not a[0] <= y <= a[1] else ""  # a career total is reached once, whichever season was asked about
    lead_in = ""
    if q.get("past"):
        p, o = q["players"][0], q["past"]
        mine, his, top, j, hit = fetch(f"select * from ({base}) where pid={int(p)} order by n"), fetch(f"select d,c from ({base}) where pid={int(o)} order by n"), 0, 0, None
        for r in mine:
            while j < len(his) and his[j]["d"] <= r["d"]:
                top, j = his[j]["c"], j + 1
            if r["c"] > top >= r["c"] - r["x"] and top:
                hit = r
        end = his[-1]["c"] if his else 0
        done = hit and mine[-1]["c"] > end
        if any(lost(z, hit["s"] if done else 9999) for z in (p, o)):
            raise Unsure(f"Some games by {nm(p)} or {nm(o)} are missing from the records I have, so I can’t say which game it was.")
        if not done:
            return {"sentence": f"{nm(p)} has {comma(mine[-1]['c'] if mine else 0)} {name}{where} and {nm(o)} has {comma(end)}, so he has {'not passed him' if not mine or mine[-1]['c'] <= end else 'been ahead of him from the start'}.", "tables": [], "notes": [], "value": None}
        R, what, lead_in = [hit], f"passed {nm(o)} in career {name}{where}", asked(hit["s"])
    else:
        N, who = q["to"], q["players"]
        R = fetch(f"select * from ({base}) where c>={int(N)} and c-x<{int(N)}" + ("" if who and not one else f" and s between {int(a[0])} and {int(a[1])}") + (f" and pid={int(who[0])}" if who else "") + f" order by {'n,d' if q.get('fewest') else 'd,gid'} limit 50")
        what = f"reached {comma(N)} {name}{where} {span}"
        # everyone who officially got there in a season, or after a season, with lost games
        there = fetch(f"select pid,min(s) s,arg_min(before,s) before from {real} where {'t' if one else 'tot'}>={int(N)} group by pid" if not one else f"select pid,s,case when {int(N)}>=.4*t then floor({int(N)}*g/t/1.3)::int else 0 end before,gap from {real} where t>={int(N)}")  # nobody gets there much sooner than his average for the season says
        holes = {} if one else {z["pid"]: z["s"] for z in fetch(f"select pid,min(s) s from {real} where gap group by pid")}  # his first season with lost games
        bad = [z for z in there if z["pid"] in S.names.by and (not who or z["pid"] == who[0]) and (z["gap"] if one else (who or z["s"] >= a[0]) and holes.get(z["pid"], 9999) <= z["s"])]
        # Nor does a game count when his own games up to it don't add up to the official totals.
        off = {(z["pid"], z["s"]) for z in fetch(f"select pid,s from {real} where gap")} if one and R and min(r["s"] for r in R) < data.FIRST else set()
        shaky = [r for r in R if (r["pid"], r["s"]) in off or holes.get(r["pid"], 9999) <= r["s"]]
        R = [r for r in R if r not in shaky]
        bad += [{"pid": r["pid"], "s": r["s"], "before": r["n"] - 1} for r in shaky if r["pid"] not in {z["pid"] for z in bad}]
        if who and any(not R or z["s"] <= R[0]["s"] for z in bad):
            raise Unsure(f"{nm(who[0])} got there, but some of his games are missing from the records I have, so I can’t say which game it was.")
        rival = [z for z in bad if not who and (not R or (z["before"] < R[0]["n"] if q.get("fewest") else z["s"] <= R[0]["s"]))]  # those who may have been there before the first one found
        early = sorted(rival, key=lambda z: z["s"])[:2]
        if rival and not q.get("fewest") and all(early[0]["s"] < z["s"] for z in [*early[1:], *[r for r in R if r["pid"] != early[0]["pid"]][:1]]):  # the official season totals still settle who was first
            raise Unsure(f"{nm(early[0]['pid'])} was the first, in {season_label(early[0]['s'])}, but some of his games are missing from the records I have, so I can’t say on which day.")
        if rival:
            raise Unsure(f"{andlist(dict.fromkeys(nm(z['pid']) for z in rival[:3]))} got there too, but some games are missing from the records I have, so I can’t be sure of the order.")
        if not R:
            return {"sentence": f"{nm(who[0]) if who else 'No one'} has {'not ' if who else ''}{what}.", "tables": [], "notes": [], "value": None, "empty": 1}
        left = sorted({nm(z["pid"]) for z in bad}) if not who else []
        lead_in = asked(R[0]["s"]) if who and not one else ""
    ids = ",".join(str(z["pid"]) for z in R)
    short = {(z["pid"], z["s"]) for z in fetch(f"select pid,s from {real} where miss and pid in ({ids})")}  # a lost game in which he had none leaves the total right but not his game number
    nth = lambda z: None if any(p == z["pid"] and (y == z["s"] if one else y <= z["s"]) for p, y in short) else z["n"]
    if not one:  # the official total today, whatever the games add up to
        now = {z["pid"]: z["t"] for z in fetch(f"select pid,sum(t) t from {real.replace(f'where {span_})', 'where true)')} where pid in ({ids}) group by pid")}
        R = [{**z, "fin": now.get(z["pid"]) or z["fin"]} for z in R]
    r = R[0]
    first = "" if q["players"] else " was the fastest: he" if q.get("fewest") else " was the first: he"
    s = f"{lead_in}{nm(r['pid'])}{first} {what} on {day(r['d'])} {'against' if r['h'] else 'at'} the {team_then(r['oid'], r['d'])}, {f"his game number {r['n']}, " if nth(r) else ""}with {comma(r['x'])} that day{f'. He finished the season on {comma(r['fin'])}' if one else ''}."
    rows = [[*([i + 1] if len(R) > 1 else []), nm(z["pid"]), day(z["d"]), f"{'vs' if z['h'] else '@'} {team_then(z['oid'], z['d'])}", nth(z) or "–", comma(z["c"]), comma(z["fin"])] for i, z in enumerate(R)]
    return {"sentence": s, "tables": [{"title": None, "cols": [*([""] if len(R) > 1 else []), "Player", "Date", "Opponent", "Game number", "Total that day", "Season total" if one else "Total now"], "rows": rows, "shown": 20}], "notes": ["Counts regular season games only." if ty == 2 else "Counts playoff games only.", *([f"Some box scores are lost, so {andlist(left) if len(left) < 5 else f'{len(left)} players'} who got there later {'is' if len(left) == 1 else 'are'} not in the list."] if left else [])], "value": str(r["d"])}


KINDS = {"reach": a_reach, "missed": a_missed, "live": lambda q, tick: live.answer(q), "onoff": a_onoff, "honor": lambda q, tick: honors.a_honor(q, S), "titles": lambda q, tick: honors.a_titles(q, S), "tally": lambda q, tick: honors.a_tally(q, S), "series": lambda q, tick: honors.a_series(q, S), "about": a_about, "stat": a_stat, "count": a_count, "find": a_find, "best": a_best, "streak": a_streak, "leaders": a_leaders, "compare": a_compare, "h2h": a_h2h, "team": a_team, "teams": a_teams}


# ---------- checking a query that came from outside ----------
WHICH = {"ty", "seasons", "career", "dates", "months", "xmas", "opp", "team", "home", "rnd", "wi", "wo", "win", "pre", "margin", "first", "last", "rest", "bare", "guess", "assumed", "gn", "part", "kind", "players", "metrics", "conds", "asof", *F.GAME}
HIS = {*F.PLAYER, "exc", "start", "mins", "score", "clutch", "qs", "left", "garb", "nth", "age", "inj", "pull", "blow"}
USES = {  # every setting each kind of answer really applies. Anything else is refused, never ignored.
    "stat": {*WHICH, *HIS, "basis", "agg", "by"}, "count": {*WHICH, *HIS, "by", "unit", "cnt", "pair", "show"}, "find": {*WHICH, *HIS, "order", "limit", "unit", "pair"}, "best": {*WHICH, *HIS, "by", "unit", "low", "limit", "pos"}, "streak": {*WHICH, *HIS, "now", "pair", "limit"},
    "leaders": {*WHICH, *HIS, "by", "basis", "agg", "per", "cnt", "low", "limit", "having", "quals", "rankof", "unit", "pos", "whole", "group"}, "compare": {*WHICH, *HIS, "by", "basis", "agg", "each", "cnt", "unit", "pair"}, "h2h": {*WHICH, *HIS, "basis", "agg"} - {"nth", "age", "score"},
    "team": {*WHICH, "now", "agg", "by", "garb", "lead", "vs"} - {"bday"}, "teams": {*WHICH, "by", "rank", "vs", "having", "side", "low", "per", "one", "agg", "limit", "garb", "lead"} - {"bday", "wi", "wo", "first", "last", "rest"}, "about": {"seasons", "team", "what", "players", "kind", "metrics", "conds"}}
USES |= {"missed": {"kind", "players", "seasons", "career", "ty", "assumed"}, "reach": {"kind", "players", "metrics", "conds", "to", "past", "per", "fewest", "ty", "seasons", "assumed"}, "series": {"kind", "players", "metrics", "conds", "team", "opp", "seasons", "rnd", "win", "gn", "sweep"}, "tally": {"kind", "players", "metrics", "conds", "whats", "seasons"}, "live": {"kind", "what", "team", "date", "limit", "players", "metrics", "conds"}, "honor": {*USES["about"], "most", "min", "mates", "list", "limit", "pos", "run", "also"}, "titles": {*USES["about"], "most", "pos", "run"}, "onoff": {*WHICH, *F.PLAYER, "nth", "age", "start", "mins", "clutch", "qs", "left", "garb", "side", "by"}}
SHOTS_USE = {"stat": {*WHICH, *HIS, "by", "shot", "smetric", "agg", "limit"}, "compare": {*WHICH, *HIS, "shot", "smetric", "agg", "each"}, "leaders": {*WHICH, *HIS, "shot", "smetric", "agg", "limit", "low", "quals"}}
SETTING = {**{k: f"a player’s {v}" if k in F.PLAYER else f"a game’s {v}" for k, v in F.NAME.items()}, "whole": "a league total", "lead": "the score during a game", "part": "a point in the season", "show": "a list of teams or dates", "whats": "awards", "left": "the last minutes of games", "pos": "a place in a ranking", "gn": "a game number", "asof": "a cut-off date", "basis": "per 36 or per 100", "agg": "totals or averages", "by": "a split", "unit": "quarters or halves", "low": "lowest", "limit": "a list length", "having": "season averages", "quals": "a minimum", "per": "single seasons", "nth": "a season number", "age": "age", "inj": "injury exits", "pull": "benchings", "blow": "blowouts", "each": "a season for each player", "cnt": "a count", "shot": "shot types", "start": "starting or bench", "mins": "minutes played",
           "clutch": "clutch time", "qs": "quarters", "garb": "garbage time", "score": "the score at that moment", "wi": "a teammate", "wo": "a missing teammate", "first": "first games", "last": "last games", "rest": "rest days", "team": "one team", "now": "a current streak", "order": "first or last", "conds": "a game condition", "metrics": "that stat", "players": "those players"}


def fits(q):
    """Refuse a query this kind of answer would only partly apply."""
    k, who = q["kind"], q["players"]
    ok = SHOTS_USE.get(k, set()) if q.get("shot") else USES[k]
    ok = ok - {"score"} if q.get("shot") else ok
    odd = [z for z in q if z not in ok and q[z] is not None and q[z] != [] and (q[z] != 0 or z in ("home", "win", "start")) and not (z == "agg" and q[z] == "avg")]
    if q.get("by") and (q["by"] != "season" and (k in ("count", "best", "leaders", "compare", "teams") or q.get("shot")) or k == "leaders" and (who or q.get("shot") or any(q.get(z) for z in ("rankof", "having", "per", "pos"))) or k in ("best", "leaders") and (len(q["metrics"]) > 1 or q.get("unit") or q.get("each")) or (q.get("shot") or {}).get("far") or k in ("best", "teams") and (q.get("pos") or q.get("one") or q.get("per")) or k == "compare" and (q.get("cnt") or q.get("each") or q.get("shot"))):
        odd.insert(0, "by")
    if q.get("by") in SPLIT and not (k == "stat" and not q.get("shot") or k == "team" and q["by"] == "dow"):
        raise Unsure(f"I can split one player’s numbers{' or a team’s results' if q['by'] == 'dow' else ''} by {F.NAME[{'pos': 'posn'}.get(q['by'], q['by'])]}, but not that.", ["that split"])
    if gone := [z for z in F.used(q) if not S.has & {"posn": {"pos"}, "num": {"nums"}, "bday": {"born"}, **dict.fromkeys(("dow", "mday", "conf", "any", "not"), S.has)}.get(z, {z})]:
        raise Unsure(f"I don’t have the {F.NAME[gone[0]]} on file yet.", [F.NAME[gone[0]]])
    if "diff" in q["metrics"] and k not in ("team", "teams", "onoff"):
        raise Unsure("Point difference is a team number. For a player, ask for his plus/minus, or for his team’s point difference with him on the floor.", ["point difference"])
    if k in ("team", "teams") and any(set(a) & {*F.PLAYER, "bday", "start", "mins", "rest"} for a in inside(q)):
        raise Unsure("An “or” or “except” about a player doesn’t fit a question about teams.", ["either or"])
    if k == "streak" and q.get("team") and not who and inside(q):
        odd.append("any")
    if any(c["k"] == "dunk" for c in asked(q)) and sources(q) != "full":
        raise Unsure("As a condition I can only count dunks over whole games.", ["dunks"])
    if "dunk" in q["metrics"] and k != "best":
        raise Unsure("Ask for dunks as a shot type.", ["dunks"], near=[{**{z: v for z, v in q.items() if z not in FOUND}, "metrics": [], "shot": {"kind": "dunk"}}])
    if k == "team" and q.get("garb") and {"rec", "w"} & set(q["metrics"]):
        raise Unsure(NO_REC, ["garbage time"])
    if k == "streak" and q.get("team") and not who:  # a team's streak, which only knows wins and losses
        odd += [z for z in (*HIS, "start") if q.get(z) is not None and (q[z] != 0 or z == "start") and q[z] != []]
    if not who and k not in ("team", "teams", "about"):
        odd += [z for z in ("nth", "age", "inj", "pull", "blow") if q.get(z) and not (z in ("nth", "age") and k in ("leaders", "best", "find", "streak") and not q.get("rankof") and not q.get("shot"))]
    if sources(q) in ("seg", "trash") and k != "onoff" and (set(q["metrics"]) & ADV or q.get("basis") == "100"):
        raise Unsure("Usage, on/off, ratings and per-100 numbers aren’t available for part of a game. Try points, shooting, rebounds or assists.", ["that stat"])
    if k == "teams" and (q.get("lead") or q.get("garb")):  # over a few games these say little, and some games lack the plays
        extra = [z for z in (*F.GAME, "dates", "months", "xmas", "opp", "home", "rnd", "gn", "asof", "rest", "part", "win", "margin", "h2h", "first", "last", "one", "team", "age", "nth") if q.get(z) is not None]
        if extra or q["ty"] != 2:
            raise Unsure(f"I can rank teams {'by garbage time' if q.get('garb') == 2 else 'without garbage time' if q.get('garb') else 'by the score during a game'} only over full regular seasons, for the whole league or one conference.", [parts_name(q)],
                         near=[{**{z: v for z, v in q.items() if z not in (*FOUND, *extra)}, "ty": 2}])
        if q.get("garb") and q["rank"] in ("rec", "w", "l"):
            raise Unsure(NO_REC, ["garbage time"])
        if q.get("career") or q.get("seasons") and q["seasons"][0] < data.SOLID:
            z = {a: b for a, b in q.items() if a not in (*FOUND, "career", "assumed")}
            raise Unsure(f"{'Play-by-play' if q.get('garb') else 'The score during the game'} is missing for too many games of some teams before {season_label(data.SOLID)}, so ranking them wouldn’t be fair. From then on it is nearly complete.", [parts_name(q)],
                         near=[{**z, "seasons": [data.SOLID, q["seasons"][1] if q.get("seasons") else espn.current_season()]}] if q.get("career") or q["seasons"][1] >= data.SOLID else [])
    if k == "teams" and q.get("one") and q["rank"] not in ("pts", "allow", "diff", *TEAM_BOX):
        raise Unsure("A record isn’t something a team has in one game. Try points scored, points allowed or point difference.", ["in a game"])
    their = [z for z in ([q.get("rank")] if k == "teams" else q["metrics"]) if z not in TEAM_BOX and not (k == "team" and z == "pts")] if q.get("vs") else []
    if their or q.get("vs") and k == "team" and not q["metrics"] or any(h.get("vs") and h["k"] not in TEAM_BOX for h in q.get("having", [])):
        raise Unsure("For opponents I have box score numbers, such as threes or rebounds allowed. For the rest ask for points allowed or defensive rating.", ["opponents’ numbers"])
    if k == "honor" and q.get("run") and any(q.get(z) for z in ("mates", "pos", "min")) or k == "titles" and q.get("run") and q.get("pos"):
        raise Unsure("I can list everyone who won in a row, or the longest run, but not combine that with teammates or a place in a ranking.", ["in a row"])
    if k == "honor" and q.get("mates") and who:
        raise Unsure("I can say which honors his teammates won while playing with him, but not count one player’s honors next to a certain teammate.", ["that teammate"])
    if k == "honor" and q.get("mates") and any(q.get(z) for z in ("min", "pos")):
        raise Unsure("I can say which of his teammates won it while playing with him, but not rank them.", ["his teammates"])
    if k == "leaders" and q.get("cnt") and (q.get("having") or q.get("low")):
        odd.append("having" if q.get("having") else "low")
    if k in ("series", "honor", "titles", "tally", "about") and q["conds"]:
        odd.append("conds")
    if k == "streak" and q.get("now") and not who and q.get("age"):
        odd.append("age")
    if q.get("run") and (len(who) > 1 or who and (k != "honor" or q.get("team"))) or k == "honor" and len(who) > 1:
        odd.append("players")
    if whole_side(q) and not q.get("seasons") and not q.get("dates") and any(S.names.by[p]["a"] < 1971 for p in who):
        raise Unsure("The East and West conferences started in 1970-71, during or after his career. I can count from there.", ["the conference"], near=[{**{a: b for a, b in q.items() if a not in ("career", "assumed")}, "seasons": [1971, espn.current_season()]}])
    if (k == "teams" and q.get("side") or whole_side(q)) and (q.get("seasons") or [0, 1971])[1] < 1971:
        raise Unsure("The East and West conferences started in 1970-71.", ["the conference"], near=[{a: b for a, b in q.items() if a not in ("side", "opp")}])
    if k == "teams" and q.get("by") and q.get("having"):
        raise Unsure("I can list every team season that meets those conditions, but not season by season.", ["by season"], near=[{**{a: b for a, b in q.items() if a not in (*FOUND, "by")}, "per": "season"}])
    if k == "teams" and q.get("team") and not q.get("one") and (q.get("rank") in TEAM_BOX or any(q.get(z) for z in ("per", "by", "having", "limit", "vs", "garb", "lead")) or q.get("agg") == "total"):
        odd.append("team")
    if q.get("shot") and q["metrics"]:
        odd.append("metrics")
    if k == "reach":
        if q["ty"] == 23:
            raise Unsure("Running totals are for the regular season or for the playoffs, not both together.", ["both together"])
        if len(q["metrics"]) != 1 or q["metrics"][0] not in LIN or q["metrics"][0] == "pm":
            raise Unsure("Running totals work for one stat that is counted, such as points, rebounds, assists or threes.", ["that stat"])
        if ("to" in q) == ("past" in q) or len(who) > 1 or "past" in q and (not who or q["past"] == who[0] or q.get("per") or q.get("fewest")) or q["conds"]:
            raise Unsure("For a running total I need one number to reach, or one player and the player he passed in career totals.")
        if who and q.get("fewest"):
            odd.append("fewest")
    if set(q["metrics"]) & {"ws", "vorp"} and q.get("basis", "game") != "game" and not set(q["metrics"]) - {"ws", "vorp"}:
        raise Unsure(f"{'Win Shares come as a total or per 48 minutes' if 'ws' in q['metrics'] else 'VORP comes as a total or per 82 games'}, not {BASIS[q['basis']]}.", ["that rate"], near=[{k: v for k, v in q.items() if k not in (*FOUND, "basis")}])
    if k in ("team", "teams", "h2h") and q["conds"] or k == "leaders" and q.get("cnt") and q.get("quals"):
        odd.append("conds" if q["conds"] and k != "leaders" else "quals")
    if k == "best" and q["metrics"] and not all(z in LINE for z in q["metrics"]):
        raise Unsure(f"I can’t find a single game by {STAT[next(z for z in q['metrics'] if z not in LINE)][0]}. Points, rebounds, assists, steals, blocks, threes, shooting and Game Score work.", ["that stat"])
    if odd:
        t = SETTING.get(odd[0], odd[0])
        if odd[0] == "by" and q["by"] == "season" and "by" in ok:
            raise Unsure("Season by season works for one ordinary number at a time, over whole games.", ["by season"], near=[{a: b for a, b in q.items() if a not in (*FOUND, "by")}])
        raise Unsure(f"I can’t use {t} in that kind of question.", [t])


def a_player(p):
    return isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= 2 * 10**9 and p in S.names.by


# Every key that can hold a player or a team. check() takes its rules from here, so a new one has to be added here to be let through.
SUBJECTS = {"players": lambda v: isinstance(v, list) and len(v) <= 6 and all(map(a_player, v)), "team": lambda v: v in TEAM, "opp": lambda v: isinstance(v, list) and v and all(x in TEAM for x in v), "wi": a_player, "wo": a_player, "rankof": a_player, "mates": a_player}


def names_subject(q):
    """A checked query that names a player or a team anywhere. A whole conference as opponent names nobody."""
    return any(q.get(k) and not (k == "opp" and set(q[k]) in (set(EAST), set(WEST))) for k in SUBJECTS)


def check(q):
    """Only known keys with sane values get through; everything here ends up in SQL."""
    if not isinstance(q, dict) or q.get("kind") not in KINDS:
        raise Unsure("That link isn’t a question I know how to answer.")
    out = {"kind": q["kind"]}
    if q["kind"] == "about" and q.get("what") in {*ABOUT, *DATED}:
        P = q.get("players")
        if q["what"] == "conf" and not P and q.get("team") in TEAM:
            return {"kind": "about", "players": [], "metrics": [], "conds": [], "what": "conf", "team": q["team"], **({"seasons": q["seasons"]} if isinstance(q.get("seasons"), list) and len(q["seasons"]) == 2 and all(type(y) is int for y in q["seasons"]) else {})}
        if not isinstance(P, list) or len(P) != 1 or type(P[0]) is not int or P[0] not in S.names.by:
            raise Unsure("That link isn’t a question I know how to answer.")
        return {"kind": "about", "players": P, "metrics": [], "conds": [], "what": q["what"]}
    num = lambda v, a, b: isinstance(v, (int, float)) and not isinstance(v, bool) and a <= v <= b
    i = lambda v, a, b: isinstance(v, int) and num(v, a, b)
    pair = lambda v, a, b: isinstance(v, list) and len(v) == 2 and all(i(x, a, b) for x in v)

    def cond(c):
        if not isinstance(c, dict) or not isinstance(c.get("k"), str) or c["k"] not in {*LINE, "win", *STAT}:
            return False
        v = c.get("v")
        return c.get("op") in (">=", ">", "<", "<=", "=") and (
            num(v, -100, 100000) or isinstance(v, str) and c["k"] in LIN and v in LIN
        )

    def game_conds(items, *, nested=False):
        if not isinstance(items, list) or len(items) > 8:
            raise Unsure("I couldn’t read those game conditions.")
        checked = []
        for c in items:
            if not nested and isinstance(c, dict) and c.get("k") == "any":
                checked.append({"k": "any", "op": "=", "v": 1, "alts": alts(c.get("alts"), allow_conds=True)})
            elif cond(c) and c["k"] in {*LINE, "win"}:
                checked.append(c)
            else:
                raise Unsure("I couldn’t read that game condition.")
        return checked

    def alts(v, *, allow_conds=False):
        """The parts of an "or" or an "except", each checked like a small query of its own."""
        if not isinstance(v, list) or not 1 <= len(v) <= 8 or not all(isinstance(a, dict) and a for a in v):
            raise Unsure("I couldn’t read that “or”.", ["either or"])
        allowed = {*F.KEYS, *F.OTHER} - {"any", "not"}
        if allow_conds:
            allowed.add("conds")
        out = []
        for a in v:
            if odd := [k for k in a if k not in allowed]:
                raise Unsure(f"I can’t use {SETTING.get(odd[0], 'that')} as one side of an “or” or “except”.", [SETTING.get(odd[0], str(odd[0])[:30])])
            z = {k: F.clean(k, x, S.known) if k in F.KEYS else x for k, x in a.items() if k != "conds" and x not in (None, [])}
            if not all(k in F.KEYS or k in ("home", "win", "start", "xmas") and x in (0, 1) or k == "opp" and x in ("east", "west") or k in rules and rules[k](x) for k, x in z.items()):
                raise Unsure("I couldn’t read that “or”.", ["either or"])
            if allow_conds:
                z["conds"] = game_conds(a.get("conds", []), nested=True)
            out.append(z)
        return out
    rules = {**SUBJECTS, "metrics": lambda v: isinstance(v, list) and len(v) <= 8 and all(k in STAT or q["kind"] == "onoff" and k in RATING for k in v), "having": lambda v: isinstance(v, list) and len(v) <= 6 and all(isinstance(c, dict) and (c.get("k") in TEAM_RANK or c.get("k") in TEAM_BOX) and c.get("op") in CMP and set(c) <= {"k", "op", "v", "home", "vs", "than"} and c.get("home", 0) in (0, 1) and c.get("vs", 0) in (0, 1) and (c["than"] in ({"home": 0}, {"home": 1}) if "than" in c else num(c.get("v"), -100, 100000)) for c in v) if q["kind"] == "teams" else isinstance(v, list) and len(v) <= 6 and all(map(cond, v)) and all(c.get("sum", 1) == 1 and (not c.get("sum") or c["k"] in LIN) for c in v),
             "quals": lambda v: isinstance(v, list) and len(v) <= 4 and all(isinstance(c, dict) and c.get("k") in {"gp", "min", "att", "made", *LIN} and num(c.get("v"), 0, 100000) and c.get("per", 0) in (0, 1) for c in v),
             "each": lambda v: isinstance(v, list) and len(v) == len(q.get("players") or []) and all(isinstance(e, dict) and len(e) == 1 and next(iter(e)) in ("seasons", "nth", "age", "dates") and rules[next(iter(e))](next(iter(e.values()))) for e in v),
             "part": lambda v: isinstance(v, list) and len(v) == 2 and v[0] in ("before", "after", "since") and v[1] in ("asb", "xmas"), "lead": lambda v: isinstance(v, list) and len(v) == 3 and v[0] in ("trail", "ahead") and i(v[1], 1, 70) and i(v[2], 0, 3), "show": lambda v: v in ("opp", "dates"), "whats": lambda v: isinstance(v, list) and 1 <= len(v) <= 8 and all(isinstance(x, str) and x in HONORS and x != "awards" for x in v),
             "seasons": lambda v: pair(v, 1900, 2100), "nth": lambda v: pair(v, 1, 30), "age": lambda v: pair(v, 0, 99), "dates": lambda v: isinstance(v, list) and len(v) == 2 and all(x is None or re.fullmatch(r"\d{4}-\d\d-\d\d", str(x)) for x in v), "months": lambda v: isinstance(v, list) and v and all(i(x, 1, 12) for x in v),
             "to": lambda v: i(v, 1, 100000), "past": lambda v: v in S.names.by, "ty": lambda v: v in (2, 3, 23), "rnd": lambda v: v in (1, 2, 3, 4), "gn": lambda v: i(v, 1, 7), "left": lambda v: i(v, 1, 6), "pos": lambda v: i(v, 1, 100), "asof": lambda v: isinstance(v, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", v), "margin": lambda v: pair(v, 0, 300), "mins": lambda v: pair(v, 0, 99), "rest": lambda v: pair(v, 0, 99),
             "first": lambda v: i(v, 1, 2500), "last": lambda v: i(v, 1, 2500), "limit": lambda v: i(v, 1, 100), "qs": lambda v: isinstance(v, list) and v and all(x in (1, 2, 3, 4, 5) for x in v), "unit": lambda v: v in ("quarter", "half"), "garb": lambda v: v in (0, 1, 2), "basis": lambda v: v in ("game", "36", "100"), "agg": lambda v: v in ("avg", "total"),
             "score": lambda v: isinstance(v, list) and len(v) == 2 and all(i(x, -99, 99) for x in v) and v[0] <= v[1],
             "rank": lambda v: v in TEAM_RANK or v in TEAM_BOX, "side": lambda v: v in (("on", "off", "both") if q["kind"] == "onoff" else ("east", "west")), "by": lambda v: v in ("season", "month", "opp", "home", "win", "quarter", *SPLIT), "exc": lambda v: isinstance(v, list) and 0 < len(v) <= 6 and all(map(a_player, v)), "group": lambda v: v in GROUP, "order": lambda v: v in ("first", "last", *ODDEST), "smetric": lambda v: v in ("pct", "att", "pts", None), "per": lambda v: v == "season", "assumed": lambda v: isinstance(v, list) and all(x in ("seasons", "ty") for x in v), "pair": lambda v: i(v, 0, 100),
             "date": lambda v: isinstance(v, str) and re.fullmatch(r"(19|20)\d\d-(0[1-9]|1[0-2])-([0-2]\d|3[01])", v), "what": lambda v: v in (("scores", "next", "last", "game", "schedule") if q["kind"] == "live" else (*ABOUT, *HONORS)), "min": lambda v: i(v, 1, 50), "run": lambda v: i(v, 2, 20), "also": lambda v: v in HONORS and v != "awards",
             "shot": lambda v: isinstance(v, dict) and v and all(k in ("kind", "x", "corner", "three", "ast", "lo", "hi", "paint", "far") for k in v) and v.get("kind", "step") in SHOTNAME and v.get("x", "oop") == "oop" and all(i(v.get(k, 0), 0, 99) for k in ("corner", "three", "ast", "lo", "hi", "paint", "far"))}
    flags = {"career", "home", "win", "start", "clutch", "inj", "pull", "blow", "xmas", "cnt", "low", "now", "pre", "bare", "guess", "one", "most", "list", "fewest", "vs", "sweep", "whole"}
    if any(k in q and not isinstance(q[k], list) for k in ("any", "not", "conds")):
        raise Unsure("I couldn’t read those game conditions.")
    if any(a.get("conds") for a in q.get("any") or [] if isinstance(a, dict)):  # an "or" about what he did in the game is a condition like any other
        q = {**q, "conds": [*q.get("conds", []), {"k": "any", "op": "=", "v": 1, "alts": q["any"]}]}
        q.pop("any")
    if any(a.get("conds") for a in q.get("not") or [] if isinstance(a, dict)):
        raise Unsure("I can leave out seasons, teams, days and players’ details, but not games by what a player did in them. Ask for the opposite, such as “fewer than 5 turnovers”.", ["except"])
    for k, v in q.items():
        if k in ("any", "not"):
            if v:
                out[k] = alts(v)
        elif k == "conds":
            out[k] = [c for c in game_conds(v) if (c["k"], c["op"], c["v"]) != ("min", ">=", 0)]  # 0 or more minutes is every game
        elif k in F.KEYS:
            out[k] = F.clean(k, v, S.known)
        elif k in rules and rules[k](v):
            out[k] = v
        elif k in flags and (v in (0, 1) or k == "bare" and i(v, 1900, 2100) or k == "guess" and v == "last"):
            out[k] = v
        elif k not in ("kind", "text", "_key"):
            raise Unsure("That link has a setting I don’t understand.", [str(k)[:30]])
    for k in ("inj", "pull", "blow"):
        if not out.get(k):
            out.pop(k, None)
    if out.get("garb") == 0:
        out.pop("garb")
    for k in ("players", "metrics", "conds"):
        out.setdefault(k, [])
    if out["kind"] == "live" and not (out.get("what") == "scores" and out.get("date") or out.get("team")):
        raise Unsure("Which team or day?")
    if out["kind"] == "tally" and not (out["players"] and out.get("whats")) or out["kind"] in ("stat", "count", "missed") and not out["players"] or out["kind"] == "missed" and len(out["players"]) > 1 or out["kind"] in ("compare", "h2h") and len(out["players"]) < 2 or out["kind"] == "team" and not out.get("team") or out["kind"] == "teams" and not out.get("rank"):
        raise Unsure("That question is missing a player or team.")
    if out["kind"] in ("count",) and not out["conds"] or out.get("cnt") and not out["conds"]:
        out["kind"] = "stat" if out["kind"] == "count" else out["kind"]
        out.pop("cnt", None)
    return out


# ---------- chips and wording of the question ----------
def drop(q, *ks, **new):
    return {k: v for k, v in q.items() if k not in ks and k != "assumed"} | new


def honor_title(q):
    w = q.get("what", "ring")
    w = HONORS[w][2] if w in HONORS else {"dob": "age", "awards": "honors", **DATED}.get(w, w)
    who = nm(q["players"][0]) + ": " if q["players"] else club(q, q["team"]) + ": " if q.get("team") else f"{nm(q['mates'])}’s teammates: " if q.get("mates") else ""
    w += (f" won along with {honors.one(q['also'])} in the same season" if q.get("also") else "") + (f", {q['run']} or more seasons in a row" if q.get("run") else "")
    return f"{who}{('longest run of ' if q.get('run') else 'most ') if q.get('most') else ''}{w}{f', {q["min"]} or more' if q.get('min') else ''}{honors.span(q)}"


def honor_chips(q, opt):
    """Chips for awards, details and championships."""
    P, w, out, cur = q["players"], q.get("what", "ring"), [], espn.current_season()
    but = lambda *ks, **new: {k: v for k, v in q.items() if k not in ks} | new
    if P:
        out.append({"k": "player", "t": nm(P[0]), "o": [], "find": {"q": q, "i": 0}})
    main = ("ring", "mvp", "fmvp", "dpoy", "roy", "smoy", "allstar", "allnba", "alldef", "scoring")
    cap = lambda s: s[0].upper() + s[1:]
    if q["kind"] == "titles":
        out.append({"k": "metric", "t": "Championships", "o": [opt("Players with the most", {"kind": "honor", "what": "ring", "most": 1})]})
    else:
        o = [opt(cap(HONORS[k][2]), but("what", what=k)) for k in main if k != w]
        if P:
            o += [opt(v, {"kind": "about", "players": P, "what": k}) for k, v in (("awards", "All honors"), ("height", "Height"), ("dob", "Age"), ("draft", "Draft"), ("number", "Jersey numbers"), ("position", "Positions"), ("college", "College")) if k != w] + [opt("His stats", {"kind": "stat", "players": P})]
        out.append({"k": "metric", "t": cap(HONORS[w][2]) if w in HONORS else {"dob": "Age", "awards": "All honors"}.get(w, cap(DATED.get(w, w))), "o": o})
    if w in HONORS or w == "awards":
        if q.get("mates"):
            out.append({"k": "player", "t": f"{nm(q['mates'])}’s teammates", "o": [opt("Him instead", {**but("mates", "most", "min", "list"), "kind": "about", "players": [q["mates"]]})], "rm": but("mates")})
        if q.get("team"):
            out.append({"k": "team", "t": TEAM[q["team"]], "o": [], "rm": but("team")})
        if q.get("seasons"):
            a, b = q["seasons"]
            out.append({"k": "seasons", "t": season_label(a) if a == b else f"{season_label(a)} to {season_label(b)}", "o": [opt(season_label(y), but("seasons", seasons=[y, y])) for y in range(cur - 1, cur - 12, -1)], "rm": but("seasons")})
        if q["kind"] != "about" and not q.get("mates") and not q.get("team"):
            out.append({"k": "most", "t": "Who has the most" if q.get("most") else "By season", "o": [opt("By season", but("most", "min", "limit", "pos", **({"list": 1} if q["kind"] == "honor" else {}))) if q.get("most") else opt("Who has the most", but("list", most=1))]})
        if q.get("min"):
            out.append({"k": "min", "t": f"{q['min']} or more", "o": [opt(f"{n} or more", but("min", min=n)) for n in (2, 3, 4, 5) if n != q["min"]], "rm": but("min")})
    return out


LIVE = {"scores": "NBA games", "next": "next game", "last": "last game", "game": "game", "schedule": "schedule"}


def title(q):
    """The query as a short plain question, for suggestions and page titles."""
    P = q["players"]
    if q["kind"] == "live":
        return (TEAM[q["team"]] + " " if q.get("team") else "") + LIVE[q["what"]] + (f", {day(q['date'])}" if q.get("date") else "")
    if q["kind"] in ("about", "honor", "titles"):
        return honor_title(q)
    if q["kind"] == "reach":
        return f"{nm(q['players'][0]) if q['players'] else 'Fewest games' if q.get('fewest') else 'First player'} to {'pass ' + nm(q['past']) + ' in' if q.get('past') else 'reach ' + comma(q['to'])} {STAT[q['metrics'][0]][0]}, {'season' if q.get('per') else 'career'} total{honors.span(q)}, {'playoffs' if q['ty'] == 3 else 'regular season'}"
    if q["kind"] == "missed":
        return f"{nm(P[0])}: games missed{honors.span(q) if q.get('seasons') else ' in his career'}, { {2: 'regular season', 3: 'playoffs', 23: 'regular season and playoffs'}[q.get('ty', 2)]}"
    if q["kind"] == "series":
        return " ".join(filter(None, [" vs. ".join(map(nm, P)) + ":" if P else "", TEAM[q["team"]] if q.get("team") else "", honors.series_words(q), "against the " + andlist(TEAM[t] for t in q["opp"]) if q.get("opp") else "", honors.span(q).strip()]))
    if q["kind"] == "tally":
        return f"{' vs. '.join(map(nm, P))}: {andlist(HONORS[k][2] for k in q['whats'])}{honors.span(q)}"
    what = conds_text(q["conds"]) if q.get("conds") else ""
    sc = scope_text(q, P[0] if len(P) == 1 else None)
    if q["kind"] == "onoff":
        return f"{nm(P[0])}: team {andlist(RATE_NAME[k] for k in q['metrics'] or ['net'])} with him {'off' if q.get('side') == 'off' else 'on'} the floor, {sc}"
    ks = ", ".join(called(q, k) for k in q.get("metrics", [])) or "stats"
    if q.get("shot"):
        ks = shot_label(q["shot"])
    who = " vs. ".join(map(nm, P))
    unit = f" {BASIS[q['basis']]}" if q.get("basis", "game") != "game" else ""
    kind = q["kind"]
    if q.get("order") in ODDEST:
        return f"{q['order'].capitalize()} player to have a game{' with ' + what if what else ''}, {sc}".strip(", ")
    if q.get("group"):
        return f"{('Games with ' + what) if q.get('cnt') else ks[0].upper() + ks[1:] + unit} by {GROUP[q['group']][0]}, {sc}".strip(", ")
    t = {"stat": f"{who}: {ks}{unit}" + (f" with {what}" if what else ""), "count": f"{who}: { {'opp': 'teams he had', 'dates': 'dates of'}.get(q.get('show'), 'how many')} games with {what}", "find": f"{who or 'Anyone'}: {q.get('order', 'last')} game" + (f" with {what}" if what else ""), "best": f"{who or 'NBA'}: {'fewest' if q.get('low') else 'most'} {ks} in a {q.get('unit', 'game')}",
         "streak": f"{who or 'NBA'}: {'current' if q.get('now') else 'longest'} streak of games with {what}", "leaders": f"{who + ': best seasons for' if who else 'Where ' + nm(q['rankof']) + ' ranks in' if q.get('rankof') else 'Leaders:'} {('games with ' + what) if q.get('cnt') else ks}{unit}", "compare": f"{who}: {('games with ' + what) if q.get('cnt') else ks}{unit}", "h2h": f"{who}: games against each other", "team": f"{TEAM.get(q.get('team'), 'Team')}: {'opponents’ ' if q.get('vs') else ''}{ks}", "teams": f"Teams {'with ' + andlist((having_text(h, q.get('agg') == 'total') for h in q['having'])) if q.get('having') else 'by ' + (team_called(q['rank'], q.get('vs')).replace(' per game', '' if q.get('agg') == 'total' or q.get('one') else ' per game') if q.get('rank') else 'record')}"}[kind]
    return re.sub(r"\s+", " ", f"{t}, {sc}".strip(", "))


def shot_label(sh):
    b = [SHOTNAME.get(sh.get("kind"), ""), "corner" if sh.get("corner") else "", "threes" if sh.get("three") else "twos" if sh.get("three") == 0 else "shots", "in the paint" if sh.get("paint") else "", f"{sh['lo']}+ feet" if "lo" in sh and "hi" not in sh else f"{sh.get('lo', 0)}–{sh['hi']} feet" if "hi" in sh else "", {1: "assisted", 0: "unassisted"}.get(sh.get("ast"), "")]
    return ("Longest " if sh.get("far") else "") + " ".join(x for x in b if x)


def works(q):
    """Whether a ready-made edit is a question this can answer, so no chip leads to a refusal."""
    try:
        offer(q)
        return True
    except Unsure:
        return False


def chips(q, alt):
    """The chips, without any edit that would be refused."""
    out = all_chips(q, alt)
    for c in out:
        c["o"] = [o for o in c["o"] if works(o["q"])]
        if "rm" in c and not works(c["rm"]):
            del c["rm"]
    return [c for c in out if c["o"] or c["k"] != "add"]


def all_chips(q, alt):
    """How the question was read. Each chip carries ready-made edits as whole new queries."""
    cur, P, out = espn.current_season(), q["players"], []
    opt = lambda label, new: {"t": label, "q": new}
    if q["kind"] in ("about", "honor", "titles"):
        return honor_chips(q, opt)
    if q["kind"] == "tally":
        less = lambda key, z: {**q, key: [v for v in q[key] if v != z]}
        rm = lambda key, z: {"rm": less(key, z)} if len(q[key]) > 1 else {}
        return [*({"k": "player", "t": nm(p), "o": [opt(S.names.label(o), {**q, "players": [o if z == p else z for z in P]}) for o in alt.get(p, [])], **rm("players", p)} for p in P),
                *({"k": "metric", "t": HONORS[w][2][0].upper() + HONORS[w][2][1:], "o": [], **rm("whats", w)} for w in q["whats"]),
                {"k": "add", "t": "Add an award", "o": [opt(HONORS[w][2][0].upper() + HONORS[w][2][1:], {**q, "whats": [*q["whats"], w]}) for w in ("ring", "mvp", "fmvp", "dpoy", "allstar", "allnba", "alldef", "scoring") if w not in q["whats"]]},
                *([{"k": "seasons", "t": honors.span(q).strip().capitalize(), "o": [], "rm": {z: v for z, v in q.items() if z != "seasons"}}] if q.get("seasons") else [])]
    if q["kind"] == "reach":
        return [{"k": "kind", "t": title(q), "o": []}]
    if q["kind"] == "series":
        return [{"k": k, "t": t, "o": [], **({"rm": {z: v for z, v in q.items() if z != k}} if k != "kind" else {})} for k, t in (("kind", "Playoff series"), ("team", TEAM.get(q.get("team"))), ("opp", "Against the " + ", ".join(TEAM[t] for t in q.get("opp", []))), ("seasons", honors.span(q).strip().capitalize()), ("rnd", honors.ROUND.get(q.get("rnd"))), ("win", {1: "Won", 0: "Lost"}.get(q.get("win"))), ("gn", f"{q.get('gn')} games"), ("sweep", "Sweeps")) if k == "kind" or q.get(k) is not None]
    if q["kind"] == "live":
        d = datetime.date.fromisoformat(q["date"]) if q.get("date") else None
        near = [opt(day((d + datetime.timedelta(z)).isoformat()), {**q, "date": (d + datetime.timedelta(z)).isoformat()}) for z in (-1, 1)] if d else []
        t = [{"k": "team", "t": TEAM[q["team"]], "o": [opt(v, {**{k: x for k, x in q.items() if k not in ("date", "limit")}, "what": w}) for w, v in (("last", "Last game"), ("next", "Next game"), ("schedule", "Schedule")) if w != q["what"]]}] if q.get("team") else []
        return [*t, {"k": "dates", "t": day(q["date"]) if d else LIVE[q["what"]].capitalize(), "o": near}]

    def chip(key, label, opts, rm=None, guess=False, num=None):
        out.append({"k": key, "t": label, "o": opts, **({"rm": rm} if rm else {}), **({"guess": 1} if guess else {}), **({"num": num} if num else {})})
    KN = {"missed": "Games missed", "stat": "Averages and totals", "count": "How many games", "find": "Finding a game", "best": "Best single game", "streak": "Streak", "leaders": "Best season" if P else "Ranking", "compare": "Comparison", "h2h": "Games against each other", "team": "Team results", "teams": "Every team", "onoff": "On and off the floor"}
    ko = []
    if len(P) == 1:
        base = drop(q, "order", "now", "limit", "low", "unit", "smetric", "cnt", "agg", "per")
        lin = [k for k in q["metrics"] if k in LINE][:1] or ["pts"]
        only = lambda z: {a: b for a, b in z.items() if a in (SHOTS_USE.get(z["kind"], {}) if z.get("shot") else USES[z["kind"]])}
        ko = [opt(KN[k], only({**base, "kind": k, **e})) for k, e in (("stat", {}), ("count", {}), ("find", {"order": "last"}), ("streak", {}), ("best", {"metrics": lin})) if k != q["kind"] and (q["conds"] or k in ("stat", "best"))]
    elif len(P) == 2:
        ko = [opt("Their games against each other" if q["kind"] == "compare" else "Compare all their games", {**drop(q, "h2h", "ty" if q["kind"] == "h2h" else "", "first", "last", "cnt"), "kind": "h2h" if q["kind"] == "compare" else "compare", "conds": []})]
    chip("kind", KN[q["kind"]], ko)
    for i, p in enumerate(P):
        sw = lambda n: {**drop(q), "players": [n if j == i else z for j, z in enumerate(P)]}
        rest = [z for j, z in enumerate(P) if j != i]
        rm = {**drop(q, "h2h"), "players": rest, "kind": "stat" if len(rest) == 1 else q["kind"]} if len(P) > 1 else None
        if rm and rm.get("each"):  # the one who stays keeps his own season
            left = [z for j, z in enumerate(rm.pop("each")) if j != i]
            rm |= left[0] if len(rest) == 1 else {"each": left}
        out.append({"k": "player", "t": nm(p), "o": [opt(S.names.label(o), sw(o)) for o in alt.get(p, [])], "find": {"q": drop(q), "i": i}, **({"rm": rm} if rm else {})})
    if q.get("rankof"):
        out.append({"k": "player", "t": nm(q["rankof"]), "o": [], "rm": drop(q, "rankof")})
    if q.get("shot"):
        chip("shot", shot_label(q["shot"]), [opt("Made", drop(q, "smetric")), opt("Points", drop(q, smetric="pts")), opt("Percentage", drop(q, smetric="pct")), opt("Attempts", drop(q, smetric="att"))], {**drop(q, "shot", "smetric"), "metrics": q["metrics"] or ["fgp"]} if P else None)
    elif q["kind"] == "onoff":
        k = (q["metrics"] or ["net"])[0]
        chip("metric", RATE_NAME[k].capitalize(), [opt(v.capitalize(), {**drop(q), "metrics": [z]}) for z, v in RATE_NAME.items() if z != k])
    elif q["kind"] not in ("count", "find", "streak", "h2h", "team", "teams", "missed") and not q.get("cnt"):
        common = ["pts", "reb", "ast", "stl", "blk", "tov", "f3", "fgp", "f3p", "ftp", "ts", "gmsc", *([] if q["kind"] == "best" else ["usg", "bpm", "per", "on"])]
        for k in q["metrics"] or [None]:
            swap = lambda n: {**drop(q), "metrics": [n if z == k else z for z in q["metrics"]] or [n]}
            chip("metric", called(q, k)[0].upper() + called(q, k)[1:] if k else "Main stats", [opt(STAT[n][0][0].upper() + STAT[n][0][1:], swap(n)) for n in common if n not in q["metrics"]], {**drop(q), "metrics": [z for z in q["metrics"] if z != k]} if len(q["metrics"]) > 1 else None)
    if q.get("rank"):
        chip("metric", TEAM_RANK.get(q["rank"]) or ("Opponents’ " if q.get("vs") else "") + STAT[q["rank"]][0], [opt(v, drop(q, "low", "vs", rank=k, **({"low": 1} if k in ("allow", "drt") else {}))) for k, v in TEAM_RANK.items() if k != q["rank"]])
        if not (q.get("team") and not q.get("one") and q["rank"] in ("drt", "allow")):  # there the best always comes first
            chip("low", ("Fewest first" if q["rank"] in ("pts", "allow", "w", "l") else "Lowest first" if q["rank"] in RATED else "Worst first") if q.get("low") else ("Most first" if q["rank"] in ("pts", "allow", "w", "l") else "Highest first" if q["rank"] in RATED else "Best first"), [opt("The other way around", drop(q, "low", **({} if q.get("low") else {"low": 1})))])
        if q.get("side"):
            chip("side", q["side"].title(), [opt("East" if q["side"] == "west" else "West", drop(q, side="east" if q["side"] == "west" else "west"))], drop(q, "side"))
    for i, c in enumerate(q["conds"]):
        rest = [z for j, z in enumerate(q["conds"]) if j != i]
        o = []
        if c["k"] in LIN and c["v"] and not isinstance(c["v"], str):
            for d in (-10, -5, 5, 10) if c["v"] >= 20 else (-2, -1, 1, 2):
                if c["v"] + d > 0:
                    o.append(opt(cond_text({**c, "v": c["v"] + d}), {**drop(q), "conds": [{**c, "v": c["v"] + d} if j == i else z for j, z in enumerate(q["conds"])]}))
            for op in (">=", "=", "<"):
                if op != c["op"] and not (op == ">=" and c["op"] == ">"):
                    o.append(opt(cond_text({**c, "op": op}), {**drop(q), "conds": [{**c, "op": op} if j == i else z for j, z in enumerate(q["conds"])]}))
            if q.get("pair") == c["v"] and c["k"] == "reb":
                o.insert(0, opt(f"{c['v']}+ assists instead", {**drop(q, "pair"), "conds": [*rest, {**c, "k": "ast"}]}))
        elif c["k"] == "dbl":
            o = [opt(cond_text({**c, "v": v}), {**drop(q), "conds": [{**c, "v": v} if j == i else z for j, z in enumerate(q["conds"])]}) for v in (2, 3, 4) if v != c["v"]]
        t = cond_text(c)
        chip("cond", t[0].upper() + t[1:], o, {**drop(q), "conds": rest} if rest or q["kind"] in ("stat", "compare", "find") and not q.get("cnt") else None,
             num={"v": c["v"], "path": ["conds", i, "v"], "q": drop(q), "unit": STAT[c["k"]][0]} if c["k"] in LIN and isinstance(c["v"], int) and c["v"] > 0 else None)
    for c in q.get("having", []):
        chip("having", having_text(c, q.get("agg") == "total") if q["kind"] == "teams" else f"{cond_text(c)} {'in all' if c.get('sum') else 'on average'}", [], drop(q, "having", having=[z for z in q["having"] if z is not c]) if len(q["having"]) > 1 else drop(q, "having"))
    for c in q.get("quals", []):
        chip("quals", f"Minimum {c['v']} {'attempts' if c['k'] == 'att' else 'games' if c['k'] == 'gp' else 'makes' if c['k'] == 'made' else STAT[c['k']][0]}{' a game' if c.get('per') else ''}", [opt(f"Minimum {v}", {**drop(q), "quals": [{**z, "v": v} if z is c else z for z in q["quals"]]}) for v in sorted({max(1, c["v"] // 2), c["v"] + 1, c["v"] * 2}) if v != c["v"]], drop(q, "quals"))
    time_ = ("asof", "each", "seasons", "nth", "dates", "first", "last", "career", "age", "bare")
    when = [opt("This season", drop(q, *time_, seasons=[cur, cur])), opt("Last season", drop(q, *time_, seasons=[cur - 1, cur - 1])), opt("Since 2008-09", drop(q, *time_, seasons=[data.SOLID, cur])) if q["kind"] == "teams" and (q.get("lead") or q.get("garb")) else opt("Career" if P else "All seasons", drop(q, *time_, career=1)), *(opt(season_label(y), drop(q, *time_, seasons=[y, y])) for y in range(cur - 2, cur - 12, -1) if not P or all(S.names.by[p]["a"] <= y <= S.names.by[p]["z"] for p in P))]
    if P:
        when += [opt("Last 10 games", drop(q, *time_, last=10)), opt("Rookie season" if len(P) == 1 else "Rookie seasons", drop(q, *time_, nth=[1, 1])), opt("First 100 games", drop(q, *time_, first=100))]
    if q.get("bare"):
        y = q["bare"]
        when = [opt(f"{season_label(y + 1)} season", drop(q, *time_, seasons=[y + 1, y + 1])), opt(f"Calendar year {y}", drop(q, *time_, dates=[f"{y}-01-01", f"{y}-12-31"]))] + when
    tyo = [opt(t, drop(q, "ty", "rnd", "gn", ty=v)) for v, t in ((2, "Regular season"), (3, "Playoffs"), (23, "Both together")) if v != q["ty"]]
    for k, label, _ in parts(q, P[0] if len(P) == 1 else None):
        if not k:
            continue
        g = k in ("seasons", "career") and "seasons" in q.get("assumed", []) or k == "ty" and "ty" in q.get("assumed", [])
        if k in ("seasons", "career", "nth", "dates", "age", "first", "last"):
            both = any(z in q and z != k and (z, k) != ("each", "seasons") for z in ("each", "seasons", "dates", "nth", "age", "first", "last"))
            chip(k, label, [o for o in when if o["q"].get(k) != q.get(k) or k in ("career",) and not o["q"].get("career")], drop(q, k, *(("each",) if k == "seasons" else ()), "bare", "guess", **({} if both else {"career": 1})) if k != "career" else None, g or k == q.get("guess"), {"v": q[k], "k": k, "q": drop(q, "guess")} if k in ("first", "last") else None)
        elif k == "lead" and not q["lead"][2]:
            chip(k, label, [opt(f"By {v}+", drop(q, lead=[q["lead"][0], v, 0])) for v in (5, 10, 15, 20) if v != q["lead"][1]], drop(q, k))
        elif k == "ty":
            chip(k, label, tyo, None, g)
        else:
            flip = {"home": ("Away" if q.get("home") else "Home", "home"), "win": ("Losses" if q.get("win") else "Wins", "win"), "start": ("Off the bench" if q.get("start") else "As a starter", "start")}.get(k)
            chip(k, label, [opt(flip[0], drop(q, **{flip[1]: 1 - q[flip[1]]}))] if flip else [opt(t, drop(q, **{k: v})) for t, v in F.choices(q, k)] if k in F.KEYS else [], drop(q, k, *(["pre"] if k == "win" else [])))
            if k in ("num", *F.NAMED):  # typed in, several with commas
                out[-1]["text"] = {"k": k, "q": drop(q), "v": ", ".join(q[k][:6]), "name": F.NAME[k]}
    if q.get("group"):
        chip("group", "By " + GROUP[q["group"]][0], [opt("By player", drop(q, "group")), *(opt("By " + v[0], drop(q, group=z)) for z, v in GROUP.items() if z != q["group"])])
    if q.get("by"):
        chip("by", {"num": "By number", "pos": "By position", "dow": "By weekday", "season": "By season", "month": "By month", "opp": "By opponent", "home": "Home vs. away", "win": "Wins vs. losses", "quarter": "By quarter"}[q["by"]], [], drop(q, "by"))
    if q["kind"] in ("stat", "compare", "leaders") and not q.get("shot") and not q.get("cnt") and any(STAT[k][2] == "avg" or k in ("ws", "vorp") for k in q["metrics"] or ["pts"]):
        now = "total" if q.get("agg") == "total" else q.get("basis", "game")
        rate = {"ws": "Per 48 minutes", "vorp": "Per 82 games"}.get((q["metrics"] or [""])[0]) if set(q["metrics"]) <= {"ws", "vorp"} and q["metrics"] else None
        if rate:  # these two have a rate of their own
            rate = rate if len(q["metrics"]) == 1 else "As a rate"
            chip("basis", "Total" if now == "total" else rate, [opt(rate, drop(q, "agg", "basis")) if now == "total" else opt("Total", drop(q, "agg", "basis", agg="total"))])
        else:
            chip("basis", {"total": "Total"}.get(now) or BASIS[now][0].upper() + BASIS[now][1:], [opt(t, drop(q, "agg", "basis", **e)) for v, t, e in (("game", "Per game", {}), ("36", "Per 36 minutes", {"basis": "36"}), ("100", "Per 100 possessions", {"basis": "100"}), ("total", "Total", {"agg": "total"})) if v != now])
    add = []
    if q["kind"] not in ("h2h", "onoff"):
        for k, t, v in (("home", "Home", 1), ("home", "Away", 0), ("win", "Wins", 1), ("win", "Losses", 0), ("garb", "No garbage time", 1), ("inj", "No injury exits", 1), ("clutch", "Clutch", 1), ("qs", "Fourth quarter", [4]), ("start", "As a starter", 1), ("mins", "30+ minutes", [30, 99]), ("margin", "Close games", [0, 5]), ("rest", "Back-to-backs", [0, 0])):
            if k in q or q["kind"] in ("team", "teams") and k not in ("home", "win", "margin") or k == "inj" and not P or k in ("garb", "clutch", "qs") and any(z in q for z in ("garb", "clutch", "qs")):
                continue
            add.append(opt(t, drop(q, **{k: v})))
        for k, t, v in (("dow", "Weekends", [6, 7]), ("dow", "Sundays", [7]), ("posn", "Guards", ["guard"]), ("posn", "Forwards", ["forward"]), ("posn", "Centers", ["center"]), ("ht", "7'0\" or taller", [84, 99]), ("undrafted", "Undrafted", 1), ("ot", "Overtime games", [1, 9]), ("tip", "Afternoon games", ["00:00", "16:59"]), ("hand", "Left-handed", ["Left"]), ("conf", "In the East", ["east"]), ("conf", "In the West", ["west"])):
            if k not in q and k in USES[q["kind"]] and not (P and k in F.PLAYER):
                add.append(opt(t, drop(q, **{k: v})))
        if q["kind"] == "leaders" and not P and not q.get("shot") and not any(q.get(z) for z in ("group", "rankof", "having", "per", "by")):
            add += [opt(f"By {GROUP[z][0]}", drop(q, group=z)) for z in ("num", "posn", "college", "team", "hand", "conf")]
        if q["kind"] == "stat" and not q.get("by") and not q.get("shot"):
            add += [opt(t, drop(q, by=v)) for v, t in (("season", "Split by season"), ("month", "Split by month"), ("opp", "Split by opponent"), ("num", "Split by jersey number"), ("pos", "Split by position"), ("dow", "Split by weekday"))]
    chip("add", "Add a condition", add)
    return out


# ---------- the whole trip ----------
STARTERS = ["flagg 40 point games", "luka vs flagg first 99 games without garbage time per 36", "best 3p% this season min 5 attempts", "luka step back 3s this season", "last triple double by jokic", "mavs scoring leaders", "longest streak of 30 point games by luka", "curry 4th quarter points per game"]
progress = {}


def unsure(e, text, prev, key):
    """Say what went wrong and offer real, answerable questions close to the one asked."""
    sug, seen = [], set()

    def add(label, **kw):
        if label not in seen and len(sug) < 5:
            seen.add(label)
            sug.append({"t": label, **kw})
    for label, v in e.options:  # which player or team
        said = e.words[0]
        if isinstance(v, int):
            full = S.names.by[v]["f"]
            t = re.sub(rf"\b{re.escape(said)}\b", nm(v), data.fold(text)) if said in data.fold(text) else f"{nm(v)} {text}"
            add(label, ask=t, pick={"said": said, "pid": v})
        else:
            add(label, ask=re.sub(r"(?i)\bla\b", v[2:], text))
    def ready(q):
        try:
            add(title(offer(q)), q=check({k: v for k, v in q.items() if k not in FOUND}))
        except Exception:
            pass

    def typed(t):
        p = Parser(S.names)
        try:
            offer(p.parse(t, None))
            add(t, ask=t)
        except Exception:
            pass
    for z in e.near or []:
        ready(z)
    for w in e.words if text and not e.options else []:  # "curry carreer points": a tap away, never assumed
        v = min(((edits(w, v), v[0] != w[0], v) for v in VOCAB if len(v) >= 4), default=(9, 1, "")) if w.isalpha() and len(w) >= 4 and w not in ENGLISH else (9, 1, "")
        if v[0] <= (1 if len(w) < 6 else 2) and w in text.lower():
            typed(re.sub(rf"(?i)\b{re.escape(w)}\b", v[2], text))
    if not e.options and e.words and text and not e.near:
        t = data.fold(text.replace("%", " pct "))
        for w in e.words:
            t = re.sub(rf"\b(?:per |by |with |in )?{re.escape(w)}s?\b", " ", t)
        try:
            ready(settle(check(Parser(S.names).parse(t, prev)), lambda *_: None))
        except Exception:
            pass
    if not e.options:
        try:
            p = Parser(S.names)
            p.fixed, p.s = [], p.clean(text)
            p.spell()
            p.people()
            for z in p.pl[:1]:
                typed(f"{nm(z)} stats")
                typed(f"{nm(z)} career high")
                typed(f"{nm(z)} last 10 games")
            if len(p.pl) > 1:
                typed(f"{nm(p.pl[0])} vs {nm(p.pl[1])}")
            for z in p.tm[:1]:
                typed(f"{TEAM[z]} scoring leaders")
        except Exception:
            pass
        for z in STARTERS:
            if len(sug) < 3:
                typed(z)
    return {"ok": False, "text": text, "sentence": e.msg, "words": e.words, "suggestions": sug}


def in_parts(text, qs, key):
    """A question about two groups, each computed on its own by the same code: "home and away", "as a King and as a Pacer"."""
    got = [answer(query=q, key=key) for q in qs]
    if bad := next((r for r in got if not r["ok"]), None):
        return {**bad, "text": text}
    tables = [{**t, "title": f"{r['title']}{': ' + t['title'] if t.get('title') else ''}"} for r in got for t in r.get("tables", [])]
    return {"ok": True, "text": text, "sentence": " ".join(r["sentence"] for r in got), "tables": tables, "notes": list(dict.fromkeys(n for r in got for n in r.get("notes") or [])), "value": [r.get("value") for r in got], "title": " / ".join(r["title"] for r in got),
            "query": {"parts": [r["query"] for r in got]}, "followed": False, "chips": [], "fixed": [], **{k: got[0][k] for k in ("asof", "source") if got[0].get(k)}, "ms": sum(r.get("ms") or 0 for r in got)}


def answer(text="", query=None, prev=None, key="", picks=None, rules=False):
    if os.environ.get("ASK_READER") == "model" and query is None and text.strip() and not rules:
        import ask_model
        return ask_model.answer(text, prev, key, picks)
    if isinstance(query, dict) and "parts" in query:
        if not isinstance(query["parts"], list) or not 2 <= len(query["parts"]) <= 4 or any(not isinstance(q, dict) or "parts" in q for q in query["parts"]):
            return {"ok": False, "text": text, "sentence": "That link isn’t a question I know how to answer.", "words": [], "suggestions": []}
        return in_parts(text, query["parts"], key)
    if ask_sports:
        try:
            if ask_route.wants(text, query, prev):
                return ask_sports.answer(text, query, prev, key) if ask_route.OPEN else ask_route.closed(text)
            if query is None:
                text = ask_route.expanded_text(text, prev)
        except Exception:
            import logging
            logging.exception("Other-sports routing or lookup failed")
            return {"ok": False, "text": text, "sentence": "I couldn’t verify that answer. Please try again.", "words": [], "suggestions": []}
    if isinstance(prev, dict) and prev.get("sport"):
        prev = None  # the last question was about another sport, so there is nothing here to follow up on
    t0 = time.time()
    tick = lambda t: progress.__setitem__(key, t) if key else None
    try:
        S.load()
        alt, fixed, followed, skipped = {}, [], False, []
        if query:
            q = check(query)
        else:
            text = text.strip()[:300]
            if not text:
                raise Unsure("Ask a question about any NBA player, team or season.")
            pr = Parser(S.names)
            if prev:
                prev = check(prev)
            raw = pr.parse(text, prev)
            alt, fixed, followed, skipped = pr.alt, pr.fixed, pr.followed, list(dict.fromkeys(pr.skipped))
            q = check(raw)
        q = settled(q, tick)
        run, r = answer_one(q, tick, _key=key, text=text)  # q itself stays as asked, so a follow-up never inherits a range nobody typed
        if r.get("empty") and q["kind"] in ("stat", "count", "leaders") and "seasons" in q.get("assumed", []) and "seasons" in q and not q.get("rankof"):  # nobody said this season: look at all of them before giving up
            wide = (settle({**{k: v for k, v in q.items() if k not in ("seasons", "assumed")}, "career": 1}, tick))
            run2, r2 = answer_one(wide, tick, _key=key, text=text)
            if not r2.get("empty"):
                r2["notes"] = ["There are none this season, so this is his whole career." if q["players"] else f"There are none in {season_label(q['seasons'][0])}, so this covers every season.", *r2["notes"]]
                q, run, r = {**wide, "assumed": [*wide.get("assumed", []), "seasons"]}, run2, r2
        q.update({k: run[k] for k in ("agg",) if k in run})
        few = [f"Only players whose {'first' if q.get('first') else 'last'} {q.get('first') or q.get('last')} games are all from {season_label(run['lo'])} on are counted."] if "reach" in run and run["reach"][0] < run["lo"] else []
        a, z = q.get("seasons") or (0, 9999)
        if q.get("nth") and not q["players"] and a <= 1976 + q["nth"][1] and z >= 1976 + q["nth"][0]:
            few.append("Seasons are counted in the NBA only, so 1976-77 is the first for players who came over from the ABA.")
        r["notes"] = [*few, *run.get("few", []), *left_out(run, tick), *r["notes"], *dict.fromkeys(z for x in (q, *inside(q)) for z in F.notes(x)), *(["Dunks are counted from ESPN’s play-by-play, which misses some before 2012-13."] if any(c["k"] == "dunk" for c in asked(q)) or "dunk" in q["metrics"] else []), *([] if r.get("empty") else thin(run, tick))]
        r["sentence"] = re.sub(r"\s+([,;:)]|\.(?!\d))", r"\1", re.sub(r"\s+", " ", r["sentence"])).strip()
        return {"ok": True, "text": text, **r, "title": title(q), "query": q, "followed": followed, "chips": chips(q, alt), "fixed": [f"Read “{a}” as “{b}”" for a, b in fixed if a != b] + ([f"Ignored: {', '.join(skipped)}"] if skipped else []), "asof": str(S.last_day), "ms": round(1000 * (time.time() - t0))}
    except Unsure as e:
        return {**unsure(e, text, prev, key), "ms": round(1000 * (time.time() - t0))}
    finally:
        progress.pop(key, None)


@router.get("/api/ask")
def api_ask(q: str = "", key: str = ""):
    return guarded(text=q, key=key[:40])


@router.post("/api/ask")
def api_ask_query(body: dict = Body(...)):
    return guarded(text=str(body.get("text") or ""), query=body.get("query"), prev=body.get("prev"), key=str(body.get("key") or "")[:40], picks=body["picks"] if isinstance(body.get("picks"), dict) else None)


@router.get("/api/ask/progress")
def api_progress(key: str):
    return {"text": progress.get(key, "")}


@router.get("/api/ask/players")
def api_players(q: str):
    """Player search that also knows nicknames and everyone since 1946-47."""
    S.load()
    N, f = S.names, data.fold(q)[:40]
    if len(f) < 2:
        return []
    hit = {N.nick[f]: 9e9} if f in N.nick else {}
    for p, x in N.by.items():
        if x["f"].startswith(f) or f" {f}" in x["f"]:
            hit[p] = max(hit.get(p, 0), x["w"])
    return [{"id": p, "name": N.label(p), "years": f"{N.by[p]['a'] - 1}–{N.by[p]['z']}"} for p in sorted(hit, key=hit.get, reverse=True)[:8]]


def guarded(**kw):
    try:
        return answer(**kw)
    except Exception:
        import traceback
        traceback.print_exc()
        return {"ok": False, "text": kw.get("text", ""), "sentence": "Something went wrong working that out. Try wording it another way.", "words": [], "suggestions": [{"t": z, "ask": z} for z in STARTERS[:3]], "ms": 0}


def keep_fresh():
    """New games every 15 minutes, in a separate process so answers stay fast."""
    time.sleep(5)
    while True:
        try:
            subprocess.run([sys.executable, str(Path(__file__).parent / "ask_data.py"), "refresh" if (DIR / "old.parquet").exists() else "build"], timeout=7200)
            f = DIR / "gameinfo.parquet"
            if not f.exists() or time.time() - f.stat().st_mtime > 6 * 3600:  # numbers, positions, arenas and overtime of the newest games
                subprocess.run([sys.executable, str(Path(__file__).parent / "ask_facts.py"), "build"], timeout=7200)
            S.load()
        except Exception as e:
            print("ask refresh failed", repr(e), file=sys.stderr)
        time.sleep(900)


def start():
    if not os.environ.get("ASK_NO_REFRESH"):
        threading.Thread(target=keep_fresh, daemon=True).start()
    threading.Thread(target=lambda: S.ready() and S.load(), daemon=True).start()
