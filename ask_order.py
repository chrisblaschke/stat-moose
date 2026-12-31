"""One request in many wordings and word orders has to get one answer, or a refusal. Nothing here knows a right answer.

uv run python ask_order.py OUT.jsonl   lists every group whose forms disagree and counts the odd ones out."""

import collections
import concurrent.futures as cf
import itertools
import json
import sys

import ask

WHO = ["LeBron James", "Stephen Curry", "Nikola Jokic", "Jayson Tatum", "Kevin Durant"]
WHEN = ["in 2023-24", "last season", "since 2020", "in the 2022 playoffs"]
KIND = ["in the playoffs", "against the Lakers", "at home", "on the road", "in wins", "in losses", "as a starter", "in the clutch", "in the fourth quarter", "in the first half", "without garbage time", "in January", "on back to backs", "in overtime games", "in close games", "against the West"]
PAIR = [("at home", "in wins"), ("on the road", "in losses"), ("against the Lakers", "in the playoffs"), ("in the fourth quarter", "in wins"), ("in the clutch", "at home"), ("without garbage time", "against the West"), ("in January", "on back to backs"), ("as a starter", "in losses")]


def orders(parts):
    """The same settings in every order, up to three of them."""
    return [" ".join(p) for p in itertools.permutations(parts)]


def rate(w, stat, verb, past, end):
    yield from (f"{w} {stat} per game {end}", f"{end}, {w} {stat} per game", f"{w} {end} {stat} per game", f"{stat} per game for {w} {end}", f"{stat} per game by {w} {end}", f"how many {stat} per game did {w} average {end}", f"how many {stat} did {w} average per game {end}",
                f"how many {stat} per game did {w} {verb} {end}", f"{end}, how many {stat} per game did {w} average", f"what was {w}'s average {stat} per game {end}", f"{w}'s {stat} per game {end}", f"how many {stat} per game has {w} averaged {end}", f"how many {stat} per game does {w} average {end}", f"{w} average {stat} {end}")


def total(w, stat, verb, past, end):
    yield from (f"{w} total {stat} {end}", f"total {stat} for {w} {end}", f"{end}, {w} total {stat}", f"how many total {stat} did {w} have {end}", f"how many {stat} did {w} {verb} in total {end}", f"{w} {end} total {stat}", f"{end}, how many {stat} did {w} {verb} in total")


def share(w, stat, end):
    yield from (f"{w} {stat} {end}", f"{end}, {w} {stat}", f"{w} {end} {stat}", f"{stat} for {w} {end}", f"what was {w}'s {stat} {end}", f"{end}, what was {w}'s {stat}", f"{w}'s {stat} {end}", f"what is {w}'s {stat} {end}")


def games(w, n, one, many, verb, past, part, end):
    yield from (f"{w} {n} {one} games {end}", f"{end}, {w} {n} {one} games", f"{w} games with {n} {many} {end}", f"{n} {one} games for {w} {end}", f"how many {n} {one} games did {w} have {end}", f"how many {n} {one} games does {w} have {end}", f"how many {n} {one} games has {w} had {end}", f"how many games did {w} {verb} {n} {many} {end}", f"how many games with {n} {many} did {w} have {end}",
                f"how often did {w} {verb} {n} {many} {end}", f"how many times did {w} {verb} {n} {many} {end}", f"number of games {w} {past} {n} {many} {end}", f"{end}, how many times has {w} {part} {n} {many}", f"games where {w} {past} {n} {many} {end}", f"how many {end} games did {w} {verb} {n} {many}" if end in ("playoff",) else f"{w} {end} {n} {one} games")


def grid():
    ends = [(a,) for a in WHEN + KIND] + [(k, t) for k in KIND[1:] for t in ("in 2023-24", "last season")] + [(*p, t) for p in PAIR for t in ("last season",)]
    for i, e in enumerate(ends):  # settings, in turn over players and stats, so the grid stays small
        w = WHO[i % len(WHO)]
        stat, verb, past = [("points", "score", "scored"), ("rebounds", "grab", "grabbed"), ("assists", "have", "had")][i % 3]
        for o in orders(e):
            for t in rate(w, stat, verb, past, o):
                yield f"rate|{w}|{stat}|{' + '.join(e)}", t
        pct = ["true shooting percentage", "3 point percentage", "field goal percentage", "usage rate", "net rating", "plus minus"][i % 6]
        for o in orders(e)[:2]:
            for t in share(w, pct, o):
                yield f"share|{w}|{pct}|{' + '.join(e)}", t
            n, one, many, v = [("30+", "point", "points", ("score", "scored", "scored")), ("10+", "assist", "assists", ("have", "had", "had")), ("5+", "three", "threes", ("make", "made", "made")), ("fewer than 20", "point", "points", ("score", "scored", "scored"))][i % 4]
            for t in games(w, n, one, many, *v, o):
                yield f"games|{w}|{n} {many}|{' + '.join(e)}", t
            if len(e) < 3:
                for t in total(w, stat, verb, past, o):
                    yield f"total|{w}|{stat}|{' + '.join(e)}", t
    for i, e in enumerate(["", "last season", "in the playoffs", "since 2020", "in 2023-24", "at home", "against the Lakers"]):
        a, b = WHO[i % 5], WHO[(i + 1) % 5]
        for stat in ("points", "ts%"):
            u = " per game" if stat == "points" else ""
            for t in (f"{a} vs {b} {stat}{u} {e}", f"compare {a} and {b} {stat}{u} {e}", f"{a} {b} {stat}{u} {e}", f"{e} {a} vs {b} {stat}{u}", f"{stat}{u} {a} vs {b} {e}", f"{a} versus {b} {e} {stat}{u}", f"compare {stat}{u} for {a} and {b} {e}", f"{a} and {b} {stat}{u} {e}", f"{e}, {stat}{u}, {a} vs {b}"):
                yield f"compare|{a}|{b}|{stat}|{e}", t
        for t in (f"{a} career high in points {e}", f"{a} most points in a game {e}", f"{e}, {a} most points in a game", f"most points in a game by {a} {e}", f"{a} highest scoring game {e}", f"what is the most points {a} has scored in a game {e}", f"what's {a}'s highest scoring game {e}", f"most points {a} scored in a game {e}", f"{a} season high points {e}" if "season" in e else f"{a} point high {e}"):
            yield f"high|{a}|{e}", t
        for t in (f"{a} longest streak of 20+ point games {e}", f"{e}, {a} longest streak of 20+ point games", f"most consecutive 20+ point games by {a} {e}", f"how many games in a row did {a} score 20+ points {e}", f"{a} most games in a row with 20+ points {e}", f"longest 20+ point streak for {a} {e}", f"what is {a}'s longest streak of games with 20+ points {e}", f"how many consecutive games did {a} score 20+ points {e}", f"{a} {e} longest 20+ point streak"):
            yield f"streak|{a}|{e}", t
        for t in (f"last time {a} scored 40+ points {e}", f"when did {a} last score 40+ points {e}", f"{e}, when did {a} last score 40+ points", f"{a} last 40+ point game {e}", f"when was the last time {a} scored 40+ points {e}", f"{a}'s most recent 40+ point game {e}", f"when was {a}'s last 40+ point game {e}"):
            yield f"find|{a}|{e}", t
        for t in (f"{a} on off {e}", f"{a} on/off net rating {e}", f"{e} {a} on off", f"on off for {a} {e}", f"{a}'s on/off {e}", f"what is {a}'s on off {e}"):
            yield f"onoff|{a}|{e}", t
        for t in (f"{a} points per game by season {e}", f"{a} points by season {e}", f"{a} {e} points per game by season", f"{a} points per game each season {e}", f"{a} points per game every year {e}", f"points per game by season for {a} {e}", f"by season, {a} points per game {e}", f"season by season {a} points per game {e}"):
            if e not in ("last season", "in 2023-24"):
                yield f"by season|{a}|{e}", t
        for n in ("10", "5"):
            for t in (f"{a} points per game last {n} games {e}", f"{a} last {n} games points per game {e}", f"last {n} games {a} points per game {e}", f"{a} points per game in his last {n} games {e}", f"{a} points per game over the last {n} games {e}", f"how many points per game has {a} averaged in his last {n} games {e}", f"{e}, {a} points per game in his last {n} games"):
                yield f"last {n}|{a}|{e}", t
        for t in (f"who led the league in rebounds per game {e}", f"rebounds per game leaders {e}", f"{e} rebounds per game leaders", f"most rebounds per game {e}", f"{e}, who had the most rebounds per game", f"which player averaged the most rebounds per game {e}", f"leaders in rebounds per game {e}", f"who averaged the most rebounds per game {e}", f"top rebounders per game {e}"):
            yield f"leaders|{e}", t
        for t in (f"who had the most 30+ point games {e}", f"most 30+ point games {e}", f"{e}, who had the most 30+ point games", f"which player had the most games with 30+ points {e}", f"30+ point games leaders {e}", f"most games with 30+ points {e}", f"who scored 30+ points the most times {e}", f"players with the most 30+ point games {e}"):
            yield f"count leaders|{e}", t
        for t in (f"most points in a game {e}", f"{e}, most points in a game", f"who scored the most points in a game {e}", f"highest scoring game by a player {e}", f"most points scored in a game {e}", f"most points by a player in a game {e}", f"who had the most points in a single game {e}"):
            yield f"best|{e}", t
    for team in ("Celtics", "Warriors", "Lakers"):
        for e in ("last season", "in 2023-24", "since 2020", "at home last season", "in the playoffs last season", "against the Knicks since 2015", "in January last season", "on back to backs last season", "in close games last season"):
            for t in (f"{team} record {e}", f"what was the {team} record {e}", f"{e}, {team} record", f"record for the {team} {e}", f"{team} {e} record", f"what is the {team}' record {e}", f"{team} win loss record {e}", f"how many wins and losses did the {team} have {e}"):
                yield f"record|{team}|{e}", t
            for t in (f"{team} points per game {e}", f"how many points per game did the {team} score {e}", f"{e}, {team} points per game", f"points per game for the {team} {e}", f"{team} {e} points per game", f"how many points per game did the {team} average {e}"):
                yield f"team points|{team}|{e}", t
        for t in (f"{team} biggest win last season", f"last season, {team} biggest win", f"biggest win by the {team} last season", f"what was the {team} biggest win last season", f"{team} largest margin of victory in a game last season", f"{team} most lopsided win last season"):
            yield f"big win|{team}", t
    for e in ("last season", "in 2023-24", "since 2020", "in the playoffs last season"):
        for a, b in (("best net rating", "net rating"), ("best defensive rating", "defensive rating"), ("best offensive rating", "offensive rating"), ("best record", "record")):
            for t in (f"which team had the {a} {e}", f"team with the {a} {e}", f"{e}, which team had the {a}", f"what team had the {a} {e}", f"teams with the {a} {e}", f"{a} by a team {e}", f"{e} team with the {a}", f"which team has the {a} {e}", f"teams ranked by {b} {e}"):
                yield f"teams|{a}|{e}", t
        for t in (f"biggest win {e}", f"biggest win by a team {e}", f"{e}, biggest win", f"most lopsided win {e}", f"biggest blowout {e}", f"largest win by a team {e}"):
            yield f"biggest win|{e}", t
        for t in (f"which team scored the most points per game {e}", f"{e}, which team scored the most points per game", f"team with the most points per game {e}", f"highest scoring team per game {e}", f"what team averaged the most points per game {e}", f"most points per game by a team {e}"):
            yield f"team scoring|{e}", t
    for t0 in ("points per game leaders", "best record", "best net rating team", "highest scoring game"):
        for t in (f"{t0} by season since 2020", f"{t0} each season since 2020", f"since 2020, {t0} by season", f"{t0} since 2020 by season", f"{t0} every year since 2020", f"{t0} season by season since 2020"):
            yield f"ranked by season|{t0}", t


MORE = """
LeBron James points per game with Anthony Davis | LeBron James with Anthony Davis points per game | with Anthony Davis, LeBron James points per game | points per game for LeBron James with Anthony Davis | how many points per game does LeBron James average with Anthony Davis | LeBron James points per game when playing with Anthony Davis | LeBron James average points when Anthony Davis plays
LeBron James points per game without Anthony Davis | LeBron James without Anthony Davis points per game | without Anthony Davis, LeBron James points per game | how many points per game does LeBron James average without Anthony Davis | LeBron James points per game when Anthony Davis is out | LeBron James average points when Anthony Davis doesn't play
Luka Doncic rookie season points per game | Luka Doncic points per game in his rookie season | in his rookie season, Luka Doncic points per game | how many points per game did Luka Doncic average as a rookie | Luka Doncic points per game rookie year | rookie Luka Doncic points per game
Kobe Bryant points per game at age 27 | at age 27, Kobe Bryant points per game | how many points per game did Kobe Bryant average at age 27 | Kobe Bryant points per game when he was 27 | Kobe Bryant age 27 points per game | 27 year old Kobe Bryant points per game
Russell Westbrook triple-doubles | how many triple doubles does Russell Westbrook have | Russell Westbrook career triple doubles | how many career triple doubles has Russell Westbrook had | triple doubles by Russell Westbrook | number of triple doubles for Russell Westbrook | Russell Westbrook number of triple doubles
Michael Jordan rings | how many rings does Michael Jordan have | how many championships did Michael Jordan win | Michael Jordan championships | number of rings Michael Jordan has | how many titles has Michael Jordan won | how many times did Michael Jordan win the championship
who won MVP in 2016 | 2016 MVP | MVP in 2016 | who was the 2016 MVP | in 2016, who won MVP | 2016 MVP winner | who was MVP in 2016 | who won the 2016 MVP award
Nikola Jokic MVPs | how many MVPs does Nikola Jokic have | how many MVP awards has Nikola Jokic won | how many times did Nikola Jokic win MVP | Nikola Jokic number of MVPs | how many MVPs did Nikola Jokic win
Stephen Curry corner 3 percentage last season | last season, Stephen Curry corner 3 percentage | Stephen Curry last season corner 3 percentage | corner 3 percentage for Stephen Curry last season | what was Stephen Curry's corner 3 percentage last season | Stephen Curry's percentage on corner threes last season
Stephen Curry longest three | longest three by Stephen Curry | what is Stephen Curry's longest three | Stephen Curry's longest 3 pointer | longest 3 made by Stephen Curry | Stephen Curry deepest three
Stephen Curry record when scoring 30+ | Warriors record when Stephen Curry scores 30+ | when Stephen Curry scores 30+ points, Warriors record | what is the Warriors record when Stephen Curry scores 30+ points | record when Stephen Curry scores 30+ points
LeBron James vs Stephen Curry head to head | LeBron James and Stephen Curry head to head | head to head LeBron James vs Stephen Curry | LeBron James head to head vs Stephen Curry | games between LeBron James and Stephen Curry
LeBron James record against Stephen Curry | what is LeBron James's record against Stephen Curry | LeBron James record vs Stephen Curry | LeBron James's record versus Stephen Curry | LeBron James win loss record against Stephen Curry
Kevin Durant points per game in his first 20 games in 2023-24 | in 2023-24, Kevin Durant points per game in his first 20 games | Kevin Durant points per game in the first 20 games of 2023-24 | Kevin Durant first 20 games of 2023-24 points per game | how many points per game did Kevin Durant average in his first 20 games of 2023-24
Joel Embiid points per game without injury games last season | last season, Joel Embiid points per game without injury games | Joel Embiid last season points per game excluding injury games | without injury games, Joel Embiid points per game last season | how many points per game did Joel Embiid average last season without injury games
Luka Doncic points per 36 minutes last season | last season, Luka Doncic points per 36 minutes | Luka Doncic points per 36 last season | Luka Doncic last season points per 36 | how many points per 36 minutes did Luka Doncic average last season
Luka Doncic points per 100 possessions last season | last season, Luka Doncic points per 100 possessions | Luka Doncic last season points per 100 possessions | how many points per 100 possessions did Luka Doncic average last season | points per 100 possessions for Luka Doncic last season
best record when trailing at halftime last season | last season, best record when trailing at halftime | which team had the best record when trailing at halftime last season | best record last season when trailing at halftime | team with the best record when trailing at halftime last season | when trailing at halftime, which team had the best record last season
most comeback wins last season | which team had the most comeback wins last season | last season, which team had the most comeback wins | team with the most comeback wins last season | most comebacks last season | teams with the most comeback wins last season
most triple doubles all time | who has the most triple doubles all time | who has the most career triple doubles | all time triple doubles leaders | most career triple doubles | player with the most triple doubles ever | most triple doubles ever
most career points | all time leading scorer | who has the most points of all time | who scored the most points in NBA history | all time points leader | most points all time | most points in NBA history | who has the most career points
most points in a season | who scored the most points in a season | most points in a single season | most points scored in a season | most points by a player in a season | who had the most points in a single season
highest 3 point percentage last season minimum 5 attempts | best 3 point percentage last season min 5 attempts | last season, highest 3 point percentage minimum 5 attempts | who had the best 3 point percentage last season with at least 5 attempts per game | best 3 point percentage min 5 attempts last season
Celtics leading scorer last season | who led the Celtics in scoring last season | last season, who led the Celtics in scoring | Celtics scoring leaders last season | who was the Celtics leading scorer last season | Celtics scoring leader last season | who scored the most points per game for the Celtics last season
Lakers record without LeBron James last season | last season, Lakers record without LeBron James | what was the Lakers record without LeBron James last season | Lakers last season record without LeBron James | Lakers record last season without LeBron James | Lakers record when LeBron James was out last season
Lakers record with LeBron James last season | what was the Lakers record with LeBron James last season | last season, Lakers record with LeBron James | Lakers record last season with LeBron James | Lakers record when LeBron James played last season
when do the Lakers play next | Lakers next game | next Lakers game | when is the next Lakers game | who do the Lakers play next | when is the Lakers next game | when's the next game for the Lakers
did the Lakers win their last game | Lakers last game | last Lakers game | what was the score of the Lakers last game | how did the Lakers do in their last game | Lakers last game score | Lakers most recent game
players averaging 25 points and 10 rebounds last season | who averaged 25 points and 10 rebounds last season | last season, players averaging 25 points and 10 rebounds | players who averaged at least 25 points and 10 rebounds last season | which players averaged 25+ points and 10+ rebounds last season
Trae Young steals per game over 10 years | Trae Young steals per game in the last 10 seasons | Trae Young steals per game over the last 10 seasons | in the last 10 seasons, Trae Young steals per game | how many steals per game has Trae Young averaged over the last 10 seasons
"""


def read(text):
    try:
        if ask.ask_route and ask.ask_route.wants(text):
            return None
        q = ask.check(ask.Parser(ask.S.names).parse(text, None))
        return json.dumps(q, sort_keys=True)
    except ask.Unsure:
        return None


def answer(key):
    r = ask.guarded(query=json.loads(key))
    return [r["sentence"], r.get("tables")] if r["ok"] else None


def run(path):
    ask.S.load()
    more = [(f"other|{line.split(' | ')[0]}", t) for line in MORE.strip().splitlines() for t in line.split(" | ")]
    rows = [(g, " ".join(t.replace(" ,", ",").split()).strip(" ,")) for g, t in [*more, *grid()]]
    rows = list(dict.fromkeys(rows))[: len(more) if "--other" in sys.argv else None]
    keys = [read(t) for _, t in rows]
    todo = sorted({k for k in keys if k})
    print(len(rows), "forms,", len(todo), "different readings", flush=True)
    with cf.ThreadPoolExecutor(4) as pool:
        got = dict(zip(todo, pool.map(answer, todo)))
    G = collections.defaultdict(list)
    for (g, t), k in zip(rows, keys):
        a = got.get(k)
        G[g].append((t, k, json.dumps(a, sort_keys=True) if a else None, a and a[0]))
    odd = groups = no = silent = 0
    with open(path, "w") as out:
        for g, batch in G.items():
            c = collections.Counter(a for _, _, a, _ in batch if a)
            no += sum(a is None for _, _, a, _ in batch)
            silent += not c
            if len(c) > 1:
                groups += 1
                top = c.most_common(1)[0]
                odd += sum(c.values()) - top[1]
                print(f"\n{g}: {top[1]} say: {next(s for _, _, a, s in batch if a == top[0])[:150]}")
                for t, k, a, s in batch:
                    if a and a != top[0]:
                        print("   ", t, "=>", s[:150])
            for t, k, a, s in batch:
                print(json.dumps({"group": g, "text": t, "query": k, "sentence": s, "conflict": len(c) > 1}, ensure_ascii=False), file=out)
    print(f"\n{len(rows)} forms in {len(G)} groups: {groups} groups disagree, {odd} forms are the odd ones out, {no} refused, {silent} groups refused whole")
    return odd


if __name__ == "__main__":
    sys.exit(1 if run(sys.argv[1]) else 0)
