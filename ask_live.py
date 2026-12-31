"""NBA scores, last and next games and schedules for the question box, straight from ESPN's scoreboard. Days and times are US Central."""
import datetime, threading, time, zoneinfo
import espn
from ask_parse import TEAM, Unsure

CT = zoneinfo.ZoneInfo("America/Chicago")
KEEP, LOCK = {}, threading.Lock()


def load(path):
    """The newest copy, at most 45 seconds old."""
    with LOCK:
        at, d = KEEP.get(path, (0, None))
    if time.time() - at > 45:
        try:
            d = espn.get(f"{espn.SITE}/{path}", 2)
        except Exception:
            raise Unsure("I couldn’t reach ESPN for live scores. Try again in a minute.")
        with LOCK:
            if len(KEEP) > 200:
                KEEP.clear()
            KEEP[path] = time.time(), d
    return d


def game(e):
    """One ESPN event as plain fields."""
    c = e["competitions"][0]
    st = c.get("status") or e["status"]
    when = datetime.datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(CT)
    side = {}
    for t in c["competitors"]:
        s = t.get("score")
        side[t["homeAway"]] = {"id": int(t["team"]["id"]), "n": TEAM.get(int(t["team"]["id"])) or t["team"].get("shortDisplayName", t["team"].get("displayName", "TBD")), "s": s.get("displayValue") if isinstance(s, dict) else s}
    return {"when": when, "state": st["type"]["state"], "text": st["type"].get("shortDetail") or st["type"]["description"], "off": st["type"]["name"] in ("STATUS_POSTPONED", "STATUS_CANCELED"), "why": st["type"]["description"], "tbd": e.get("timeValid") is False or c.get("timeValid") is False, "h": side["home"], "a": side["away"]}


day = lambda d: f"{d:%a}, {d:%b} {d.day}" + (f", {d.year}" if abs((d - datetime.datetime.now(CT).date()).days) > 180 else "")
clock = lambda g: "Time not set" if g["tbd"] else f"{g['when'].hour % 12 or 12}:{g['when']:%M} {g['when']:%p} Central"


def on_day(d):
    # ESPN files games under the Eastern date, which is the Central date too for every tip-off
    return sorted((game(e) for e in load(f"scoreboard?dates={d:%Y%m%d}&limit=50").get("events", [])), key=lambda g: g["when"])


def of_team(t):
    y, out = espn.current_season(), {}
    for ty in (2, 3):
        for e in load(f"teams/{t}/schedule?season={y}&seasontype={ty}").get("events", []):
            out[e["id"]] = game(e)
    return sorted(out.values(), key=lambda g: g["when"])


def result(g, t=None):
    """"beat the Suns 112–104", seen from one team."""
    us, them = (g["h"], g["a"]) if g["h"]["id"] == t else (g["a"], g["h"])
    a, b = int(us["s"] or 0), int(them["s"] or 0)
    where = "at home" if us is g["h"] else "on the road"
    if g["state"] == "in":
        return f"{'lead' if a > b else 'trail' if a < b else 'are tied with'} the {them['n']} {a}–{b} ({g['text']})"
    return f"{'beat' if a > b else 'lost to'} the {them['n']} {max(a, b)}–{min(a, b)} {where}"


def rows(gs, t=None):
    out = []
    for g in gs:
        s = g["why"] if g["off"] else f"{g['a']['s']}–{g['h']['s']}" + ("" if g["text"] == "Final" else f" ({g['text']})") if g["state"] != "pre" else clock(g).removesuffix(" Central")
        out.append([day(g["when"].date()), f"{g['a']['n']} at {g['h']['n']}", s])
    one = len({r[0] for r in out}) == 1 and len(out) > 1
    return {"title": None, "cols": ["Day", "Game", "Score or Central time"][one:], "rows": [r[one:] for r in out], "shown": 16}


def answer(q):
    now = datetime.datetime.now(CT)
    today, what, t = now.date(), q["what"], q.get("team")
    d = datetime.date.fromisoformat(q["date"]) if q.get("date") else None
    notes = [f"From ESPN, updated {now.hour % 12 or 12}:{now:%M} {now:%p} Central."]
    label = lambda d: "today" if d == today else "tomorrow" if d == today + datetime.timedelta(1) else "yesterday" if d == today - datetime.timedelta(1) else "on " + day(d)
    out = lambda s, gs, v=None: {"sentence": s, "tables": [rows(gs)] if gs else [], "notes": notes, "value": v}
    if what == "scores" or d and t:
        gs = on_day(d)
        if t:
            gs = [g for g in gs if t in (g["h"]["id"], g["a"]["id"])]
            n = TEAM[t]
            if not gs:
                near = [g for g in of_team(t) if not g["off"]] if d.year + (d.month >= 9) == today.year + (today.month >= 9) else []  # only this season's schedule is loaded
                nxt = next((g for g in near if g["when"].date() > d), None)
                return out(f"The {n} {'don’t' if d >= today else 'didn’t'} play {label(d)}." + (f" Their next game after that is {day(nxt['when'].date())}." if nxt else ""), [])
            g = gs[0]
            if g["off"]:
                return out(f"The {n}’ game {label(d)} is {g['why'].lower()}.", gs)
            if g["state"] == "pre":
                opp = g["a"] if g["h"]["id"] == t else g["h"]
                return out(f"The {n} play {'the ' + opp['n'] + ' at home' if g['h']['id'] == t else 'at the ' + opp['n']} {label(d)}, {clock(g)}.", gs, opp["n"])
            return out(f"The {n} {result(g, t)} {label(d) if g['state'] == 'post' else 'right now'}.", gs)
        if not gs:
            return out(f"There {'are' if d >= today else 'were'} no NBA games {label(d)}.", [])
        done, live = sum(g["state"] == "post" and not g["off"] for g in gs), sum(g["state"] == "in" for g in gs)
        bits = [f"{done} final"] * bool(done) + [f"{live} in progress"] * bool(live)
        return out(f"{len(gs)} NBA game{'s' * (len(gs) != 1)} {label(d)}" + (f" ({', '.join(bits)})" if bits and done != len(gs) else "") + ".", gs, len(gs))
    gs, n = [g for g in of_team(t) if not g["off"]], TEAM[t]
    if what == "last":
        z = [g for g in gs if g["state"] != "pre"][-5:]
        if not z:
            raise Unsure(f"The {n} haven’t played yet this season.")
        g = z[-1]
        return out(f"The {n} {result(g, t)}{' ' + label(g['when'].date()) if g['state'] == 'post' else ' right now'}.", z[::-1])
    z = [g for g in gs if g["state"] == "pre"][:q.get("limit", 1 if what == "next" else 10)]
    if not z:
        return out(f"ESPN lists no upcoming games for the {n}.", [])
    g = z[0]
    opp = g["a"] if g["h"]["id"] == t else g["h"]
    s = f"The {n} next play {'the ' + opp['n'] + ' at home' if g['h']['id'] == t else 'at the ' + opp['n']} {label(g['when'].date())}, {clock(g)}."
    return out(s, z, opp["n"])
