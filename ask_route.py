"""Which reader gets a question: the NBA one or the one for other sports.
A clear sign of another league wins. Otherwise the NBA reader goes first, because it runs locally and refuses what it can't read in full."""

import functools, re
import ask_sports as other


NBA = (
    "hawks|laker|celtic|knick|pacer|sixer|mav|cav|celtics|nets|hornets|bulls|cavaliers|cavs|mavericks|mavs|nuggets|pistons|warriors|rockets|pacers|sacramento kings|clippers|lakers|grizzlies|heat|bucks|timberwolves|wolves|pelicans"
    "|knicks|thunder|magic|sixers|76ers|suns|trail blazers|blazers|spurs|raptors|jazz|wizards|supersonics|sonics|all[- ]?stars?"
)


# Teams people call by a short name that no NBA team, player or stat shares. Used while the other sports are off.
SHORT = "leafs|habs|pens|bolts|giants|jags|bucs|pats|fins|yanks|nats|jays|d ?backs|sox|cardinals|niners|man (?:city|united|utd|u)|spurs fc|bayern|dortmund|inter milan|liverpool fc|psg|galaxy"


def nba_ready():
    """False while the NBA data is still downloading; other sports don't need it."""
    import ask

    try:
        ask.S.load()
        return True
    except Exception:
        return False


def nba_name(t):
    """Nothing but an NBA player's full name."""
    import ask

    return " ".join(ask.data.fold(t).split()) in ask.S.names.full


def nba_player(t):
    """An NBA player's first and last name, so Charles Barkley isn't Saquon Barkley."""
    import ask

    w = ask.data.fold(t).split()
    return any(" ".join(w[i : i + n]) in ask.S.names.full for n in (2, 3) for i in range(len(w) - n + 1))


@functools.lru_cache(maxsize=2048)
def nba_reads(text):
    import ask

    p = ask.Parser(ask.S.names)
    try:
        q = ask.check(p.parse(text, None))
    except Exception:
        return False
    years = q.get("seasons") if "seasons" not in q.get("assumed", []) else None
    if (
        years
        and not nba_player(other.clean(text))
        and any(p.N.by[x]["z"] < years[0] or p.N.by[x]["a"] > years[1] for x in q.get("players", []) if x in p.N.by)
    ):
        return False  # a surname alone, and he wasn't playing then: "Clark in 2024" isn't Archie Clark
    return not p.fixed and not p.skipped  # a spelling fix or an ignored word is not a full reading


def nba_goes_on(text, prev):
    """ "in the west" after an NBA answer: every word changes something in the question before."""
    import ask

    p = ask.Parser(ask.S.names)
    try:
        ask.check(p.parse(text, prev))
    except Exception:
        return False
    return p.followed and not p.fixed and not p.skipped


def nba_typo(text):
    """The NBA reader understands it after fixing one letter in a famous player's or a team's name."""
    import ask
    from ask_parse import edits

    p = ask.Parser(ask.S.names)
    try:
        ask.check(p.parse(text, None))
    except Exception:
        return False
    return (
        bool(p.fixed)
        and not p.skipped
        and all(edits(a, b) <= 1 and (p.N.tokens.get(b, 0) > 15000 or b in NBA.split("|")) for a, b in p.fixed)
    )


def nba_subject(text):
    """The words name an NBA player as they stand, also by surname or nickname."""
    import ask

    p = ask.Parser(ask.S.names)
    try:
        return bool(p.parse(text, None).get("players")) and not p.fixed
    except Exception:
        return False


# Empty: NBA only. A list enables the independently cleared leagues. 1: all.
OPEN = other.OPEN
SOON = "I can only answer NBA questions so far. You can still compare two players from this sport: tap a player at the top."
if OPEN:
    labels = [
        "NBA",
        *(other.LABELS[s] if s in ("wnba", "nhl", "nfl", "mlb") else other.LABELS[s].lower() for s in other.ENABLED),
    ]
    SOON = "I can answer " + other.words.listed(labels) + " questions so far."


def closed(text, key=""):
    return {"ok": False, "text": text, "sentence": SOON, "words": [], "suggestions": []}


def launch_route(text, prev):
    """Frozen gate while other sports are off. No experimental continuations."""
    t = other.clean(text)
    if other.clues(t)[0] and not (nba_ready() and nba_player(t) and nba_reads(text)):  # a league or competition by name
        return other.wants(text, None, prev)
    nba = other.has(NBA, t)
    just = re.fullmatch(r"(?:what about|how about|same for|and) (.+?)[ ?]*", " ".join(text.lower().split()))
    if just and isinstance(prev, dict) and prev.get("sport") in other.COLLEGE and nba_ready() and nba_name(just[1]):
        return True  # only a name after a college question: his college numbers, or the news that there are none
    if (
        isinstance(prev, dict)
        and prev.get("sport")
        and not nba
        and len(t.split()) <= 5
        and not other.has("who|which|what team|most|top|best|leaders?|leads?|league|nba", t)
        and not (nba_ready() and nba_subject(text))
    ):
        return True  # "blocks?" or "on the road" after another sport's answer names nobody new, so it is about the same player or team
    if (nba or nba_ready() and nba_player(t)) and nba_ready() and nba_reads(text):
        return False  # an NBA team or a player's full name, and the NBA reader understands every word
    team = not nba and other.team_hint(t)[0] and other.has(other.LIVE_WORDS, t)
    college = not nba and other.has(other.SCHOOLS, t) and other.has("football|basketball", t)
    follow = isinstance(prev, dict) and prev.get("sport") and other.followup(t)
    if other.named(t) or team or college or follow:
        return other.wants(text, None, prev)
    if (other.team_hint(t)[0] or other.has(SHORT, t)) and not nba and not (nba_ready() and nba_reads(text)):
        return True  # "giants wins this season"
    if nba_ready() and nba_typo(text):
        return False  # "lebran points"
    if isinstance(prev, dict) and prev.get("kind") and not prev.get("sport") and nba_ready() and nba_goes_on(text, prev):
        return False
    if nba_ready() and nba_reads(text) or not other.wants(text, None, prev):
        return False
    try:  # "which player has the most wins" names nobody, so it isn't another sport's question
        return (
            not (names := (other.scan(t) or {}).get("names"))
            or set(names) - {"player", "players", "coach", "goat", "team", "teams"} != set()
        )
    except Exception:
        return True


@functools.lru_cache(maxsize=2048)
def nba_reading(text):
    """Keep subject evidence separate from whether the entire request parsed."""
    import ask

    p = ask.Parser(ask.S.names)
    try:
        q = ask.check(p.parse(text, None))
    except Exception:
        return None, False
    return q, not p.fixed and not p.skipped


def sports_reading(text, prev=None):
    try:
        return other.check(other.parse(text, prev)[0])
    except Exception:
        return None


def before_debut(q, t):
    import ask

    years = q.get("seasons")
    if not years or "seasons" in q.get("assumed", []) or not nba_player(t) or other.has("nba", t):
        return False
    return any(pid in ask.S.names.by and years[1] < ask.S.names.by[pid]["a"] for pid in q.get("players", []))


def after_sport(text, prev, nba, exact):
    """Resolve identity after removing modifiers; don't classify by word count."""
    t = other.clean(text)
    if other.has("nba|national basketball association", t):
        return False
    try:
        parts = other.scan(t)
    except Exception:
        parts = {}
    names = parts.get("names", [])
    if parts.get("_hint") or parts.get("_college"):
        return True
    if len(names) == 1 and parts.get("_opponent") and not parts.get("_best"):
        try:
            other.feeds.team(prev["sport"], prev.get("league"), names[0])
            return True
        except other.Cannot:
            if other.has(NBA, t):
                return False
    subject, complete = other.subject_intent(t, parts)
    import ask

    if not complete and subject and len(names) == 1 and other.followup(t) and other.context_player(names[0], prev):
        return True
    if complete:
        # A first name ('LeBron') is not a shared surname.
        if exact and any(
            ask.S.names.by.get(pid, {}).get("f", "").split(" ")[0] == names[0] for pid in nba.get("players", [])
        ):
            return wants(t)
        if len(names) == 1 and other.shared_surname(names[0], prev, parts):
            return True
        return wants(t)

    if nba:
        named = (
            ask.names_subject(nba)
            if hasattr(ask, "names_subject")
            else any(nba.get(k) for k in ("players", "team", "wo", "opp", "wi", "rankof", "mates"))
        )
        if exact and (named or nba_player(t) or other.has(NBA, t)):
            return wants(text)
        # An unqualified stat can be a continuation even when the NBA
        # reader defaults it to a league leaderboard.
        bare_metric = (
            parts.get("_terms")
            and not names
            and not parts.get("_best")
            and not parts.get("c")
            and not other.has("who|most|top|best|leaders?|leads?|league", t)
        )
        if not bare_metric and not other.followup(t) and (exact or named or len(t.split()) > 3):
            return wants(text)
    if names and other.context_player(names[0], prev):
        return True
    return not (nba_player(t) or other.has(NBA, t))


def expanded_text(text, prev):
    if not OPEN or not isinstance(prev, dict) or prev.get("sport") not in other.LABELS:
        return text
    original = other.clean(text)
    expanded = other.season_text(original, prev)
    if expanded != original and (nba_reading(expanded)[1] or sports_reading(original, prev)):
        return expanded
    return text


def wants(text="", query=None, prev=None):
    if query is not None:
        return other.wants(text, query, prev)
    if not OPEN:
        return launch_route(text, prev)
    if not nba_ready():
        return other.wants(text, None, prev)
    text = expanded_text(text, prev)
    t = other.clean(text)
    nba, exact = nba_reading(text)
    if other.has("nba|national basketball association", t):
        return False
    if isinstance(prev, dict) and prev.get("sport") in other.LABELS:
        t = t.removeprefix("now ")
        try:
            if other.follow_parts(t, prev) is not None:
                return True
        except other.Cannot:
            # A failed scan is not evidence against an exact NBA reading.
            return bool(re.fullmatch(r"how many did (.+) have", t)) or not exact
    if exact and before_debut(nba, t):
        possible = sports_reading(text)
        return bool(possible and possible["sport"] in other.COLLEGE)
    # Only the ambiguous nickname by itself can mean Tottenham. A real
    # NBA player, San Antonio, or another named NBA team takes precedence.
    if other.has("spurs", t) and other.clues(t)[0] == "soccer":
        return True
    if other.has("spurs", t) and (
        nba_player(t)
        or other.has("san antonio|" + NBA, other.without(t, "spurs"))
        or nba
        and any(nba.get(k) for k in ("players", "wo", "wi", "mates", "rankof"))
    ):
        return False
    if exact and (nba_player(t) or nba.get("team") and not other.has("spurs", t)):
        return False
    try:
        if other.team_request(t, prev):
            return True
    except other.Cannot:
        return True
    if other.long_kick(t):
        return True
    if nba and len(nba.get("players", [])) > 1:
        # Two tokens from one full name are not evidence for two NBA players.
        if re.fullmatch(r"vs .+", t) and isinstance(prev, dict) and prev.get("sport") in other.LABELS:
            if other.comparison_player(t, prev):
                return True
        # A refused first turn supplies no prev; the following 'vs NAME'
        # still must not split one player's name across two NBA identities.
        if not other.has("vs|and|compare|between", t.removeprefix("vs ")):
            parsed = sports_reading(t.removeprefix("vs "))
            if parsed and len(parsed.get("players", [])) == 1:
                return True
    if other.has(r"(?<!field )goals?|saves?", t) and sports_reading(text, prev):
        return True
    if other.clues(t)[0] and not (exact and nba_player(t)):
        # A competition named explicitly is not a complete NBA reading,
        # even if its generic words ('Champions League') look like titles.
        return True
    if isinstance(prev, dict) and prev.get("sport") in other.LABELS:
        return after_sport(text, prev, nba, exact)
    if exact and nba_reads(text):
        return False
    if nba:
        # A silently skipped word or spelling fix is weaker than a full
        # reading. If the other parser can't read it either, stay on NBA.
        return sports_reading(text) is not None
    return bool(other.wants(text, None, prev) or (other.has(other.SCHOOLS, t) and sports_reading(text) is not None))
