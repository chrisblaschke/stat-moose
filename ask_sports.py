"""Non-NBA question box. Consume the whole question, validate a small query,
then evaluate it on the comparison page's games and formulas or published tables.
"""

import calendar
import collections
import datetime as dt
import functools
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import time

import espn
import sports
import sports_teams
import ask_sports_feeds as feeds
import ask_sports_words as words
from ask_filters import days_text
import ask_sports_intent as intent
import ask_sports_details as details
import ask_sports_tables as teams
import ask_sports_records as records
import ask_sports_scores as scores
from ask_sports_feeds import (
    BASKET,
    COLLEGE,
    CT,
    Cannot,
    LABELS,
    LEAGUES,
    LIVE,
    SPLIT,
    current,
    fold,
    league_name,
    table,
    today,
)


# A competition constrains both name resolution and the games. Don't treat a
# current player's college rows as another source for their professional stats.
def enabled(value):
    if value.strip() == '1':
        return tuple(LABELS)
    return tuple(dict.fromkeys(s for s in map(str.strip, value.lower().split(',')) if s in LABELS))


ENABLED = enabled(os.environ.get('ASK_SPORTS', ''))
OPEN = bool(ENABLED)
COMP = {
    'ncaaw': r'(?:ncaa |college )?(?:womens?|women s|female) (?:college |ncaa )?(?:basketball|hoops|cbb)|ncaaw|wcbb|wbb',
    'ncaam': r'(?:ncaa |college )?(?:mens?|men s) (?:college |ncaa )?(?:basketball|hoops|cbb)|ncaam|mcbb|cbb|college basketball',
    'wnba': r'wnba|womens national basketball association',
    'nfl': r'nfl|national football league',
    'cfb': r'college football|ncaa football|cfb|ncaaf|fbs',
    'mlb': r'mlb|major league baseball|baseball',
    'nhl': r'nhl|ice hockey|hockey',
    'fifa.wwc': r'(?:fifa )?womens world cup',
    'fifa.world': r'(?:fifa )?(?:mens )?world cup',
    'uefa.champions': r'(?:uefa )?champions league|ucl',
    'uefa.europa': r'(?:uefa )?europa league',
    'uefa.euro': r'(?:uefa )?euros?(?:pean championship)?',
    'conmebol.america': r'copa america',
    'soccer': r'soccer|domestic soccer',
    'eng.1': r'(?:english )?premier league|epl',
    'usa.1': r'mls|major league soccer',
    'usa.nwsl': 'nwsl',
    **({'eng.w.1': r'wsl|womens super league'} if OPEN else {}),
    'esp.1': r'la ?liga',
    'ita.1': 'serie a',
    'ger.1': 'bundesliga',
    'fra.1': 'ligue 1',
    'ksa.1': 'saudi pro league',
}
HINTS = {
    'nfl': r'passing yards?|passing touchdowns?|rushing|receiving|passer rating|yards?|touchdowns?|quarterbacks?|qbs?|rushers?|interceptions?|sacks|wide receivers?|super bowls?',
    'mlb': r'home runs?|homer(?:s|ed)?|hr|ops|era|obp|slugging|rbi|batting|pitching|strikeouts?|struck out|drove in|stolen bases?|base hits?|whip|cy young|world series',
    'nhl': r'goalies?|goaltenders?|stanley cups?|hart trophy|vezina|puck|power play|shutouts?',
    'cfb': r'heisman',
    'soccer': r'goals per 90|golden boot',
}
TEAM_HINTS = {
    'nfl': 'cowboys|chiefs|bills|packers|saints|patriots|ravens|bengals|eagles|49ers|niners|dolphins|jets|steelers|chargers|raiders|broncos|browns|titans|falcons|panthers|bears|vikings|lions|colts|texans|seahawks|buccaneers|commanders|jaguars|rams|new york giants|arizona cardinals',
    'mlb': 'yankees|dodgers|red sox|white sox|astros|orioles|blue jays|rays|guardians|tigers|royals|twins|athletics|mariners|angels|mets|phillies|nationals|marlins|braves|cubs|reds|brewers|pirates|padres|rockies|diamondbacks|san francisco giants|texas rangers|st louis cardinals',
    'nhl': ('coyotes|' if OPEN else '')
    + 'stars|rangers|oilers|canadiens|bruins|maple leafs|senators|penguins|blackhawks|red wings|avalanche|lightning|canucks|flames|flyers|ducks|kraken|predators|sabres|devils|islanders|hurricanes|capitals|blue jackets|wild|blues|golden knights|sharks|florida panthers|winnipeg jets|los angeles kings',
    'wnba': 'fever|aces|liberty|storm|sun|lynx|mercury|dream|wings|sky|sparks|valkyries|mystics|tempo|portland fire',
    'eng.1': 'arsenal|chelsea|liverpool|manchester city|manchester united|tottenham|everton|newcastle|aston villa',
    'esp.1': 'real madrid|barcelona|atletico madrid',
    'ger.1': 'bayern munich|borussia dortmund',
    'fra.1': 'paris saint germain|psg',
    'usa.1': 'inter miami|la galaxy|lafc|seattle sounders|atlanta united|new york city fc',
    'ita.1': 'juventus|ac milan|inter milan',
}
SCHOOLS = r'duke|iowa|uconn|purdue|south carolina|usc|lsu|oregon|kentucky|alabama|tennessee|ohio state|penn state|michigan|texas|auburn|north carolina|kansas|oklahoma|florida|georgia|colorado|arkansas|wisconsin|indiana|stanford|notre dame|gonzaga|boise state|louisville'
if OPEN:
    SCHOOLS += '|davidson'
# Popular one-word forms are often buried under an unrelated exact surname
# from a different league. Still resolve the full name through the same picker.
NAMES = {
    'nfl': 'Patrick Mahomes|Tom Brady|Josh Allen|Lamar Jackson|Joe Burrow|Derrick Henry|Justin Jefferson|Travis Kelce|Christian McCaffrey|Aaron Rodgers|Peyton Manning|Saquon Barkley|Dak Prescott|Myles Garrett|Micah Parsons|CeeDee Lamb|Justin Herbert|Jalen Hurts|Drake Maye|Brock Purdy|Jared Goff|Tyreek Hill|Jerry Rice|Emmitt Smith|Barry Sanders|Travis Hunter|Bo Nix|Cam Ward|Ashton Jeanty',
    'mlb': 'David Ortiz|Shohei Ohtani|Aaron Judge|Mookie Betts|Juan Soto|Mike Trout|Babe Ruth|Barry Bonds|Gerrit Cole|Tarik Skubal|Clayton Kershaw|Paul Skenes|Ronald Acuna Jr.|Bryce Harper|Cal Raleigh|Freddie Freeman|Francisco Lindor|Yoshinobu Yamamoto|Nolan Ryan',
    'nhl': 'Connor McDavid|Alex Ovechkin|Sidney Crosby|Wayne Gretzky|Nathan MacKinnon|Auston Matthews|Nikita Kucherov|Connor Hellebuyck|Igor Shesterkin|Connor Bedard|Mario Lemieux|Leon Draisaitl|David Pastrnak|Cale Makar',
    'wnba': "Caitlin Clark|Angel Reese|Paige Bueckers|A'ja Wilson|Sabrina Ionescu|Breanna Stewart|Diana Taurasi|Sue Bird|Kelsey Plum|Aliyah Boston|Napheesa Collier|Candace Parker|Kelsey Mitchell|Maya Moore",
    'cfb': 'Arch Manning|Jeremiah Smith|Tim Tebow|Johnny Manziel|Reggie Bush',
    'ncaaw': 'JuJu Watkins|Hannah Hidalgo|Madison Booker|Azzi Fudd',
    'soccer': 'Lionel Messi|Cristiano Ronaldo|Mohamed Salah|Erling Haaland|Kylian Mbappé|Harry Kane|Luis Suárez|Neymar|Robert Lewandowski|Bukayo Saka|Cole Palmer|Vinicius Junior|Kevin De Bruyne|Lamine Yamal|Jude Bellingham|Alex Morgan|Megan Rapinoe',
}
ALIASES = {fold(p): (s, p) for s, names in NAMES.items() for p in names.split('|')}
if OPEN:
    ALIASES.update(
        {'ichiro': ('mlb', 'Ichiro Suzuki'), 'pat maroon': ('nhl', 'Patrick Maroon'), 'son': ('soccer', 'Son Heung-Min')}
    )
for full, pair in list(ALIASES.items()):
    last = full.split()[-1]
    if len(last) > 3 and last not in {
        'allen',
        'james',
        'jordan',
        'smith',
        'henry',
        'jackson',
        'mitchell',
        'manning',
        'edwards',
        'young',
        'davis',
        'boston',
        'morgan',
        'williams',
        'wilson',
        'brown',
        'bush',
        'rice',
        'hill',
        'cole',
        'curry',
        'bird',
        'booker',
        'parker',
        'stewart',
        'gordon',
        'walker',
        'miller',
        'johnson',
        'sanders',
        'ward',
        'hunter',
        'clark',
    }:
        ALIASES.setdefault(last, pair)
for alias, name in {
    'mo salah': 'mohamed salah',
    'cr7': 'cristiano ronaldo',
    'messi': 'lionel messi',
    'aja': 'aja wilson',
    'mahomes': 'patrick mahomes',
    'shohei': 'shohei ohtani',
    'big papi': 'david ortiz',
    'bambino': 'babe ruth',
    'great one': 'wayne gretzky',
    'sid the kid': 'sidney crosby',
    'ovi': 'alex ovechkin',
    'juju': 'juju watkins',
    'cc': 'caitlin clark',
    'gronk': 'rob gronkowski',
    'mahomes ii': 'patrick mahomes',
    'tb12': 'tom brady',
}.items():
    ALIASES[alias] = ALIASES.get(name, ('nfl', name))

# Match the longest term, then disambiguate generic terms by league and role.
TERMS = {
    'passingYards': r'passing (?:yards?|yds?)|pass (?:yards?|yds?)|yards? (?:passing|thrown)|passers?',
    **{k: d[0] for k, d in details.TOUCHDOWNS.items()},
    'passingAttempts': r'pass(?:ing)? attempts?',
    'completions': 'completions?|passes completed',
    'rushingYards': r'rush(?:ing)? (?:yards?|yds?)|yards? rushing|rushers?|rushing',
    'rushingTouchdowns': r'rush(?:ing)? (?:touchdowns?|tds?)|touchdowns? rushing',
    'rushingAttempts': r'carries|rush(?:ing)? attempts?',
    'receivingYards': r'receiving (?:yards?|yds?)|rec (?:yards?|yds?)|yards? receiving|receiving',
    'receivingTouchdowns': r'receiving (?:touchdowns?|tds?)|touchdown catches|td catches',
    'scrimmage': r'(?:total )?yards? from scrimmage|scrimmage yards?',
    'ypa': r'yards per (?:pass )?attempt',
    'ypr': r'yards per (?:catch|reception)',
    'ypc': 'yards per carry',
    'ypt': 'yards per target',
    'completion': r'completion (?:percentage|pct|%)|completion rate|cmp%',
    'rating': 'passer rating|passing rating|qb rating',
    'sacks': 'sacks?',
    'interceptions': 'interceptions?|ints?|picks',
    'receptions': 'receptions?|catches|catch',
    'receivingTargets': 'targets?',
    'totalTackles': '(?:total )?tackles?',
    'soloTackles': 'solo tackles?',
    'passesDefended': 'passes defended',
    'fumblesForced': 'forced fumbles?',
    'fumblesLost': 'fumbles? lost',
    '_yards': 'yards?|yds?',
    '_td': 'touchdowns?|tds?',
    'avg': 'batting average|batting avg|batting avg pct',
    'ops': 'ops|on base plus slugging',
    'obp': 'obp|on base (?:percentage|pct|%)',
    'slg': 'slugging(?: percentage| pct)?|slg',
    'era': 'earned run average|era',
    'whip': 'whip',
    'homeRuns': 'home ?runs?|homers?|hrs?|dingers?',
    'stolenBases': 'stolen bases?|bases stolen',
    'caughtStealing': 'caught stealing|times caught stealing',
    'strikeOuts': 'strike ?outs?|ks',
    'baseOnBalls': 'walks?|bases on balls',
    'atBats': 'at bats?',
    'plateAppearances': 'plate appearances?',
    'hits': '(?:base )?hits?',
    'earnedRuns': 'earned runs?(?: allowed)?',
    'rbi': 'runs? batted in|rbis?',
    'runs': 'runs?',
    'doubles': 'doubles',
    'triples': 'triples',
    'gaa': 'goals against average|gaa',
    'svp': 'save (?:percentage|pct|%)|sv%',
    'goalsAgainst': 'goals against',
    'shutouts': 'shut ?outs?',
    'plusMinus': 'plus minus|plusminus',
    'powerPlayGoals': 'power play goals?|pp goals?',
    'powerPlayPoints': 'power play points?',
    'penaltyKickGoals': r'penalties scored|penalty (?:goals?|kicks? scored)',
    'gameWinningGoals': 'game winning goals?',
    'pim': 'penalty minutes|pim',
    'saves': 'saves?',
    'wins': 'wins?',
    'losses': 'loss(?:es)?',
    'shotsOnTarget': 'shots? on target',
    'shots': 'shots?(?: on goal)?',
    'nonPenalty': 'non penalty goals?',
    'goals': 'goal ?scorers?|goals?',
    'yellowCards': 'yellow cards?',
    'redCards': 'red cards?',
    'cleanSheet': 'clean sheets?',
    'fgp': r'field goal (?:percentage|pct|%)|fg ?%|fg pct',
    'ts': r'true shooting(?: percentage| pct| %)?|ts%',
    'efg': r'effective field goal percentage|efg%',
    'threep': r'(?:3p|3 point|three point|three) ?(?:percentage|pct|%)',
    'three': r'three pointers?|threes|3 pointers?|3s|3pm',
    'ftp': r'free throw (?:percentage|pct|%)|ft%',
    'ft': 'free throws?',
    'minutes': 'minutes?|mins?|mpg',
    'points': r'points?|pts?|ppg',
    '_scoring': r'scoring|scorers?',
    'assists': r'assists?|asts?|apg',
    'rebounds': r'rebounds?|rebs?|boards?|rpg',
    'blocks': r'blocks?|blks?|bpg',
    'steals': r'steals?|stls?|spg',
    'turnovers': r'turnovers?|tov',
    'games': r'games played|appearances|gp',
    'dbl': r'double doubles?|triple doubles?',
    'hat': 'hat tricks?',
    'clutch': 'clutch points?',
}
RATES = {
    'ops',
    'obp',
    'slg',
    'era',
    'whip',
    'avg',
    'rating',
    'svp',
    'sv',
    'gaa',
    'fgp',
    'ftp',
    'threep',
    'ts',
    'efg',
    'completion',
    'ypa',
    'ypr',
    'ypc',
    'ypt',
}
PERCENT = {'fgp', 'ftp', 'threep', 'ts', 'efg', 'completion'}
LABEL = {
    'rating': 'passer rating',
    'completion': 'completion percentage',
    'ypa': 'yards per attempt',
    'ypr': 'yards per catch',
    'ypc': 'yards per carry',
    'ypt': 'yards per target',
    **{k: d[1] for k, d in details.TOUCHDOWNS.items()},
    'penaltyKickGoals': 'penalty goals',
    'scrimmage': 'yards from scrimmage',
    'fgp': 'field goal %',
    'threep': 'three-point %',
    'three': 'threes',
    'ft': 'free throws',
    'ftp': 'free throw %',
    'ts': 'true shooting %',
    'efg': 'effective FG%',
    'avg': 'batting average',
    'svp': 'save percentage',
    'sv': 'save percentage',
    'gaa': 'goals against average',
    'totalGoals': 'goals',
    'goalAssists': 'assists',
    'clutch': 'clutch points',
    'dbl': 'double-digit categories',
    'nonPenalty': 'non-penalty goals',
    'pim': 'penalty minutes',
    'rbi': 'RBI',
    'strikeOuts': 'strikeouts',
    **{k: k.upper() for k in ('ops', 'slg', 'obp', 'era', 'whip')},
}
AWARD = {
    'supermvp': 'super bowl mvp',
    'finalsmvp': 'finals mvp',
    'mvp': 'mvps?|most valuable player',
    'roy': 'rookie of the year|roty',
    'dpoy': 'defensive player of the year|dpoy',
    'opoy': 'offensive player of the year|opoy',
    'heisman': r'heisman(?: memorial)?(?: trophy)?',
    'title': r'super bowls?|world series(?: championships?)?|stanley cups?|(?:national )?championships?|champions?|finals|rings?|titles?',
    'cy': 'cy young(?: award)?',
    'wooden': 'wooden(?: award)?',
    'naismith': 'naismith(?: award)?',
    'ap': 'ap player of the year',
    'all': 'awards|honors',
    **{k: k + r'(?: memorial)?(?: trophy)?' for k in ('hart', 'vezina', 'norris', 'calder', 'smythe', 'ross')},
}
MONTHS = {name.lower(): i for names in (calendar.month_name, calendar.month_abbr) for i, name in enumerate(names) if i}
MO = '|'.join(MONTHS)
ORDINALS = dict(zip('first second third fourth fifth sixth seventh eighth ninth tenth'.split(), range(1, 11)))
NUMBERS = dict(zip('one two three four five six seven eight nine ten eleven twelve'.split(), range(1, 13)))


def label(k):
    return LABEL.get(k, re.sub(r'([A-Z])', r' \1', k).lower())


def has(rx, t):
    return re.search(rf'(?<!\w)(?:{rx})(?!\w)', t)


def clean(t):
    # Preserve punctuation carrying season information before ASCII folding.
    # Bare 24 (no apostrophe) remains a possible game threshold.
    t = t[:300].replace('–', '-').replace('—', '-').replace('’', "'")

    def expand(m):
        yy = int(m[1])
        return str((2000 if yy <= (today().year + 1) % 100 else 1900) + yy)

    t = re.sub(r"(?<![\w-])'(\d{2})\b", expand, t)
    # Commas coordinate predicates after 'with'. Preserve those boundaries
    # before folding punctuation, but not numeric separators or date commas.
    if clause := re.search(r'\bwith\b', t, re.I):
        t = t[: clause.end()] + re.sub(r',\s*(?!\s|\d{3,4}\b|and\b)', ' and ', t[clause.end() :], flags=re.I)
    t = fold(t)
    t = re.sub(r'(?<!\d)-|-(?!\d)', ' ', t)
    t = re.sub(
        r'\s+',
        ' ',
        t.replace('vs.', 'vs').replace('versus', 'vs').replace('compared to', 'vs').replace('compared with', 'vs'),
    )
    return t.strip()


def take(t, rx):
    return re.sub(rf'(?<!\w)(?:{rx})(?!\w)', ' ', t)


def circuit_name(t):
    # Prefer the complete player name to its first token. In particular,
    # neither routing nor stat extraction may consume an Al as a league.
    for m in re.finditer(r'\b(?:al|nl|american league|national league)\b(?! (?:east|west|central)\b)', t):
        if m[0] == 'al':
            import ask_route

            words = t[m.start() :].split()
            if len(words) > 1 and ask_route.nba_ready() and any(ask_route.nba_name(' '.join(words[:n])) for n in (3, 2)):
                continue
        return m
    return None


def clues(t):
    if circuit_name(t) and has(
        r'average|mvp|leaders?|led|leads?|cy young|homers?|home runs?|hits?|stolen bases?|rbi|strikeouts?', t
    ):
        return 'mlb', None
    if has(r'(?:atlantic|pacific|central|metropolitan) division standings?', t):
        return 'nhl', None
    if has('march madness', t):
        return ('ncaaw' if has('womens', t) else 'ncaam'), None
    if has('ap (?:top 25|poll|rankings?)', t) and has('football', t):
        return 'cfb', None
    if has('active (?:players|hitters)', t) and has(
        'career hits|career home runs|career rbi|career steals|career stolen bases', t
    ):
        return 'mlb', None
    if has(r'cfp|(?<!super )bowls?', t) and not has(r'super bowls?|pro bowls?', t):
        return 'cfb', None
    for k, rx in COMP.items():
        if has(rx, t):
            return ('soccer', k) if k in LEAGUES else (k, None)
    return None, None


def team_request(t, prev=None):
    """One expansion for routing and parsing; return None outside team requests."""
    soccer = not has('nba|san antonio', t) and (
        clues(t)[0] == 'soccer' or isinstance(prev, dict) and prev.get('sport') == 'soccer' and not has(r'\d{4}', t)
    )
    if not OPEN or not (
        has(LIVE_WORDS + '|vs|against|meetings?|results?', t)
        or sports_teams.recent(t)
        or re.fullmatch(
            r'(?:(?:what about|how about|and) )?(?:the )?(?:sox|cards|spurs|' + '|'.join(sports_teams.SHORT_NAMES) + ')', t
        )
    ):
        return None
    expanded = sports_teams.short_team(t, soccer)
    if expanded == t:
        return None
    if not has(LIVE_WORDS + '|vs|against|meetings?|results?', t) and not sports_teams.recent(t):
        expanded = without(expanded, r'^(?:what about|how about|and)(?: the)?') + ' record'
        if isinstance(prev, dict) and prev.get('kind') == 'record' and prev.get('year'):
            expanded += ' ' + str(prev['year'])
    return expanded


def team_hint(t):
    for k, rx in TEAM_HINTS.items():
        if has(rx, t):
            return ('soccer', k) if k in LEAGUES else (k, None)
    if OPEN and (sports_teams.recent(t) or has(r'record|last|results?|score|schedule|standings|games?', t)):
        return sports_teams.identify(t)
    return None, None


def named(t):
    for k, pair in ALIASES.items():
        if has(re.escape(k), t):
            return pair[0]
    return None


def without(t, phrases):
    return ' '.join(take(t, phrases).split())


@functools.lru_cache(maxsize=512)
def matches(name, day):
    key = fold(name)
    term = ALIASES.get(key, (None, name))[1]
    if OPEN and term == 'steph curry':
        term = 'Stephen Curry'

    def same(hit):
        base = re.sub(r' (?:jr|sr|ii|iii|iv)$', '', fold(hit['name']))
        return fold(term) in (base, fold(hit['name']), base.split()[-1])

    found = [r for r in sports.search(term) if same(r)]
    if OPEN and not found and ' ' in term and len(term.split()) == 2:
        first, last = fold(term).split()
        if len(first) >= 3 and len(last) >= 3:
            # Retired players are sometimes indexed under the full given
            # name only. Accept a prefix only with one exact surname hit.
            expanded = [
                p for p in sports.search(last) if fold(p['name']).startswith(first) and fold(p['name']).split()[-1] == last
            ]
            if not expanded:
                expanded = [r for r in sports.search_source('mlb_retired', term) if same(r)]
            if len(expanded) == 1:
                found = expanded
    return found


class NoCollegeGames(Cannot):
    def __init__(self, name):
        self.suggestion = f'{name} NBA career stats'
        super().__init__(f'No college basketball games are listed for {name}. Try his NBA stats instead.')


def choose(name, sport=None, college=False, hint=None):
    hits = matches(name, today())
    eligible = [p for p in hits if (not sport or p['sport'] == sport) and (not college or p['sport'] in COLLEGE)]
    if not eligible:
        if college and sport in (None, 'ncaam'):
            nba = next((p for p in hits if p['sport'] == 'nba' and fold(p['name']) == name), None)
            if nba:
                linked = sports.college(nba)
                if linked:
                    return linked
                raise NoCollegeGames(nba['name'])
        raise Cannot(f'I couldn’t match “{name}” as a player or condition. Try the full name and league.')
    preference = hint or ALIASES.get(name, (None,))[0]
    if college and preference == 'nfl':
        preference = 'cfb'
    # Prefer the college record linked to the highest-ranked pro of the
    # same name over unrelated players at other schools.
    pros = [p for p in hits if p['sport'] in ('nfl', 'nba', 'wnba')]
    if college or sport in COLLEGE:
        for pro in pros:
            linked = sports.college(pro)
            if linked and (not sport or linked['sport'] == sport) and (not preference or linked['sport'] == preference):
                return linked
    pro_ids = [p['id'] for p in pros]

    def score(p):
        return (
            p['sport'] != preference,
            fold(p['name']) != name,
            p['sport'] in COLLEGE and not college,
            pro_ids.index(p['id']) if p['id'] in pro_ids else len(pro_ids),
        )

    best = min(eligible, key=score)
    # League search returns some exact namesakes oldest first. Prefer the
    # latest active record, not the first retired player's ID in the list.
    same = [p for p in eligible if p['sport'] == best['sport'] and fold(p['name']) == fold(best['name'])]
    if OPEN and len(same) > 1 and best['sport'] in ('mlb', 'nhl'):
        return max(same, key=lambda p: max(sports.bio(p['sport'], p['id'])['years'], default=0))
    return best


LIVE_WORDS = r'standings?|table|schedules?|fixtures?|scores?|results?|records?|play next|next (?:games?|match)|last (?:game|match)|games? (?:today|tonight|tomorrow|yesterday)|tonight|last night|who won|play today|play tomorrow'


def wants(text='', query=None, prev=None):
    if query is not None:
        return isinstance(query, dict) and 'sport' in query and query['sport'] != 'nba'
    t = clean(text)
    if not t or has('nba|national basketball association', t):
        return False
    if OPEN:
        if has('score', t) and scores.recognizes(t, clues(t)[0]):
            return True
        if club_clause(t)[2]:
            return True
        try:
            if team_request(t, prev):
                return True
        except Cannot:
            return True
    if (
        clues(t)[0]
        or named(t)
        or has(r'(?:afc|nfc|al|nl) (?:east|north|south|west|central)|college|ncaa|heisman|sec football|f1|cricket|ufc', t)
    ):
        return True
    if has(SCHOOLS, t) and has('points?|assists?|rebound[s]?|ppg|stats?|yards?|touchdowns?', t):
        try:
            details = scan(t)
            if details.get('club') and len(details['names']) == 1 and choose(details['names'][0], college=True):
                return True
        except Cannot:
            pass
    if has(SCHOOLS, t) and (
        has(r'football|basketball', t)
        or has(r'(?:at|for) (?:' + SCHOOLS + r')', t)
        and not has('nba|luka|jokic|lebron|curry', t)
    ):
        return True
    if OPEN and has('saves?', t) and has('in a season|single season', t):
        return True
    if OPEN and sports_teams.recent(t) and team_hint(t)[0]:
        return True
    if has('tickets|odds', t) and team_hint(t)[0]:
        return True
    if has(LIVE_WORDS + '|win streak|winning streak|losing streak|loss streak|meetings?', t) and team_hint(t)[0]:
        return True
    if any(has(rx, t) for rx in HINTS.values()):
        return True
    if has(
        r'(?<!field )goals?|hat tricks?|save percentage|strikeouts?|receivers?|quarterback|hitting streak|runs batted in', t
    ):
        return True
    if isinstance(prev, dict) and prev.get('sport') in LABELS and followup(t):
        if prev['sport'] in COLLEGE or has('against|vs|those|ones|road|away|home|playoffs?|postseason|tds?', t):
            return True
    # Only try the cross-league picker for a plausible name. A recognized NBA
    # player always stays with the local NBA parser unless college is explicit.
    if has(
        r'(?:luka|jokic|flagg|lebron|curry|giannis|wemby|doncic|dunk|dunks|bpm|vorp|mavs|lakers|celtics|cavs|warriors|steph|sga|mj)',
        t,
    ):
        return False
    try:
        data = scan(t)
        if data['names']:
            p = choose(data['names'][0])
            return p['sport'] != 'nba'
        # Do not route an unrelated NBA question here just because it says
        # “career”, “last” or “per game” after a successful sports answer.
        return isinstance(prev, dict) and prev.get('sport') in LABELS and followup(t)
    except Exception:
        pass
    return False


DATE_PHRASE = re.compile(
    rf'\b(?:(since|after|from|between|until|through|to|and|before) )?(\d{{4}}-\d\d-\d\d|\d{{1,2}}/\d{{1,2}}/\d{{4}}|(?:{MO}) \d{{1,2}}(?:st|nd|rd|th)?(?: \d{{4}})?|today|tonight|yesterday|last night|tomorrow|christmas)\b'
)


def temporal(t, q):
    """Extract date spans before years, and game windows before thresholds."""

    def put(k, v):
        if k in q and q[k] != v:
            raise Cannot(f'Please give one {k} at a time.')
        q[k] = v

    def exact(m):
        raw = m[2]
        if raw in ('today', 'tonight', 'yesterday', 'last night', 'tomorrow', 'christmas'):
            day = today() + dt.timedelta(days={'tomorrow': 1, 'yesterday': -1, 'last night': -1}.get(raw, 0))
            if raw == 'christmas':
                day = day.replace(month=12, day=25)
        elif re.fullmatch(r'\d{4}-\d\d-\d\d', raw):
            day = dt.date.fromisoformat(raw)
        else:
            if '/' in raw:
                month, d, y = map(int, raw.split('/'))
            else:
                parts = raw.split()
                month = MONTHS[parts[0]]
                d = int(re.sub(r'\D', '', parts[1]))
                y = int(parts[2]) if len(parts) > 2 else today().year
            day = dt.date(y, month, d)
        op = m[1]
        if op == 'and' and 'since' not in q:
            op = None
        if op in ('before', 'after'):
            day += dt.timedelta(days=1 if op == 'after' else -1)
        put(
            'since'
            if op in ('since', 'after', 'from', 'between')
            else 'until'
            if op in ('before', 'until', 'through', 'to', 'and')
            else 'date',
            str(day),
        )
        return ' '

    t = DATE_PHRASE.sub(exact, t)

    def month(m):
        put('month', MONTHS[m[1]])
        if m[2]:
            put('calendar_year', int(m[2]))
        return ' '

    t = re.sub(rf'\b({MO})(?: (\d{{4}}))?\b', month, t)

    def years(m):
        a = int(m[2])
        b = int(m[3]) if m[3] else None
        if b is not None and b < 100:
            b = (a // 100) * 100 + b + (100 if b < a % 100 else 0)
        if m[1] in ('since', 'after', 'from'):
            put('from_year', a + (m[1] == 'after'))
            if b:
                put('to_year', b)
        elif m[1]:
            put('to_year', a - (m[1] == 'before'))
        elif b and b != a + 1:
            put('from_year', a)
            put('to_year', b)
        else:
            put('_season', (a, b))
        return ' '

    def short_pair(m):
        a, b = map(int, m.groups())
        if (a + 1) % 100 != b:
            raise Cannot('Give two consecutive season years, or spell out the full range.')
        return f'{1900 + a if a > today().year % 100 else 2000 + a}-{b:02}'

    t = re.sub(r'(?<![\w/-])(\d{2})[-/](\d{2})(?![\w/-])', short_pair, t)
    t = re.sub(r'\b(?:(since|from|after|before|through|to) )?((?:18|19|20)\d{2})(?:[-/](\d\d(?:\d\d)?))?\b', years, t)

    # An ordinal modifies a season, never a ranking or a game window.
    def ordinal(m):
        raw = m[1] or m[2]
        n = ORDINALS.get(raw) or int(re.match(r'\d+', raw)[0])
        put('_relative', 'rookie' if n == 1 else n)
        return ' '

    # Consume the relative scope before considering a trailing number:
    # “last season 20+ points” is not a reference to season twenty.
    for rx, key in [
        (r'(?:this|current) (?:season|year)|season so far', 'this'),
        (r'(?:last|previous) (?:season|year)', 'last'),
        (r'(?:as a )?rookie(?! of the year)(?: season| year)?|debut season', 'rookie'),
        (r'sophomore (?:season|year)', 2),
    ]:
        if has(rx, t):
            put('_relative', key)
            t = take(t, rx)
    t = re.sub(
        r'\b(?:(' + ORD + r'|\d{1,2}(?:st|nd|rd|th)) (?:season|year)|(?:season|year) (\d{1,2})(?![\d+]))\b', ordinal, t
    )

    return ' '.join(t.split())


def game_window(t, q):
    # Competition and season type have already been extracted. A window
    # must never consume the playoff token before the CFP filter sees it.
    def window(m):
        n = NUMBERS.get(m[2], m[2] or 1)
        key = 'first' if m[1] == 'first' else 'last'
        if key in q and q[key] != int(n):
            raise Cannot(f'Please give one {key} at a time.')
        q[key] = int(n)
        return ' '

    t = re.sub(
        r'\b(first|last|past|most recent|previous) (?:(\d+|'
        + '|'.join(NUMBERS)
        + r') )?(?:games?|matches|match|starts?|appearances)\b',
        window,
        t,
    )
    return ' '.join(t.split())


def time_scope(q, s):
    if '_season' in q:
        a, b = q.pop('_season')
        if b and s not in SPLIT | {'soccer'}:
            raise Cannot('Please give one season year for this league.')
        q['year'] = b if b and s in SPLIT else a
    if '_relative' in q:
        rel = q.pop('_relative')
        if 'year' in q:
            raise Cannot('Choose either a year or a relative season, not both.')
        if isinstance(rel, int):
            q['nth'] = rel
        elif rel == 'rookie':
            q['rookie'] = 1
        else:
            q['year'] = current(s, q.get('league')) - (rel == 'last')
    if 'year' in q and ('from_year' in q or 'to_year' in q):
        raise Cannot('Please choose one season or a range of seasons.')


def parse_live(t):
    s, league = clues(t)
    group = has(r'(?:afc|nfc) (?:east|west|north|south)|(?:al|nl) (?:east|central|west)|sec|acc|big ten|big 12', t)
    if has(r'super bowl|world series|stanley cup|championships?|finals|mvp|award|heisman|trophy|champions?|cy young', t):
        return None
    if has('how many|how often|number of|by year|by season|by month|win loss record|march madness|quarterback|qb', t):
        return None
    if recent := sports_teams.recent(t):
        name = recent[1]
        if not s:
            s, league = team_hint(t)
        if s and s not in COLLEGE and (s != 'soccer' or league):
            try:
                club = feeds.team(s, league, without(name, COMP[league or s]))[0]
            except Cannot:
                pass
            else:
                q = dict(sport=s, kind='record', team=club, last=int(recent[2]))
                if league:
                    q['league'] = league
                if recent[3]:
                    temporal(recent[3], q)
                    time_scope(q, s)
                    q['explicit'] = 1
                q.setdefault('year', current(s, league))
                return q
    if not has(LIVE_WORDS, t) and not has(r'games? (?:on|tomorrow)|play tonight', t):
        return None
    if has(
        r'\d+ games|(?:in a|per|single) game|scored|scoring|career|points?|goals?|passing|yards?|rebounds?|assists?', t
    ) or named(t):
        return None
    if group:
        s = s or ('nfl' if group[0][:3] in ('afc', 'nfc') else 'mlb' if group[0][:2] in ('al', 'nl') else 'cfb')
    if not s and has(SCHOOLS, t) and has('football|basketball', t):
        s = 'ncaam' if 'basketball' in t else 'cfb'
    if not s:
        s, league = team_hint(t)
    if not s:
        return None
    q = {'sport': s}
    if league:
        q['league'] = league
    if group:
        q['group'] = (
            group[0].upper() if ' ' not in group[0] else ' '.join((group[0].split()[0].upper(), group[0].split()[1].title()))
        )
        t = take(t, group[0])
    kind = (
        'standings'
        if has(r'standings?|table|best record', t)
        else 'next'
        if has('next', t)
        else 'schedule'
        if has('schedule|fixtures', t)
        else 'record'
        if has('record', t)
        else 'last_game'
        if has('last game|last result|last match|who won', t)
        else 'scores'
    )
    for k in (league, s):
        if k:
            t = take(t, COMP[k])
    if s in COLLEGE:
        t = take(t, 'football|basketball')
    if kind == 'record':
        if has('at home|home', t):
            q['home'] = 1
        if has('on the road|away|road', t):
            if 'home' in q:
                raise Cannot('Choose either home or away games.')
            q['home'] = 0
        if 'home' in q:
            t = without(t, 'at home|home|on the road|away|road')
    t = without(t, r'last (?:game|match|result)|best record|who won')
    t = game_window(temporal(t, q), q)
    time_scope(q, s)
    if 'year' in q:
        q['explicit'] = 1
    q.setdefault('year', current(s, league, dt.date.fromisoformat(q['date']) if q.get('date') else None))
    if q.keys() & {'first', 'last', 'from_year', 'to_year', 'month', 'rookie', 'since', 'until', 'ty'}:
        raise Cannot('Please give a single date for scores, or one season for a schedule.')
    t = without(
        t,
        r'what|which|when|show|me|the|are|is|was|were|any|did|do|does|win|won|who|play|playing|next|games?|matches|match|schedule|standings?|scores?|fixtures?|table|result|record|this|season|on|for|of|in',
    )
    if kind == 'record' and has('vs|against', t):
        rival = re.split(r'\b(?:vs|against)\b', t)
        if len(rival) != 2:
            raise Cannot('Name exactly two teams.')
        t = rival[0].strip()
        q['rival'] = feeds.team(s, league, rival[1].strip())[0]
    if t:
        q['team'] = feeds.team(s, league, t)[0]
        if kind == 'scores':
            kind = 'game' if 'date' in q else 'last_game'
    elif kind not in ('scores', 'standings'):
        raise Cannot('Which team do you mean?')
    if kind in ('scores', 'game'):
        if q.get('explicit'):
            raise Cannot('For scores, give a date, not just a season.')
        q.setdefault('date', str(today()))
    if kind in ('schedule', 'next', 'last_game') and 'date' in q:
        raise Cannot('For one date, ask for a score or game instead.')
    if group and kind != 'standings':
        raise Cannot('Division and conference filters are available only for standings.')
    q['kind'] = kind
    return q


COND = r'(?:(at least|at most|fewer than|less than|more than|over|under|exactly|above|below|>=|<=|>|<|=)\s*)?(\d+(?:\.\d+)?)(\+)?(?: or more)?\s*(?:of )?$'
OPS = {
    'at least': '>=',
    'at most': '<=',
    'fewer than': '<',
    'less than': '<',
    'under': '<',
    'below': '<',
    'more than': '>',
    'over': '>',
    'above': '>',
    'exactly': '=',
}
ORD = '|'.join(ORDINALS)
KEYS = set(TERMS) | {'sv', 'goalAssists', 'totalGoals', 'totalShots', 'goalsConceded', 'scoredTD'}
POSITION = {
    'quarterback': 'qb',
    'qb': 'qb',
    'goalie': 'goalie',
    'goaltender': 'goalie',
    'pitcher': 'pitching',
    'hitter': 'hitting',
    'receiver': 'wr',
    'running back': 'rb',
    'defender': 'defense',
}


# Normalize an action and its object into the same typed stat phrase as a
# noun question. The existing comparison/threshold parser handles the rest.
ACTIONS = {
    'home runs': r'homered|homer',
    'strikeouts': r'struck out|strike out',
    'rbi': r'drove in|drive in',
    'passing yards': r'(?:threw|throw|passed|pass) for',
    'rushing yards': r'(?:ran|run|rushed|rush) for',
    'rebounds': r'rebounded',
    'goals': r'netted',
    'assists': r'assisted|assist',
    'scoring': r'scored|score',
}


ACTION = re.compile(r'\b(?:' + '|'.join(ACTIONS.values()) + r')\b')
QUANTITY = re.compile(
    r'(?:(?:at least|at most|over|under|more than|fewer than|less than|exactly) )?\d+(?:\.\d+)?(?:\+| or more)?(?!\w)|(?:once|twice|a|an|no)\b'
)
OBJECT = re.compile(r'(?:' + '|'.join(TERMS.values()) + r')(?!\w)')


def game_clause(t):
    """Find the predicate, not every use of the noun 'game'. A fronted
    predicate ends before the main question; 'per game' never starts one.
    """
    boundary = re.search(
        r'(?<!\bper )\b(?:games?|matches)(?: played)? (?:where|in which|when|with|did|has|does|have|he|she|they|in a row)\b'
        r'|\b(?:consecutive|straight) games?\b|\b(?:streak|first time|last time|most recent time)\b'
        r'|\bhow often\b(?=.*\b(?:score[ds]?|netted|throw|threw|run|ran|rush|rushed|hit) (?:for )?(?:'
        + QUANTITY.pattern
        + r'))',
        t,
    )
    if not boundary:
        return t, '', ''
    start = boundary.start()
    question = re.search(r'\b(?:how many|how often|what (?:is|was)|show me)\b', t[boundary.end() :])
    end = boundary.end() + question.start() if question else len(t)
    return t[:start], t[start:end], t[end:]


def actions(t, q):
    """Only the games predicate licenses an implicit one. A named object
    supplies its own stat and amount; bare verbs use the verb's unit."""
    t = t.replace('straight games', 'consecutive games')
    if has('when did', t) and (order := has('first|last', t)) and not has('first time|last time', t):
        t = order[0] + ' time ' + without(t, order[0])
    t = re.sub(r'\bmulti(?:ple)? ?(goals?|hits?|home runs?|homers?|hrs?|touchdowns?|tds?)\b', r'2+ \1', t)
    main, clause, tail = game_clause(t)

    def normalize(part, event):
        if not part:
            return ''
        # With an explicit object, “hit” is the verb, even if the object
        # comes first: “home runs hit”, “how many homers did he hit?”
        if not event and has(r'home runs?|homers?|hrs?|doubles?|triples?', part):
            part = re.sub(
                r'(?<!a )(?<!and )\bhit\b(?= (?:per game|in|on|at|during|against|vs|since|before|after|over|for)\b|$)',
                '',
                part,
            )
        if has('how many runs', part) and has('drive in|drove in', part):
            part = re.sub(r'\bhow many runs\b', 'how many', part)
        if has(r'(?:strike|struck) out .+ (?:batters?|hitters?)', part):
            q['role'] = 'pitching'
            part = without(part, 'batters?|hitters?')
        if event:
            part = without(part, 'he|she|they')
            # These are predicates with explicit objects, not additional
            # 'hits' or 'throws' columns. Preserve any supplied comparison.
            part = re.sub(r'\b(?:hit|threw|throw|recorded|record|had|have) (?=(?:' + QUANTITY.pattern + r') )', '', part)
        pieces = []
        end = 0
        for m in ACTION.finditer(part):
            if m.start() < end:
                continue
            noun = next(k for k, rx in ACTIONS.items() if re.fullmatch(rx, m[0]))
            before = part[end : m.start()]
            rest = part[m.end() :].lstrip()
            # 'A homer' and '2+ homers' are nouns, not predicate verbs.
            if m[0] in ('homer', 'assist') and re.search(r'(?:\b(?:a|an|no)|\d\+?)\s+$', before):
                continue
            quantity = QUANTITY.match(rest)
            n = quantity[0] if quantity else ''
            rest = rest[len(n) :].lstrip()
            obj = OBJECT.match(rest)
            consume = ''
            if noun == 'rbi' and re.match(r'runs?\b', rest):
                consume = rest.split()[0]
            elif noun.endswith(' yards') and (unit := re.match(r'(?:(passing|rushing) )?(yards?|touchdowns?|tds?)\b', rest)):
                # The verb specifies the play; the object supplies its unit.
                play = noun.split()[0]
                if unit[1] and unit[1] != play:
                    raise Cannot('Choose passing or rushing for this condition.')
                noun = play + (' yards' if unit[2].startswith('yard') else ' touchdowns')
                consume = unit[0]
            elif noun == 'scoring' and n and re.match(r'(?:tds?|touchdowns?)\b', rest):
                noun = 'touchdowns scored'
                consume = rest.split()[0]
            elif obj:
                # 'Scored no goals' is one condition. Leave the complete
                # object in place for the normal stat parser.
                if not n or noun == 'scoring':
                    continue
            if not event and noun == 'scoring':
                if has('penalties', before):
                    continue
                # 'Goals scored per game' already names the output.
                if any(has(rx, part[: m.start()]) for rx in TERMS.values()):
                    continue
            if noun.endswith(' yards') and not n:
                continue
            if not event and n:
                continue
            value = {'once': '1', 'twice': '2', 'a': '1+', 'an': '1+', 'no': '0'}.get(n, n)
            if event and not value:
                value = '1+'
            pieces.extend((before, value, noun))
            end = len(part) - len(rest) + len(consume)
            if noun.startswith(('passing ', 'rushing ')):
                extra = re.match(r'\s+and (' + QUANTITY.pattern + r') (yards?|tds?|touchdowns?)\b', part[end:])
                if extra:
                    pieces.extend(('and', extra[1], noun.split()[0], extra[2]))
                    end += extra.end()
        pieces.append(part[end:])
        result = ' '.join(' '.join(pieces).split())
        if event:
            # Explicit articles and zero precede real stat objects only.
            # A named feat already defines its threshold (e.g. a hat trick).
            def article(m):
                if m[1] == 'no':
                    return '0 '
                if has(TERMS['hat'] + '|' + TERMS['dbl'], m[2]):
                    return m[0]
                return '1+ '

            result = re.sub(r'\b(no|a|an) (?=(' + OBJECT.pattern + r'))', article, result)
        return result

    result = ' '.join(filter(None, (normalize(main, False), normalize(clause, True), normalize(tail, False))))
    return result.replace('how often', 'how many times')


def stats(t, q):
    """Resolve compound stat phrases before interpreting the surrounding words.
    Leave a slot for each one so 'how many points' cannot become 'how many games'.
    """
    t = take(t, r'hit(?= (?:\d|(?:a|an) (?:home ?run|homer|hr|double|triple)\b))')

    t = re.sub(r'\bhitting streak\b', '1+ hits streak', t)
    t = re.sub(r'\bpoint streak\b', '1+ points streak', t)
    t = re.sub(r'\bgoal streak\b', '1+ goals streak', t)
    t = re.sub(r'\bno (interceptions?|turnovers?|goals?|hits?)\b', r'0 \1', t)
    # Stat phrases can overlap (runs, home runs; yards, rushing yards).
    matches = []
    for key, rx in TERMS.items():
        if key == 'goalsAgainst':
            # An upcoming team name is an opponent, not part of the stat.
            rx = r'goals against(?=$| (?:in|during|for|at|on|since|from|through|per|and|vs|average)\b)'
        for m in re.finditer(rf'(?<!\w)(?:{rx})(?!\w)', t):
            matches.append((m.start(), -len(m[0]), m, key))
    pieces = []
    end = 0
    predicate = False
    for start, _, m, k in sorted(matches):
        if start < end:
            continue
        before = t[end:start]
        # 'In games played' and 'streak of games played' describe the
        # context, not a metric. Test words, not the last letters of a name.
        if (
            k == 'games'
            and m[0] == 'games played'
            and (q.get('kind') in ('streak', 'find') or q.get('_best') or re.search(r'\b(?:in|during|over)\s+$', before))
        ):
            continue
        # Keep a coordinated list in its own clause. After 'with', an
        # unquantified metric is never silently promoted to an output column.
        predicate = bool(
            has('with', before)
            or predicate
            and re.fullmatch(r'\s*and\b.*', before)
            and not has('how many|how often|what', before)
        )
        test = re.search(COND, before)
        if k in ('hat', 'dbl'):
            if test:
                raise Cannot('Use “hat tricks”, “double doubles” or “triple doubles” without another threshold.')
            q['c'].append(['goals' if k == 'hat' else 'dbl', '>=', 2 if m[0].startswith('double') else 3])
        elif test:
            n = float(test[2])
            op = OPS.get(test[1], test[1]) or ('=' if n == 0 and not test[3] else '>=')
            before = before[: test.start()]
            q['c'].append([k, op, n])
        elif predicate and re.search(r'\b(?:a|an)\s+$', before):
            if k in RATES:
                raise Cannot('Give a numeric threshold for a percentage or rate.')
            q['c'].append([k, '>=', 1])
        elif predicate and not q.get('_best'):
            raise Cannot('Give each game condition a threshold, such as 1+ blocks.')
        else:
            q['m'].append(k)
        if k in ('scores', 'scrimmageTD') and not test:
            q.setdefault('basis', 'total')
        if m[0] in ('ppg', 'apg', 'rpg', 'bpg', 'mpg', 'spg'):
            q['basis'] = 'game'
        # These spans are disjoint because matches are consumed longest first.
        q.setdefault('_terms', []).append('goals' if k == 'hat' else k)
        pieces.extend((before, '§'))
        end = m.end()
    return ' '.join((' '.join(pieces + [t[end:]])).split())


def game_intent(request, q, ranking):
    """The game noun is either the requested quantity or context for another
    stat. Venue and time are already extracted; team names are resolved too.
    Decide this once, without changing compound metrics or their thresholds.
    """
    if ranking or q.get('kind') in ('streak', 'find', 'awards'):
        return
    # An earlier metric is the subject in “points in games played at home”;
    # “games played with a point” has the metric in the predicate instead.
    subject = request.partition('§')[0]
    # Explicit 'games played' is itself a metric. Its contextual form
    # ('in games played ...') was left intact and is never a subject.
    game_subject = has(r'(?:how many|number of) games|(?<!in )games with', subject)
    if game_subject or q['m'] == ['games']:
        if set(q['m']) - {'games'} or (not q['c'] and has('with', request)):
            raise Cannot('For a game count, give a threshold such as 1+ hits.')
        q['m'] = [] if q['c'] else ['games']
    if q['m'] == ['games']:
        q['basis'] = 'total'
    if q['c'] and not q['m'] and len(q.get('players', [])) == 1:
        q['kind'] = 'count'


STAGES = {
    'group': r'group (?:stage|games?|matches)',
    'league-phase': r'league phase',
    'round-of-16': r'round of 16|last 16',
    'quarterfinals': r'quarter ?finals?',
    'semifinals': r'semi ?finals?',
    'final': r'finals?',
    'knockout': r'knockout (?:stage|rounds?|games?)',
}


def postseason(t, q, s):
    if s == 'cfb':
        # Bowl venues and the CFP overlap. A game can be in both sets;
        # including either in season totals must never double count it.
        t = t.replace('playoff national championship', 'national championship')
        if has(r'cfp|bowls?|playoffs?|postseason|post season', t):
            bowl = has('bowls?', t)
            playoff = has(r'cfp|playoffs?', t)
            include = has(
                r'(?:including|include|plus|with|regular season and) (?:the )?(?:bowls?|cfp|playoffs?|postseason|post season)',
                ' '.join(t.split()),
            )
            if has('regular season', t) and not include:
                raise Cannot('Ask for regular season only, postseason only, or both.')
            q['ty'] = 0 if include else 3
            if bowl or playoff:
                q['phase'] = 'post' if bowl and playoff else 'bowl' if bowl else 'cfp'
            return without(t, r'bowls?|cfp|playoffs?|postseason|post season|including|include|plus|regular season')
    if has(r'playoffs?|postseason|post season', t):
        q['ty'] = 3
        t = without(t, r'playoffs?|postseason|post season')
    if has('regular season', t):
        if q.get('ty') == 3 and not has('including|plus|and', t):
            raise Cannot('Choose regular season, playoffs or both.')
        q['ty'] = 0 if q.get('ty') == 3 else 2
        t = without(t, 'regular season|including|plus')
    return t


def club_clause(t):
    """Extract one complete MLB/NHL club argument, or leave the words for player resolution."""
    if OPEN and (m := re.search(r'\b(?:with|for) the ([a-z ]+?)(?= by | in |$)', t)) and m.start():
        sport = clues(t)[0] or (
            'mlb'
            if has('hits?|' + HINTS['mlb'], t)
            else 'nhl'
            if has('goals?|points?|assists?|' + HINTS['nhl'], t)
            else None
        )
        if sport in ('mlb', 'nhl'):
            try:
                club = feeds.team(sport, None, m[1])[0]
            except Cannot:
                pass
            else:
                return ' '.join((t[: m.start()] + t[m.end() :]).split()), sport, club
    return t, None, None


def scan(t):
    t, club_sport, club = club_clause(t)
    orig = t
    t = re.sub(r'^same(?: thing)?\b' if OPEN else r'^same\b', '', t).strip()
    if OPEN:
        t = re.sub(r'\bbatting avg\b', 'batting average', t)
        t = re.sub(r'\bmulti[- ](point|goal|hit|assist) games?\b', r'games with 2+ \1s', t)
    if OPEN and has('single season|in a season', t):
        t = without(t, 'all time')
    s, league = clues(t)
    q = {'m': [], 'c': []}
    if OPEN and (venue := has(r'home (?:vs|and) (?:road|away)|(?:road|away) (?:vs|and) home', t)):
        q['split'] = 'venue'
        t = without(t, venue[0])
    if (
        OPEN
        and t.count(' or ') == 1
        and not re.search(
            r'\b(?:more|less|fewer|better|worse|higher|lower) (?:than|or)|\d+ or | or (?:more|fewer|less)\b', t
        )
    ):
        t = without(t, 'more').replace(' or ', ' vs ')
    if club:
        if s and s != club_sport:
            raise Cannot('Please name the league and club together.')
        s = club_sport
        q['club'] = club
    t = intent.extract(t, q)
    if has('active (?:mlb )?(?:players|hitters)|active$', t):
        q['active'] = 1
        t = without(t, 'active (?:mlb )?(?:players|hitters)|active$')
    if circuit := circuit_name(t):
        if s != 'mlb':
            raise Cannot('Please specify the baseball league and stat.')
        q['circuit'] = 'AL' if circuit[0].startswith('a') else 'NL'
        t = ' '.join((t[: circuit.start()] + ' ' + t[circuit.end() :]).split())
    if side := has(r'(?:against|vs|off) (?:lefties|righties|(?:left|right) ?hand(?:ed pitchers?|ers?)|lhp|rhp)', t):
        q['hand'] = side[0].split()[1][0].upper()
        t = without(t, re.escape(side[0]))
    if has('march madness', t):
        t = without(t, 'march madness|mens|womens') + ' national championship'
    if has('right now|currently', t):
        t = without(t, 'right now|currently') + ' this season'
    if has('ever', t):
        t = without(t, 'ever')
        if not has('in a season|single season|career|all time', t):
            t += ' career'
    if has('leads? the league|led the league', t):
        t = without(t, 'the league')
    if has('record', t) and has('stats|statistics|averages|line|numbers', t):
        raise Cannot('Ask for the record and the stat line separately.')
    if has('wins and losses|win loss', t) and not has('record', t) and named(orig) == 'nfl':
        t = without(t, 'wins and losses|win loss') + ' record'
    if league:
        q['league'] = league
        t = take(t, COMP[league])
    if s:
        t = take(t, COMP[s])
    college = s in COLLEGE or bool(has('college|ncaa', t))
    if (
        s == 'ncaam'
        and has('college basketball', orig)
        and not has('mens?|ncaam', orig)
        and named(orig) in ('ncaaw', 'wnba')
    ):
        s = 'ncaaw'
    t = without(t, r'college|ncaa')
    if college and not s and has(HINTS['nfl'], t):
        s = 'cfb'
    if has('football', t):
        if not s:
            s = 'cfb' if college else 'nfl'
        if s in ('cfb', 'nfl'):
            t = without(t, 'football')
    if has('basketball', t) and (college or s in BASKET):
        t = without(t, 'basketball')
    if league in feeds.CUPS:
        for stage, rx in STAGES.items():
            if has(rx, t):
                if 'stage' in q:
                    raise Cannot('Choose a single tournament stage.')
                q['stage'] = stage
                t = without(t, rx)
    # A school must qualify the player, not the opponent (Kansas City,
    # Florida Panthers, etc.). Leave the full opponent for team resolution.
    subject = re.split(r'\b(?:vs|against)\b', t, maxsplit=1)[0]
    if not s and (college or has(SCHOOLS, subject)) and (named(orig) in ('nfl', 'cfb') or has(HINTS['nfl'], t)):
        s = 'cfb'
        college = True
    # Extract years that intervene between 'including' and 'playoffs'.
    t = game_window(postseason(temporal(t, q), q, s), q)
    if has('career|all time|history|lifetime', t):
        q['career'] = 1
        t = without(t, 'career|all time|history|lifetime')
    if has('season high|season low', t):
        q['_high'] = True
    if has(r'(?:single season|in a season)', t) and has('record', t) and not has('most|highest|fewest|lowest', t):
        t = without(t, 'record') + ' most'
    # 'How many assists did X record?' has a fronted stat object; keep
    # the verb for intent verification. A standalone record requests W/L.
    if has('record', t):
        prefix = t.split('record', 1)[0]
        verb = re.search(r'\brecord (?:' + QUANTITY.pattern + r')', t) or (
            has('did|does|do|has|have', prefix) and any(has(rx, prefix) for rx in TERMS.values())
        )
        if not verb:
            q['kind'] = 'qb_record'
            t = without(t, r'(?:win loss |w l |wins and losses )?record')
    t = actions(t, q)
    for k, rx in [
        ('home', 'at home|home(?! (?:runs?|run|game streak))'),
        ('away', 'away|on the road|road'),
        ('won', 'in wins|in victories|games won'),
        ('lost', 'in losses|in defeats|games lost'),
    ]:
        if has(rx, t):
            field = 'home' if k in ('home', 'away') else 'win'
            if field in q:
                raise Cannot('Choose just one home/away or result filter.')
            q[field] = int(k in ('home', 'won'))
            t = without(t, rx)
    if has('last time|first time|most recent time', t):
        q.update(kind='find', order='first' if has('first time', t) else 'last')
        t = without(t, 'last time|first time|most recent time')
    t = re.sub(
        r'\b(hitting|goal|point) streak\b',
        lambda m: '1+ ' + {'hitting': 'hits', 'goal': 'goals', 'point': 'points'}[m[1]] + ' streak',
        t,
    )
    if has('streaks?|consecutive|in a row', t):
        if has('current|active', t):
            q['order'] = 'last'
            t = without(t, 'current|active')
        q['kind'] = 'streak'
        t = without(t, 'longest|streaks?|consecutive|in a row')
    per_game = has('per game|per match', t)
    if has(
        r'per game|per match|average(?:s|d)?(?! (?:era|batting))|averaging',
        take(t, 'batting average|earned run average|goals against average'),
    ):
        q['basis'] = 'game'
        t = without(t, r'per game|per match|(?<!batting )(?<!run )(?<!against )average(?:s|d)?|averaging')
    unit = has(
        r'per (36|60|90|100|600|9|17)(?: minutes?| min| possessions?| plate appearances| pa| innings?| passes| touches| games?)?',
        t,
    )
    if unit:
        if per_game:
            raise Cannot('Choose one denominator, not two rates.')
        q['basis'] = 'poss' if 'possession' in unit[0] else 'rate'
        q['unit'] = unit[0]
        t = without(t, re.escape(unit[0]))
    if has(r'totals?(?! touchdowns?| tds?)', t):
        if 'basis' in q:
            raise Cannot('Ask for either a total or a rate.')
        q['basis'] = 'total'
        t = without(t, r'totals?(?! touchdowns?| tds?)')
    if has('pitching|as a pitcher', t):
        q['role'] = 'pitching'
        t = without(t, 'pitching|as a pitcher')
    if has('batting(?! average)|hitting(?! streak)', t):
        if 'role' in q:
            raise Cannot('Choose either batting or pitching.')
        q['role'] = 'hitting'
        t = without(t, 'batting(?! average)|hitting(?! streak)')
    if has('without garbage time|excluding garbage time|no garbage time', t):
        q['cut'] = 1
        t = without(t, 'without garbage time|excluding garbage time|no garbage time')
    for key, rx in AWARD.items():
        if has(rx, t) and (key not in ('ross', 'hart', 'norris', 'calder', 'smythe') or 'trophy' in t):
            if has(r'how many|won|win|winner|who', t) is None and key == 'title' and has('stats|yards|goals|points|hits', t):
                raise Cannot('I can count titles, not filter stats by championship games.')
            q['kind'] = 'awards'
            q['award'] = key
            t = without(t, rx)
            if has(r'(?:what|which) team', t):
                if key != 'title':
                    raise Cannot('I can name the award winner, not the team. Try asking who won the award.')
                t = without(t, r'(?:what|which) team')
            t = without(t, r'winners?|won|win|wins|awards?|times?|trophies|earned')
            break
    if has(r'in (?:a|one|a single) (?:season|year)|single season', t):
        q['per'] = 'season'
        t = without(t, r'in (?:a|one|a single) (?:season|year)|single season')
    if has(r'in (?:one|a|a single) (?:game|match)|single game', t):
        q['per'] = 'game'
        t = without(t, r'in (?:one|a|a single) (?:game|match)|single game')
    # Protect numeric operators before looking for ranking words.
    t = re.sub(r'\bat least (?=\d)', '>= ', t)
    t = re.sub(r'\bat most (?=\d)', '<= ', t)
    if m := has(r'(?:top|bottom) (\d+|' + '|'.join(NUMBERS) + ')', t):
        q['limit'] = int(NUMBERS.get(m[1], m[1]))
        t = without(t, re.escape(m[0]))
        if 'bottom' in m[0]:
            q['low'] = 1
    if m := has(r'(' + ORD + r'|\d+(?:th|nd|st|rd)) (?:most|fewest|highest|lowest|best)', t):
        q['rank'] = ORDINALS.get(m[1]) or int(m[1][:-2])
        t = without(t, m[1])
    direction = r'most|highest|best|fewest|lowest|least|worst|high|low'
    ranking = r'leaders?|leading|leads?|led|top|leaderboard|' + direction
    if m := has(ranking, t):
        if q.get('per') == 'season' and has('leaders?|leaderboard', t):
            q.setdefault('limit', 10)
        words = set(re.findall(rf'\b(?:{direction})\b', t))
        if len(words) > 1:
            raise Cannot('Please choose just one ranking direction.')
        q['_best'] = next(iter(words), m[0])
        t = without(t, ranking)
    if q.get('_best') in ('fewest', 'lowest', 'least', 'low', 'worst'):
        q['low'] = 1
    if m := has(r'(' + '|'.join(POSITION) + r')s?', t):
        position = POSITION[m[1]]
        if position in ('pitching', 'hitting'):
            if q.get('role', position) != position:
                raise Cannot('Choose a hitter or a pitcher, not both.')
            q['role'] = position
        else:
            q['position'] = position
        t = without(t, re.escape(m[0]))
    if m := has(r'(?:at |for )?(' + SCHOOLS + r')', re.split(r'\b(?:vs|against)\b', t, maxsplit=1)[0]):
        before = t[: m.start()].strip()
        if not has(r'(?:vs|against)(?: the)?$', before) and (s in COLLEGE or college or not s and not team_hint(t)[0]):
            q['club'] = m[1]
            t = without(t, re.escape(m[0]))
            college = True
    if q.get('kind') != 'awards':
        request = stats(t, q)
        q['_request'] = request
        t = without(request.replace('§', ' '), 'number of')
        if has('games?', request):
            t = without(t, 'play')
    if has('or|except|excluding|without|not|but|other than|only when|unless', t):
        raise Cannot('I can’t safely apply that exception or alternative yet.')
    # Keep vs until we know whether it names a team or a second player.
    t, q['_uses'] = intent.subjects(t)
    names = re.split(r'\bvs\b|\bagainst\b', t)
    return {
        **q,
        'names': [n.strip() for n in names if n.strip()],
        '_hint': s,
        '_college': college,
        '_against': bool(has('against', t)),
        '_opponent': bool(has('vs|against', t)),
    }


def followup(t):
    return bool(
        re.match(r'^(?:what about|how about|and|his|her|their|same|just|only|how many of those)\b', t)
        or re.match(r'how many (?:tds?|touchdowns?)\b', t)
        or t.endswith(' instead')
    )


# Only a plain, single-player stat can be continued. Each column is a
# change; K keeps the old field (conflicts refuse), R replaces the entire
# group, C clears, D clears a denominator that would divide by itself.
# Anything not listed, including split and threshold fields, must be restated.
# Columns in order: player, stat, season, rate.
FOLLOW_FIELDS = {
    'sport': 'KKKK',
    'league': 'KKKK',
    'role': 'KKKK',
    'stated': 'KKKK',
    'kind': 'KKKK',
    'ty': 'KKKK',
    'c': 'KKKK',
    'split': 'KKKK',
    'club': 'NNNN',
    'players': 'RKKK',
    'm': 'KRKK',
    'year': 'KKRK',
    'rookie': 'KKRK',
    'nth': 'KKRK',
    'career': 'KKRK',
    'basis': 'KDKR',
    'unit': 'KDKR',
    'followed': 'CCCC',
    # Explicit new filters only. They are never silently carried onward.
    'home': 'NNNN',
    'win': 'NNNN',
    'first': 'NNNN',
    'last': 'NNNN',
    'opp': 'NNNN',
    'oppname': 'NNNN',
    'month': 'NNNN',
    'calendar_year': 'NNNN',
    'date': 'NNNN',
    'since': 'NNNN',
    'until': 'NNNN',
    'cut': 'NNNN',
}


def denominator(q):
    basis = q.get('basis')
    if basis == 'game':
        return 'games'
    if basis == 'poss':
        return 'possessions'
    if basis == 'rate':
        unit = q.get('unit', '').removeprefix('per ').split()
        if not unit:
            raise Cannot('Please repeat the player, stat and rate together.')
        return {
            '36': 'minutes',
            '60': 'minutes',
            '90': 'minutes',
            '600': 'plateAppearances',
            '9': 'outs',
            '17': 'games',
            '100': 'touches' if 'touches' in unit else 'passingAttempts',
        }.get(unit[0])


def merge_followup(prev, new):
    old = check(prev)
    refuse = 'Please repeat the player, stat and filters in one question.'
    changed = {k: v for k, v in new.items() if v not in (None, []) and k not in ('sport', 'league')}
    if old['sport'] != new['sport'] or old.get('league') != new.get('league'):
        raise Cannot(refuse)
    if old['kind'] == 'leaders' and changed and changed.keys() <= {'m', 'year', 'basis', 'position', 'role'}:
        if old.keys() & {'career', 'per'}:
            raise Cannot(refuse)
        # Only stated constraints survive a metric change. Direction, role
        # and basis are inferred again below, just as on a fresh question.
        stated = set(old.get('stated', []))
        if 'm' in changed and changed['m'] != old['m']:
            for key in {'low', 'role', 'position', 'basis'} - stated:
                old.pop(key, None)
        stated.update(changed.keys() & {'role', 'position', 'basis'})
        if stated:
            old['stated'] = sorted(stated)
        return {**old, **changed, 'followed': 1}
    if changed.keys() == {'c'} and old['kind'] == 'stat' and not old['c']:
        return {**old, **changed, 'followed': 1}
    if old['kind'] in ('stat', 'count', 'best', 'streak', 'find', 'compare') and changed.keys() == {'year'}:
        if old.keys() & {'month', 'date', 'from_year', 'to_year', 'since', 'until', 'calendar_year'}:
            raise Cannot(refuse)
        return {**{k: v for k, v in old.items() if k not in ('career', 'rookie', 'nth')}, **changed, 'followed': 1}
    if changed.keys() == {'win'} and old['kind'] == 'stat':
        return {**old, **changed, 'followed': 1}
    if changed.keys() == {'split'} and old['kind'] == 'stat':
        return {**old, **changed, 'followed': 1}
    if old['kind'] == 'stat' and 'm' in changed and changed['m'] != old['m']:
        for key in {'position', 'role', 'low'} - set(old.get('stated', ())):
            old.pop(key, None)
    if old['kind'] == 'stat' and 'players' in changed and changed['players'] != old['players']:
        old.pop('club', None)
    if old['kind'] != 'stat' or old['c'] or (old.keys() | new.keys()) - FOLLOW_FIELDS.keys():
        raise Cannot(refuse)
    # A continuation changing only the venue or the season type keeps its
    # original selection, including a last-N window. A dated December can
    # be replaced by the playoffs for that season, not December playoffs.
    if (
        not new.get('m')
        and not new.get('c')
        and new.keys() <= {'m', 'c', 'sport', 'league', 'home', 'ty'}
        and new.keys() & {'home', 'ty'}
    ):
        if new.get('sport') != old['sport'] or new.get('league') != old.get('league'):
            raise Cannot(refuse)
        if 'ty' in new and old.get('calendar_year'):
            old['year'] = current(old['sport'], old.get('league'), dt.date(old.pop('calendar_year'), old.pop('month'), 15))
        return {**old, **{k: new[k] for k in ('home', 'ty') if k in new}, 'followed': 1}
    if not new.get('m'):
        new.pop('m', None)
    period = new.keys() & {'year', 'career', 'rookie', 'nth', 'calendar_year', 'date', 'since', 'until'}
    change = ('players' in new, 'm' in new, bool(period), 'basis' in new)
    if not any(change) and not any(FOLLOW_FIELDS[k] == 'NNNN' for k in new):
        raise Cannot(refuse)
    metrics = set(new.get('m', []))
    clear_rate = bool(metrics) and not change[3] and (metrics <= RATES or denominator(old) in metrics)
    result = {}
    for key, policy in FOLLOW_FIELDS.items():
        actions = {action for action, changed in zip(policy, change) if changed}
        if policy == 'NNNN' and key in old:
            raise Cannot(refuse)
        if 'R' in actions or policy == 'NNNN':
            if key in new:
                result[key] = new[key]
        elif 'C' in actions or ('D' in actions and clear_rate):
            continue
        else:
            if key in new and new[key] != old.get(key):
                raise Cannot(refuse)
            if key in old:
                result[key] = old[key]
    return {**result, 'followed': 1}


def ambiguity(first, explicit):
    # Search results can contain exact namesakes, and IDs are not global.
    if explicit or first['sport'] not in ('nfl', 'wnba'):
        return []
    linked = sports.college(first)
    return [linked] if linked else []


def previous_player(name, prev):
    """A previous surname is an identity hint, not permission to reuse filters."""
    if not prev or prev.get('sport') not in LABELS or not isinstance(prev.get('players'), list):
        return None
    hits = []
    for pid in prev['players'][:2]:
        if not isinstance(pid, str) or not re.fullmatch(r'\d{1,10}', pid):
            continue
        b = sports.bio(prev['sport'], pid)
        if fold(name) in (fold(b['name']), fold(b.get('last') or '')):
            hits.append(dict(sport=prev['sport'], id=pid, name=b['name']))
    return hits[0] if len(hits) == 1 else None


def played(person):
    sport, pid = person['sport'], person['id']
    return sports.cache(f'seasons/{sport}/{pid}', lambda: sports.seasons(sport, pid, sports.bio(sport, pid)), 21600)


def subject_intent(t, parts):
    names = parts.get('names', [])
    subject = bool(names) and not (len(names) == 1 and parts.get('_opponent') and not parts.get('hand'))
    generic = has('stats?|statistics|numbers|statline', t) and not has('^same', t)
    complete = subject and bool(
        parts.get('_terms')
        or parts.get('kind')
        or generic
        or (len(names) > 1 and not followup(t))
        or parts.keys() & {'last', 'first', 'rookie', 'career'}
    )
    return subject, complete


# Keys at the scan boundary, before e.g. soccer assists become goalAssists.
BALL_STATS = set(
    'fgp ts efg threep three ftp ft minutes points _scoring assists rebounds blocks steals turnovers dbl clutch'.split()
)
FOOT_STATS = set(
    'passingYards passingTouchdowns scoredTD scores scrimmageTD passingAttempts completions rushingYards rushingTouchdowns rushingAttempts receivingYards receivingTouchdowns scrimmage ypa ypr ypc ypt completion rating sacks interceptions receptions receivingTargets totalTackles soloTackles passesDefended fumblesForced fumblesLost _yards _td fgp'.split()
)
STAT_KEYS = {
    **dict.fromkeys(BASKET, BALL_STATS),
    **dict.fromkeys(('nfl', 'cfb'), FOOT_STATS),
    'mlb': set(
        'avg ops obp slg era whip homeRuns stolenBases caughtStealing strikeOuts baseOnBalls atBats plateAppearances hits earnedRuns rbi runs doubles triples saves wins losses steals _scoring'.split()
    ),
    'nhl': set(
        'gaa svp goalsAgainst shutouts plusMinus powerPlayGoals powerPlayPoints gameWinningGoals pim saves wins losses shots goals assists points _scoring hat'.split()
    ),
    'soccer': set(
        'penaltyKickGoals saves goalsAgainst shotsOnTarget shots nonPenalty goals yellowCards redCards cleanSheet assists minutes _scoring hat'.split()
    ),
}


def shared_surname(name, prev, parts):
    """A complete question can consult the prior player only for a bare surname."""
    if (
        ' ' in name
        or not prev
        or parts.get('_opponent')
        or parts.get('c')
        or parts.get('_best')
        or not parts.get('m')
        or parts.keys()
        & {
            'first',
            'last',
            'career',
            'basis',
            'home',
            'split',
            'ty',
            'month',
        }
    ):
        return None
    try:
        sport = prev.get('sport')
        if not sport or sport not in LABELS:
            return None
        if not set(parts['m']) <= STAT_KEYS[sport] | {'games'}:
            return None
        p = context_player(name, prev)
        if not p or fold(p['name']).split()[-1] != fold(name):
            return None
        bounds = {parts[k] for k in ('from_year', 'to_year', 'calendar_year') if k in parts}
        for k in ('date', 'since', 'until'):
            if k in parts:
                bounds.add(current(sport, prev.get('league'), dt.date.fromisoformat(parts[k])))
        if bounds and not bounds <= set(map(int, played(p))):
            return None
        period = {k: parts[k] for k in ('_season', '_relative', 'league') if k in parts}
        if period:
            time_scope(period, p['sport'])
            year = period.get('year')
            if not year:
                return None
            if year not in map(int, played(p)):
                return None
        return p
    except Cannot:
        return None


def context_player(name, prev):
    """The router and reader must agree on a surname shared by two sports."""
    try:
        if person := previous_player(name, prev):
            return person
        if not isinstance(prev, dict) or prev.get('sport') not in LABELS:
            return None
        p = choose(name, prev['sport'], prev['sport'] in COLLEGE)
        # Do not let an empty provider stub for a namesake steal an NBA question.
        return p if played(p) else None
    except Exception:
        return None


def season_text(t, prev):
    """Substitute only the date reference, not the subject or metrics."""
    if prev.get('year'):
        return re.sub(r'\bthat (?:year|season)\b', words.season(prev, prev['year']).removeprefix('the season that began in '), t)
    return t


def follow_parts(t, prev):
    """Sparse edits to a checked question. Display labels are never parser input."""
    kind, sport = prev.get('kind'), prev['sport']
    short = without(t, r'^(?:what about|how about|and|only|just)(?: the)?')
    if kind == 'awards' and not prev.get('players') and prev.get('year'):
        if prev.get('circuit') and (m := re.fullmatch(r'(?:who won it in (?:the )?)?(al|nl)', short)):
            return {'circuit': m[1].upper()}
        if prev.get('award') == 'title' and t in ('who did they beat', 'who did they defeat', 'who did they play'):
            return {}
        if followup(t):
            for key in feeds.AWARDS.get(sport, {}):
                if key in AWARD and re.fullmatch(AWARD[key], short):
                    return {'award': key}
    if kind == 'record' and followup(t) and short:
        try:
            team = feeds.team(sport, prev.get('league'), sports_teams.short_team(short, sport == 'soccer'))[0]
        except Cannot:
            return None
        return {'team': team}
    if re.fullmatch(r'(?:only|just) in (?:wins|losses)', t):
        if kind != 'stat':
            raise Cannot('Please give the player and stat together.')
        return {'win': int(t.endswith('wins'))}
    if m := re.fullmatch(r'how many did (.+) have', t):
        if kind not in ('count', 'find', 'streak', 'stat', 'best'):
            raise Cannot('Please give the player and stat together.')
        player = choose(m[1], sport, sport in COLLEGE)
        return {'players': [str(player['id'])], 'kind': 'count' if kind in ('count', 'find', 'streak') else 'stat'}
    if t.endswith(' too'):
        if kind != 'stat':
            raise Cannot('Please give the player and stat together.')
        extra = scan(t[:-4])
        # 'Total touchdowns' is a metric, not a request to change the
        # existing per-game denominator. scan supplies an implicit total.
        if extra['m'] in (['scores'], ['scrimmageTD']) and extra.get('basis') == 'total':
            extra.pop('basis')
        if (
            not extra['m']
            or extra['names']
            or extra['c']
            or extra.get('_hint') not in (None, sport)
            or any(not k.startswith('_') and k not in ('names', 'm', 'c') for k in extra)
        ):
            raise Cannot('Please give the additional stat on its own.')
        return {'m': extra['m']}
    return None


def apply_parts(t, prev, parts):
    q = check(prev)
    if 'players' in parts:
        for key in ('club', 'order', 'limit', 'low', 'position', 'role', 'rank', 'per', 'stated'):
            q.pop(key, None)
    if 'm' in parts:
        # Resolve only the new tokens. Even an already resolved 'scores'
        # must not be reinterpreted using a verb in the new question.
        for key in {'role', 'position', 'low'} - set(q.get('stated', ())):
            q.pop(key, None)
    q.update(parts, followed=1)
    if q['kind'] in LIVE | {'awards'}:
        return check(q), []
    return finish(t, q, terms=parts.get('m', []), prev=prev, append='m' in parts)


def long_kick(t):
    return re.fullmatch(
        r'(?:(?:who (?:made|kicked)|what (?:was|is)|the|nfl) )*longest (?:made )?field goal(?: ever| of all time| in (?:the )?nfl(?: history)?| in history)?',
        t,
    )


def comparison_player(t, prev):
    # “vs” alone can replace an opponent or introduce another player.
    if prev.get('kind') != 'stat' or not re.fullmatch(r'vs [a-z][a-z .-]+', t):
        return None
    name = t[3:]
    if ' ' not in name:
        return None
    player = context_player(name, prev)
    return player if player and fold(player['name']) == name else None


def parse(text, prev=None):
    if not isinstance(text, str) or len(text) > 300:
        raise Cannot('Please keep the question under 300 characters.')
    t = clean(text)
    if not t:
        raise Cannot('Ask about a player, team, or league.')
    context = isinstance(prev, dict) and prev.get('sport') in LABELS
    season_ref = context and has('that year|that season', t) and prev.get('year')
    if context:
        t = season_text(t, prev).removeprefix('now ')
        if (patch := follow_parts(t, prev)) is not None:
            return apply_parts(t, prev, patch)
    t = team_request(t, prev) or t
    if long_kick(t):
        return dict(sport='nfl', kind='kick_record'), []
    if context and (other := comparison_player(t, prev)):
        base = check(prev)
        base.pop('stated', None)
        return dict(base, kind='compare', players=[*base['players'], str(other['id'])], followed=1), []
    if context:
        short = without(t, r'^(?:what about|how about|same for|and|only|just)(?: the)?')
        if short in (
            'the season after',
            'season after',
            'next season',
            'season before',
            'the season before',
            'year before',
            'year after',
        ) and prev.get('year'):
            # The stored year already identifies the edition, not the final.
            target = prev['year'] + (-1 if 'before' in short else 1)
            if prev.get('kind') in ('standings', 'record', 'leaders', 'awards') and not prev.keys() & {
                'date',
                'career',
                'per',
            }:
                return dict(check(prev), year=target), []
            short = t = str(target)
        if prev.get('kind') in ('standings', 'record', 'leaders', 'awards'):
            if prev.get('kind') == 'leaders' and short in ('nl', 'al') and prev.get('circuit'):
                return dict(check(prev), circuit=short.upper()), []
            period = {'league': prev['league']} if prev.get('league') else {}
            date_words = without(short, r'^for(?: the)?')
            if (
                not teams.period(date_words, period, prev['sport'], prev['kind'] == 'awards', temporal, time_scope)
                and 'year' in period
                and not period.keys() - {'year', 'league'}
                and not prev.keys() & {'date', 'career', 'per'}
            ):
                return dict(check(prev), year=period['year']), []
    if score := scores.parse(t, clues(t)[0], ENABLED):
        return score, []
    if special := teams.special(t, *clues(t), COMP, SCHOOLS, team_hint, temporal, time_scope):
        return special, []
    if live := parse_live(t):
        return live, []
    if isinstance(prev, dict) and prev.get('sport') in LABELS:
        if re.fullmatch(r'(?:just|only) (?:the )?(?:home|away|road) (?:ones|games)', t):
            t = 'what about ' + ('at home' if 'home' in t else 'on the road')
        if re.fullmatch(r'how many of those (?:were )?on the power play', t):
            previous = prev.get('m')
            if prev['sport'] != 'nhl' or previous not in (['points'], ['goals']):
                raise Cannot('Please specify power-play goals or points.')
            t = 'what about total power play ' + previous[0]
        if (
            re.match(r'how many (?:tds?|touchdowns?)\b', t)
            and (parts := scan(t))['m'] == ['_td']
            and not parts['names']
            and not has('throw|threw|thrown|passes|passing|rush|rushing|receiving|scored|score', t)
        ):
            old = prev.get('m', [])
            play = next((p for p in ('rushing', 'passing', 'receiving') if old == [p + 'Yards']), None)
            t = (
                'what about how many '
                + (play + ' ' if play else '')
                + 'touchdowns'
                + re.sub(r'^how many (?:tds?|touchdowns?)\b', '', t)
            )
    if has('starts?|starting|benched|bench|starts only', t):
        raise Cannot('Starts and bench appearances can’t be separated in this feed.')
    # Preserve the boundary in “compare A and B”; don't split two stats.
    if has('compare|between|comparison', t) and ' and ' in t and not has('vs|against', t):
        t = t.replace(' and ', ' vs ', 1)
    q = scan(t)
    subject, complete = subject_intent(t, q)
    prior = None
    if context and subject and not q['_hint'] and not q['_college']:
        if season_ref and len(q['names']) == 1 and q['m'] and set(q['m']) <= STAT_KEYS[prev['sport']]:
            candidate = context_player(q['names'][0], prev)
            if candidate and candidate['sport'] == prev['sport'] and prev['year'] in map(int, played(candidate)):
                prior = candidate
                if prev.get('league'):
                    q.setdefault('league', prev['league'])
        elif not complete:
            prior = context_player(q['names'][0], prev)
        elif len(q['names']) == 1:
            prior = shared_surname(q['names'][0], prev, q)
    names = q.pop('names')
    s = q.pop('_hint')
    college = q.pop('_college')
    hint = next((k for k, v in HINTS.items() if has(v, t)), None)
    against = q.pop('_against')
    opponent = q.pop('_opponent')
    best = q.pop('_best', None)
    high = q.pop('_high', False)
    request = q.pop('_request', '')
    terms = q.pop('_terms', [])
    uses = q.pop('_uses', set())
    # Save exactly what scan consumed. A later inference may add a field,
    # but it cannot discard an explicit request (including an empty stat list).
    obligations = {k: v for k, v in q.items() if not k.startswith('_') and k not in ('m', 'c', 'club', 'role', 'kind')}
    if q.get('kind') == 'qb_record':
        obligations['kind'] = 'qb_record'
    if len(names) > 2:
        raise Cannot('Compare at most two players.')
    if not names and college and not s:
        raise Cannot('Which college sport do you mean?')
    alts = []
    if not names and q['c'] and not (context and prev.get('kind') == 'stat' and has(r'^(?:with|in games with)', t)):
        raise Cannot('I can count games matching a threshold for one named player, not an entire league.')
    # Resolve dates, conditions and player changes before treating the
    # argument of “for” or “with” as a club name.
    if (
        context
        and prev.get('kind') == 'stat'
        and prev['sport'] == 'mlb'
        and len(names) == 1
        and not prior
        and not complete
        and (m := re.fullmatch(r'(?:only |just )?(?:with|for) (?:the )?(.+)', t))
    ):
        club = feeds.team('mlb', None, m[1])[0]
        return dict(check(prev), club=club, followed=1), []
    bare = (
        not s
        and (not names or opponent and len(names) == 1)
        and not best
        and not q.keys() & {'rank', 'limit', 'award'}
        and bool(terms or opponent or q.keys() & {'_season', '_relative', 'home', 'ty', 'split', 'basis', 'win'})
    )
    continuing = not complete and (followup(t) or bare or prior is not None) and context
    if not continuing and not complete and has('^same', t):
        raise Cannot('Please repeat the player, season and stat to compare.')
    if continuing:
        if college and prev['sport'] not in COLLEGE:
            raise Cannot('Please name the college competition in a new question rather than switching leagues mid-question.')
        if best or q.keys() & {'award', 'rank', 'limit'} or s and s != prev['sport']:
            raise Cannot('Please repeat the player, stat and league for that question.')
        s = prev['sport']
        college = s in COLLEGE
        if prev.get('league'):
            q.setdefault('league', prev['league'])
        # An explicit opponent is a filter, not a second requested player.
        # Consume it before checking whether the subject is named or inherited.
        if opponent and names:
            rival = feeds.team(s, q.get('league'), names.pop())
            q.update(opp=rival[2], oppname=rival[0])
        if len(names) > 1:
            raise Cannot('Please repeat both players for a comparison.')
    if (opponent or has('compare|comparison', t)) and len(names) < 2 and not q.keys() & {'opp', 'hand'}:
        raise Cannot('Name both players, or a player and an opponent.')
    if names:
        if has('best season|worst season|greatest season', t):
            raise Cannot('I can rank single games, not seasons. Try a season high in one stat.')
        explicit = s or college
        first = prior or choose(names[0], s, college, hint)
        if first['sport'] == 'nba' and not explicit and q.get('_season'):
            linked = sports.college(first)
            if linked and (q['_season'][1] or q['_season'][0]) in sports.seasons(linked['sport'], linked['id'], {}):
                first = linked
        if first['sport'] == 'nfl' and not explicit and q.get('_season'):
            year = q['_season'][0]

            pro = played(first)
            if pro and year < min(map(int, pro)):
                # Decide which season the subject played before resolving
                # “vs” as an opponent or a second player in that league.
                linked = sports.college(first)
                if linked and year in played(linked):
                    first = linked
                    if has('playoffs?', t) and q.get('ty') == 3:
                        q['phase'] = 'cfp'
        s = first['sport']
        if s not in LABELS:
            raise Cannot('Please choose two players from the same league.')
        q['players'] = [str(first['id'])]
        if len(names) > 1:
            if s == 'soccer' and not q.get('league'):
                _, club_league = team_hint(names[1])
                if club_league:
                    q['league'] = club_league
            try:
                rival = feeds.team(s, q.get('league'), names[1]) if s != 'soccer' or q.get('league') else None
            except Cannot:
                rival = None
            if rival:
                q['opp'] = rival[2]
                q['oppname'] = rival[0]
            else:
                second = choose(names[1], s, college or s in COLLEGE, hint)
                if against and not has('vs|compare', t):
                    raise Cannot('For a head-to-head filter, ask about a team. Use “vs” to compare two players.')
                q['players'].append(str(second['id']))
        game_intent(request, q, best or q.get('limit'))
        if not q.get('kind'):
            if len(q['players']) == 2:
                if best:
                    raise Cannot('Ask for a comparison without ranking the games.')
                q['kind'] = 'compare'
            elif best or q.get('limit'):
                q['kind'] = 'best'
            else:
                q['kind'] = 'stat'
        alts = ambiguity(first, explicit or len(names) > 1)
    elif continuing:
        game_intent(request, q, best)
    elif best or q.keys() & {'rank', 'limit'}:
        q['kind'] = 'leaders'
        s = s or hint or ('nhl' if q.get('position') == 'goalie' else None)
        if not s and q.get('per') == 'season' and q['m'] == ['saves']:
            s = 'mlb'
    elif q.get('award'):
        s = s or hint
    elif not continuing:
        raise Cannot('Name a player, or ask for the league leaders in one stat.')
    if not s:
        raise Cannot('Name the sport or league so I can choose the right records.')
    q['sport'] = s
    if q.get('m') and not q.get('basis') and has('how many|number of', t) and q.get('kind', 'stat') in ('stat', 'compare'):
        q['basis'] = 'total'
    time_scope(q, s)
    if q.get('kind') == 'leaders' and s in BASKET and has('most|highest', t):
        q.setdefault('basis', 'total')
    if continuing:
        q = merge_followup(prev, q)
    elif q['kind'] == 'stat' and 'role' in q:
        q['stated'] = ['role']
    elif q['kind'] == 'leaders':
        stated = sorted(q.keys() & {'role', 'position', 'low', 'basis'})
        if stated:
            q['stated'] = stated
    if high and 'year' not in q:
        q['year'] = current(s, q.get('league'))
    if q.get('club') and (not continuing or q['club'] != prev.get('club')):
        club = feeds.team(s, None, q['club'])
        q['club'] = club[0] if s == 'mlb' else club[2]
    return finish(t, q, terms, prev if continuing else None, best, obligations, uses, alts)


def finish(t, q, terms, prev=None, best=None, obligations=None, uses=frozenset(), alts=None, append=False):
    """Resolve new stat tokens, derive league-specific roles and verify intent."""
    s = q['sport']
    obligations = obligations or {}
    if q['kind'] == 'leaders' and (q.get('career') or q.get('per') == 'season') and 'year' in q:
        raise Cannot('Choose a career leaderboard or one season, not both.')
    bio = sports.bio(s, q['players'][0]) if q.get('players') else {}
    pos = bio.get('pos')

    if (
        s == 'mlb'
        and q['kind'] == 'stat'
        and not q['m']
        and not q['c']
        and q.get('basis') == 'game'
        and has('average', t)
        and not has('per game|averages|averaged|averaging', t)
        and 'hitting' in bio.get('roles', [])
        and q.get('role') != 'pitching'
    ):
        q['m'] = ['avg']
        q['basis'] = 'total'
        terms = ['avg']
        obligations.pop('basis', None)
    quarterback = pos == 'QB' or q.get('position') == 'qb'
    if s in ('nfl', 'cfb') and q['kind'] == 'compare' and '_td' in q['m']:
        # A mixed-position comparison uses the same definition for both,
        # independent of which player the user happened to name first.
        quarterback = quarterback and sports.bio(s, q['players'][1]).get('pos') == 'QB'
    # Mask complete stat phrases first: the noun in 'touchdown passes'
    # and 'scored' in 'touchdowns scored' cannot modify a second metric.
    verbs = without(t, '|'.join(details.TOUCHDOWNS[k][0] for k in ('passingTouchdowns', 'scoredTD')))
    passing_only = has(r'throw|threw|thrown|passes', verbs)
    scored_only = has('score|scored', verbs)
    split_qb = quarterback and not passing_only and '_td' in q['m'] and q['kind'] in ('stat', 'compare') and not scored_only

    def resolve(k):
        if k in ('_td', 'scores') and s in ('nfl', 'cfb') and q.get('players'):
            if passing_only and scored_only:
                raise Cannot('Please separate touchdowns scored from touchdown passes.')
            if passing_only:
                return 'passingTouchdowns'
            if scored_only:
                return 'scoredTD'
            if k == 'scores':
                return k
            if quarterback:
                return 'scores' if q['kind'] == 'best' else 'passingTouchdowns'
            return 'scoredTD'
        if k in ('_yards', '_td'):
            stem = (
                'passing'
                if pos == 'QB' or q.get('position') == 'qb'
                else 'receiving'
                if pos in ('WR', 'TE') or q.get('position') == 'wr'
                else 'rushing'
                if pos in ('RB', 'FB', 'HB') or q.get('position') == 'rb'
                else None
            )
            if not stem:
                raise Cannot('Do you mean passing, rushing, or receiving?')
            return stem + ('Yards' if k == '_yards' else 'Touchdowns')
        if s == 'mlb' and k == 'steals':
            return 'stolenBases'
        if k == '_scoring':
            if s == 'mlb':
                return 'runs'
            return 'totalGoals' if s == 'soccer' else 'goals' if s == 'nhl' and has('scored|score', t) else 'points'
        if s == 'soccer':
            if k == 'points':
                raise Cannot('Soccer points are not goals. Try league standings for team points or ask for goals.')
            return {
                'goals': 'totalGoals',
                'shots': 'totalShots',
                'assists': 'goalAssists',
                'svp': 'sv',
                'goalsAgainst': 'goalsConceded',
            }.get(k, k)
        if k == 'fgp' and s in ('nfl', 'cfb'):
            return 'fgp'
        return k

    inherited = prev is not None and not append and not terms
    if not inherited:
        q['m'] = list(dict.fromkeys(resolve(k) for k in q['m']))
    if append:
        q['m'] = list(dict.fromkeys([*prev['m'], *q['m']]))
    if split_qb and 'rushingTouchdowns' not in q['m']:
        q['m'].append('rushingTouchdowns')
    if not prev or q['c'] != prev.get('c'):
        q['c'] = [[resolve(k), op, n] for k, op, n in q['c']]
    if s == 'mlb' and 'role' not in q and q.get('players'):
        common = set(bio['roles'])
        for pid in q['players'][1:]:
            common.intersection_update(sports.bio(s, pid)['roles'])
        if len(common) == 1 and (len(q['players']) == 2 or 'strikeOuts' in q['m']):
            q['role'] = next(iter(common))
        elif len(common) > 1 and set(q['m'] + [c[0] for c in q['c']]) == {'strikeOuts'}:
            raise Cannot('For a two-way player, specify batting or pitching strikeouts.')
    if s == 'mlb' and 'role' not in q:
        fields = set(q['m']) | {c[0] for c in q['c']}
        if fields & {'era', 'whip', 'wins', 'losses', 'saves', 'earnedRuns'} or fields & {'strikeOuts'} and not bio:
            q['role'] = 'pitching'
        elif fields & {'ops', 'avg', 'slg', 'obp', 'rbi', 'homeRuns', 'stolenBases', 'caughtStealing'}:
            q['role'] = 'hitting'
        elif pos == 'P':
            q['role'] = 'pitching'
        elif fields & {'strikeOuts'} and bio.get('roles') == ['hitting']:
            q['role'] = 'hitting'
    if q['kind'] == 'best' and not q['m'] and s in BASKET | {'nhl'}:
        q['m'] = ['points']
    if best in ('best', 'worst') and q['m'] and q['m'][0] in ('era', 'whip', 'gaa', 'losses', 'turnovers', 'goalsAgainst'):
        q['low'] = int(best == 'best')
    if q['kind'] == 'leaders':
        if not q.get('year'):
            q['year'] = current(s, q.get('league'))
        q.setdefault('basis', 'game' if s in BASKET and not q.get('career') else 'total')
    if q.get('career') and q['m'] and not q.get('basis') and not q.get('c'):
        q['basis'] = 'total'
    if (
        q['kind'] == 'leaders'
        and q['m']
        and q['m'][0] in ('era', 'whip', 'gaa')
        and best not in ('highest', 'most', 'worst')
    ):
        q['low'] = 1
    q.setdefault('ty', 0 if s in COLLEGE else 2)
    evidence = {resolve(term) for term in terms}
    actual = set(q['m']) | {c[0] for c in q['c']}
    if q['kind'] in ('count', 'streak', 'find'):
        actual.add('games')
    if evidence - actual or any(q.get(key) != value for key, value in obligations.items()):
        raise Cannot('I couldn’t preserve every requested stat and filter. Please ask for one breakdown at a time.')
    if split_qb:
        evidence.add('rushingTouchdowns')
    if prev is not None:
        evidence.update(prev.get('m', []))
        evidence.update(c[0] for c in prev.get('c', []))
    check_intent(t, q, evidence)
    intent.verify(q, uses)
    return (check(q) if prev is not None else q), alts or []


def check_intent(t, q, evidence):
    """Fail closed when the completed query no longer says what the user asked."""
    k = q['kind']
    if k == 'awards':
        return
    for date in DATE_PHRASE.finditer(t):
        if date[1] in (None, 'and') and not (date[1] == 'and' and 'since' in q) and 'date' not in q:
            raise Cannot('Please specify one exact date or give both ends of a date range.')
    if has('including|include', t) and q['ty'] != 0:
        raise Cannot('Ask for the regular season plus the postseason to include both.')
    if has('^when', t) and k not in ('find', 'count'):
        raise Cannot('Ask for the first time, the last time, or the games matching a threshold.')
    if (
        has('how often', t)
        and k not in ('count', 'streak')
        and not (k == 'stat' and q['m'] and has('|'.join(ACTIONS.values()), t))
    ):
        raise Cannot('For a frequency, specify games with a threshold, such as 20+ points.')
    if (
        has('games played', t)
        and not has('(?:in|during|over) games played', t)
        and k not in ('count', 'find', 'streak')
        and 'games' not in q['m']
    ):
        raise Cannot('I can count games played, not rank appearances as a single-game stat.')
    if has('games?|appearances', t):
        evidence.add('games')
    if k == 'best' and has('career high|season high|season low|career low', t):
        evidence.add('points')
    if (set(q['m']) | {c[0] for c in q['c']}) - evidence:
        raise Cannot('Please name the stat explicitly so I can verify what to count.')


FIELDS = {
    'game_no',
    'stated',
    'active',
    'rival',
    'split',
    'hand',
    'circuit',
    'sport',
    'kind',
    'phase',
    'stage',
    'players',
    'role',
    'position',
    'm',
    'c',
    'ty',
    'league',
    'career',
    'year',
    'rookie',
    'nth',
    'from_year',
    'to_year',
    'calendar_year',
    'month',
    'dow',
    'date',
    'until',
    'since',
    'first',
    'last',
    'home',
    'win',
    'opp',
    'oppname',
    'club',
    'basis',
    'unit',
    'cut',
    'rank',
    'limit',
    'low',
    'order',
    'per',
    'group',
    'team',
    'explicit',
    'award',
    'followed',
}
PROPS = {
    'first',
    'last',
    'home',
    'win',
    'opp',
    'club',
    'month',
    'dow',
    'calendar_year',
    'date',
    'since',
    'until',
    'from_year',
    'to_year',
    'rookie',
    'nth',
    'cut',
}
UNITS = {
    'qb': '100 passes',
    'skill': '100 touches',
    'defense': '17 games',
    'kicker': '17 games',
    'hitting': '600 pa',
    'pitching': '9 innings',
    'skater': '60 min',
    'goalie': '60 min',
    'field': '90 min',
    'keeper': '90 min',
    'basketball': '36 min',
}


def cup_career(q):
    return (
        q.get('league') == 'uefa.champions'
        and q.get('career')
        and q.get('kind') == 'stat'
        and q.get('m') == ['totalGoals']
        and not q.get('c')
        and q.get('ty') == 2
        and q.get('basis') == 'total'
        and q.keys() <= {'players', 'sport', 'kind', 'm', 'c', 'career', 'league', 'basis', 'ty', 'followed'}
    )


def check(raw):
    if type(raw) != dict or raw.keys() - FIELDS:
        raise Cannot('Unrecognized question field. Please ask again in words.')
    q = dict(raw)
    s, k = q.get('sport'), q.get('kind')
    if k == 'final_score':
        return scores.validate(q)
    if 'game_no' in q:
        raise Cannot('A game number requires a final score request.')
    if q == {'sport': 'nfl', 'kind': 'kick_record'}:
        return q
    if s not in LABELS or k not in LIVE | teams.KINDS | {
        'awards',
        'leaders',
        'stat',
        'compare',
        'find',
        'count',
        'streak',
        'best',
        'qb_record',
    }:
        raise Cannot('Please name the player or leaderboard you want.')
    if 'league' in q and (s != 'soccer' or q['league'] not in LEAGUES):
        raise Cannot('Unknown competition.')
    if 'phase' in q and (
        s != 'cfb'
        or q['phase'] not in ('cfp', 'post', 'bowl')
        or q.get('ty') not in (0, 3)
        or k in LIVE | {'leaders', 'awards'}
    ):
        raise Cannot('Choose a college football player for a bowl or playoff split.')
    if 'stage' in q and (q.get('league') not in feeds.CUPS or q['stage'] not in STAGES):
        raise Cannot('Please specify a supported tournament and one stage.')
    if 'active' in q and (q['active'] != 1 or k != 'leaders' or s != 'mlb' or not q.get('career')):
        raise Cannot('The active filter is only available for MLB career leaders.')
    if q.get('league') in feeds.CUPS and not teams.handles(q) and not cup_career(q):
        if (
            k in LIVE | {'compare', 'leaders', 'awards'}
            or q.get('ty') != 2
            or not q.keys() & {'year', 'date'}
            or q.keys() & {'career', 'rookie', 'nth', 'home', 'from_year', 'to_year'}
        ):
            raise Cannot('For tournament logs, give one player, the competition and its edition year or match date.')
    for name in ('team', 'rival', 'group', 'club', 'opp', 'oppname', 'unit'):
        if name in q and (type(q[name]) != str or len(q[name]) > 80):
            raise Cannot('Invalid team or filter.')
    for key in (
        'first',
        'last',
        'limit',
        'rank',
        'year',
        'from_year',
        'to_year',
        'calendar_year',
        'month',
        'ty',
        'home',
        'win',
        'cut',
        'low',
        'career',
        'rookie',
        'nth',
        'explicit',
        'followed',
    ):
        if key in q:
            hi = (
                5000
                if key in ('first', 'last')
                else 30
                if key in ('rank', 'limit', 'nth')
                else 12
                if key == 'month'
                else 3
                if key == 'ty'
                else today().year + 2
                if 'year' in key
                else 1
            )
            lo = 1850 if 'year' in key else 0 if hi in (1, 3) else 1
            if type(q[key]) != int or not lo <= q[key] <= hi:
                raise Cannot(f'Please check the {key} value.')
    if 'dow' in q:
        v = q['dow']
        if type(v) != list or not v or not all(type(x) == int and 1 <= x <= 7 for x in v):
            raise Cannot('Please check the weekday.')
        q['dow'] = sorted(set(v))
    for name in ('date', 'since', 'until'):
        if name in q and dt.date.fromisoformat(q[name]).isoformat() != q[name]:
            raise Cannot('Use a date like 2024-02-01.')
    if 'calendar_year' in q and 'month' not in q:
        raise Cannot('Please specify the month with that calendar year.')
    if 'date' in q and ('since' in q or 'until' in q) or q.get('since', '') > q.get('until', '9999'):
        raise Cannot('Please check the date range.')
    if q.get('from_year', 0) > q.get('to_year', 9999):
        raise Cannot('Please check the season range.')
    if 'stated' in q and (
        not (k == 'leaders' or k == 'stat' and q['stated'] == ['role'])
        or not isinstance(q['stated'], list)
        or len(q['stated']) > 4
        or any(f not in ('role', 'position', 'low', 'basis') or f not in q for f in q['stated'])
    ):
        raise Cannot('Invalid explicit constraints.')
    if teams.handles(q):
        return teams.validate(q)
    if 'rival' in q:
        raise Cannot('Ask about a team matchup.')
    if k in LIVE:
        permitted = {'sport', 'kind', 'league', 'year', 'explicit', 'followed'}
        if k in ('standings', 'record'):
            permitted |= {'group', 'team', 'date'}
        if k in ('scores', 'game'):
            permitted.add('date')
        if k != 'scores':
            permitted.add('team')
        if (
            'year' not in q
            or k not in ('standings', 'scores')
            and not q.get('team')
            or k in ('scores', 'game')
            and not q.get('date')
            or q.keys() - permitted
        ):
            raise Cannot('Unsupported schedule condition.')
        return q
    if q.keys() & {'team', 'group', 'explicit'}:
        raise Cannot('Unknown player filter.')
    m = q.setdefault('m', [])
    c = q.setdefault('c', [])
    p = q.get('players', [])
    if (
        not isinstance(m, list)
        or len(m) > 12
        or not all(isinstance(x, str) and x in KEYS and not x.startswith('_') for x in m)
    ):
        raise Cannot('Unsupported statistic.')
    if (
        not isinstance(c, list)
        or len(c) > 6
        or not all(
            type(a) == list
            and len(a) == 3
            and a[0] in KEYS
            and a[1] in ('>', '<', '=', '>=', '<=')
            and type(a[2]) in (int, float)
            and 0 <= a[2] <= 1e6
            for a in c
        )
    ):
        raise Cannot('Unsupported game threshold.')
    if (
        type(p) != list
        or not all(type(a) == str and re.fullmatch('[0-9]{1,10}', a) for a in p)
        or (len(p) != 2 if k == 'compare' else len(p) > 1 if k == 'awards' else bool(p) if k == 'leaders' else len(p) != 1)
    ):
        raise Cannot('Check the player names. Only two players can be compared.')
    if q.get('role') not in (None, 'pitching', 'hitting') or q.get('role') and s != 'mlb':
        raise Cannot('Pitching and hitting are MLB roles.')
    if q.get('basis') not in (None, 'game', 'total', 'rate', 'poss') or q.get('ty') not in (0, 2, 3):
        raise Cannot('Unsupported rate or season type.')
    if q.get('position') and q['position'] not in POSITION.values():
        raise Cannot('Unknown position.')
    if 'unit' in q and q.get('basis') not in ('rate', 'poss'):
        raise Cannot('Conflicting units.')
    if q.get('cut') and s != 'wnba' or q.get('basis') == 'poss' and s != 'wnba':
        raise Cannot('Only WNBA logs have possession and garbage-time splits here.')
    if q.keys() & {'rookie', 'nth'} and (
        q.keys() & {'year', 'date', 'career', 'calendar_year', 'from_year', 'to_year', 'since', 'until'}
        or ('rookie' in q and 'nth' in q)
    ):
        raise Cannot('Choose one career season or a calendar period, not both.')
    if 'first' in q and 'last' in q:
        raise Cannot('Choose one game window.')
    if q.get('career') and any(a in q for a in ('rookie', 'year')) and k != 'leaders':
        raise Cannot('Please choose a single season or a career.')
    if 'split' in q and (
        q['split'] not in ('season', 'month', 'game', 'venue')
        or q['split'] == 'venue'
        and ('home' in q or k != 'stat')
        or k not in ('stat', 'qb_record')
        or k == 'qb_record'
        and q['split'] == 'game'
        or q.keys() & {'hand', 'rookie', 'nth'}
    ):
        raise Cannot('For a breakdown, ask for one player’s stats by season or month.')
    if 'hand' in q and (
        q['hand'] not in ('L', 'R')
        or s != 'mlb'
        or k != 'stat'
        or not q.get('year')
        or q['ty'] != 2
        or q.get('role') == 'pitching'
        or c
        or q.keys() & PROPS
        or q.get('basis') not in (None, 'total')
    ):
        raise Cannot('For pitcher handedness, give one MLB hitter and one regular season.')
    if 'circuit' in q and (
        q['circuit'] not in ('AL', 'NL')
        or s != 'mlb'
        or k not in ('leaders', 'awards')
        or q.keys() & {'career', 'per', 'players'}
        or k == 'awards'
        and q.get('award') not in ('mvp', 'cy', 'roy')
    ):
        raise Cannot('AL/NL splits are available for season leaders and awards only.')
    if k == 'qb_record' and (
        s != 'nfl'
        or m
        or c
        or q.get('basis')
        or q.keys() & {'first', 'last', 'win'}
        or q.get('position') not in (None, 'qb')
    ):
        raise Cannot('Ask for an NFL quarterback’s win-loss record as a starter, without other stats.')
    if k in ('stat', 'compare', 'best') and q.get('basis') in ('rate', 'poss', 'game') and m and set(m) <= RATES:
        raise Cannot('That statistic is already a rate. Ask for it without a second denominator.')
    if c and q.get('basis') in ('rate', 'poss'):
        raise Cannot('Thresholds use raw game stats. Please remove the rate or the threshold.')
    if k in ('find', 'count', 'streak') and q.get('basis') not in (None, 'total'):
        raise Cannot('A threshold is per appearance; please remove the rate.')
    if 'opp' in q and not q.get('oppname') or 'oppname' in q and not q.get('opp'):
        raise Cannot('Please specify the opponent.')
    if 'order' in q and (k not in ('find', 'streak') or q['order'] not in ('first', 'last')):
        raise Cannot('Unsupported game order.')
    if 'per' in q and (
        q['per'] not in ('season', 'game') or q['per'] == 'game' and k != 'best' or q['per'] == 'season' and k != 'leaders'
    ):
        raise Cannot('I can rank individual games for one player, not the whole league.')
    if k not in ('leaders', 'best') and q.keys() & {'rank', 'limit', 'low'}:
        raise Cannot('That ranking cannot use these filters.')
    if k == 'awards':
        if 'league' in q:
            raise Cannot('Domestic soccer awards aren’t covered.')
        if (
            q.get('award') not in AWARD
            or q.keys() & PROPS
            or c
            or m
            or q.get('basis')
            or q.get('role')
            or q.get('position')
            or q.get('ty') != (0 if s in COLLEGE else 2)
        ):
            raise Cannot('Ask for one award or title without game filters.')
    elif q.get('award'):
        raise Cannot('Ask about the award separately.')
    if k == 'leaders':
        if not q.get('basis') or q.get('career') and q.get('basis') == 'game':
            raise Cannot('Career rankings are available as totals only.')
        filters = q.keys() & PROPS
        if q.get('per') == 'season' and s == 'mlb' and m == ['homeRuns']:
            filters = filters - {'from_year', 'to_year'}
        if filters or c or len(m) != 1 or q.get('basis') in ('rate', 'poss') or not q.get('year'):
            raise Cannot('I can rank one published season or career stat, without game filters.')
        if q.get('career') and q.get('per') or q.get('rank') and q.get('limit'):
            raise Cannot('Choose one rank or list.')
        if s in COLLEGE and q['ty'] != 0 or s == 'soccer' and q['ty'] != 2 or s not in COLLEGE and q['ty'] == 0:
            raise Cannot('That leaderboard does not separate those season types.')
        if bool(q.get('low')) != (m[0] in ('era', 'whip', 'gaa')):
            raise Cannot('That table only ranks in the published direction.')
        if q.get('position') and not (
            q['position'] == 'goalie'
            and s == 'nhl'
            and m[0] in ('wins', 'svp', 'gaa', 'shutouts')
            or q['position'] in ('pitching', 'hitting')
            and s == 'mlb'
        ):
            raise Cannot('That position filter is not available in this ranking.')
    if k in ('count', 'streak', 'find') and not c:
        raise Cannot('Give a threshold, like 2+ goals.')
    if k == 'best' and (len(m) != 1 or 'games' in m or 'rank' in q or q.get('basis') in ('rate', 'poss')):
        raise Cannot('Which one single-game stat should I rank?')
    if k in ('count', 'streak', 'find') and m:
        raise Cannot('Ask for the game count or the stat, not both at once.')
    if 'rank' in q and 'limit' in q:
        raise Cannot('Please give one rank or a list length.')
    if k == 'compare' and 'first' in q and q.keys() & {'from_year', 'to_year'}:
        raise Cannot('Please choose one season or first N career games, not a range and a prefix.')
    return q


def measure(data, metrics, role, groups=None, cut=False, published=None):
    def job(pair):
        i, player = pair
        return dict(
            sport=player['sport'],
            data={'games': player['games'], 'bio': player['bio']},
            role=role,
            groups=groups[i] if groups else [],
            published=published[i] if published else [],
            metrics=metrics,
            cut=cut,
        )

    jobs = [job(item) for item in enumerate(data)]
    r = subprocess.run(
        ['node', str(Path(__file__).with_name('ask_sports_calc.js'))],
        input=json.dumps(jobs),
        text=True,
        capture_output=True,
        timeout=20,
        check=True,
    )
    result = json.loads(r.stdout)
    if any(a is None for a in result):
        raise Cannot('There aren’t comparable stats for this role.')
    return result


DEFAULTS = {
    'qb': ['passingYards', 'passingTouchdowns', 'interceptions', 'rating', 'rushingYards'],
    'skill': ['rushingYards', 'receivingYards', 'receptions', 'scrimmageTD'],
    'defense': ['totalTackles', 'sacks', 'interceptions'],
    'kicker': ['fieldGoalsMade', 'fgp'],
    'skater': ['goals', 'assists', 'points'],
    'goalie': ['wins', 'svp', 'gaa'],
    'hitting': ['homeRuns', 'hits', 'rbi', 'avg', 'ops'],
    'pitching': ['wins', 'strikeOuts', 'era', 'whip'],
    'basketball': ['points', 'rebounds', 'assists', 'steals', 'blocks', 'ts'],
    'field': ['totalGoals', 'goalAssists', 'totalShots'],
    'keeper': ['saves', 'cleanSheet', 'goalsConceded'],
}


def load_player(q, pid):
    s = q['sport']
    y = q.get('year')
    if q.get('rookie') or q.get('nth'):
        b = sports.bio(s, pid)
        history = sports.cache(f'seasons/{s}/{pid}', lambda: sports.seasons(s, pid, b), 21600)
        league = q.get('league')
        years = sorted(int(year) for year in history if not league or league in history[year])
        n = q.get('nth', 1)
        if len(years) < n:
            raise Cannot('The player does not have that many recorded seasons in this competition.')
        if years[0] < sports.START[s] or (not league and b.get('debut') and b['debut'] < years[0]):
            raise Cannot('The rookie season predates the game logs.')
        # Season selectors include injury gaps. Count actual appearances,
        # before applying a regular-season or postseason split to the result.
        types = (2, 3) if s in ('mlb', 'nhl') else (0,)
        for year in years:
            if any(
                not league or g.get('league') == league
                for ty in types
                for g in sports.season_rows(s, pid, year, ty, history, b)
            ):
                n -= 1
                if not n:
                    y = year
                    break
        else:
            raise Cannot('Not enough seasons with recorded appearances in this competition.')
    if not y and q.get('date'):
        # MLS and Europe number their seasons differently, so without a league look at every season.
        y = None if s == 'soccer' and not q.get('league') else current(s, q.get('league'), dt.date.fromisoformat(q['date']))
    if q.get('league') in feeds.CUPS:
        return feeds.tournament(q['league'], pid, y)
    if not y and q.get('calendar_year'):
        d = dt.date(q['calendar_year'], q['month'], 15)
        y = current(s, q.get('league'), d)
    if not y and q.get('from_year') == q.get('to_year'):
        y = q.get('from_year')
    # Only ask for a prefix at the source when there is no narrower partition.
    prefix = q.get('first') and not q.keys() & {'from_year', 'to_year', 'month', 'dow', 'since', 'until', 'phase'}
    if s in ('nfl', 'cfb') and (
        not q['m'] or (set(q['m']) | {c[0] for c in q['c']}) & {'scores', 'scoredTD', 'scrimmageTD'}
    ):
        prefix = False  # Verify complete season lines before selecting a first-N window.
    mode = 'season' if y else 'first' if prefix else 'career'
    replay = q.get('cut') or q.get('basis') == 'poss' or 'clutch' in q['m'] or any(c[0] == 'clutch' for c in q['c'])
    data = sports.player(
        s,
        pid,
        mode,
        q.get('first', 0),
        y or 0,
        q['ty'],
        box=not replay,
        league=q.get('league', ''),
    )
    if y and y not in data['seasons']:
        raise Cannot(f'No {y} {league_name(q)} game logs for {data["bio"]["name"]}.')
    data.update(sport=s, year=y, mode=mode)
    return data


def within_period(q, g):
    date = g['d']
    if not (
        q.get('from_year', 0) <= g['s'] <= q.get('to_year', 9999)
        and q.get('date', date) == date
        and q.get('since', '') <= date <= q.get('until', '9999')
        and ('month' not in q or int(date[5:7]) == q['month'])
        and ('dow' not in q or dt.date.fromisoformat(date[:10]).isoweekday() in q['dow'])
        and ('calendar_year' not in q or int(date[:4]) == q['calendar_year'])
    ):
        return False
    # For regular season plus a phase, include every regular game but
    # require the requested label on each postseason game in this window.
    if q.get('phase') in ('bowl', 'cfp') and g['ty'] == 3:
        label = g.get('event')
        if not label:
            raise Cannot('Some postseason games lack event labels. Ask for the full postseason.')
        if q['phase'] == 'cfp' and not re.search(r'\b(?:cfp|college football playoff)\b', label, re.I):
            return False
        if q['phase'] == 'bowl' and not re.search(r'\bbowl\b', label, re.I):
            return False
    if 'stage' in q:
        if q['stage'] == 'knockout':
            if g['stage'] not in ('round-of-16', 'quarterfinals', 'semifinals', 'final', 'knockout-phase-playoffs'):
                return False
        elif g['stage'] != q['stage']:
            return False
    return True


def partition(q, data):
    ids = q['players']
    s = q['sport']
    if s == 'mlb':
        common = [r for r in data[0]['bio']['roles'] if all(r in p['bio']['roles'] for p in data)]
        if not common or q.get('role') and q['role'] not in common:
            raise Cannot('Choose players with the same hitting or pitching role.')
        q.setdefault('role', common[0])
    for pid, p in zip(ids, data):
        rows = [g for g in p['games'] if 'role' not in q or g.get('role') == q['role']]
        p.setdefault('page_ids', {g['id'] for g in rows})
        coverage = p.get('coverage', {}).get(q.get('role') if s == 'mlb' else '*', {})
        plain = (
            q['kind'] in ('stat', 'compare')
            and not q['c']
            and not (q.keys() & (PROPS - {'rookie', 'nth'} | {'stage', 'phase', 'hand'}))
            and q.get('split') in (None, 'season')
            and q.get('basis') != 'poss'
        )
        if plain and coverage.get('total'):
            p['published'] = coverage['total']
            p['by_year'] = coverage['years']
        if q.get('split') == 'season':
            short = set(map(int, coverage.get('short', {})))
            for note in p['notes']:
                if match := re.match(r'(\d{4}): \d+ of \d+ games in the log', note):
                    short.add(int(match[1]))
            if s == 'soccer' and q.get('league') not in feeds.CUPS:
                # Check only appearances. Older soccer seasons have zero
                # placeholders in the stat columns, so never use those totals.
                try:
                    counts = collections.Counter(g['s'] for g in rows)
                    check_gp = sports.sports_totals.international(pid, q['ty'], q.get('league'), counts)['*']
                    short.update(y for y, v in check_gp.items() if counts[y] < v['games'])
                except Exception:
                    p['notes'].append('I couldn’t verify all soccer appearance counts.')
            p['short_years'] = short
        if (
            p.get('short_years')
            or coverage.get('short')
            or any(
                'earlier games' in n
                or 'Published totals unavailable' in n
                or 'games in the log' in n
                or 'No regular-season rows' in n
                or 'do not reconcile' in n
                for n in p['notes']
            )
        ):
            p['incomplete'] = True
        # First N in a period means period → N → exclusions/thresholds.
        games = [g for g in rows if within_period(q, g)]
        if (
            plain
            and s == 'nfl'
            and q['kind'] == 'stat'
            and len(q['m']) == 1
            and q['m'][0] in ('passingYards', 'receivingYards', 'rushingYards')
        ):
            recorded = [g for g in games if g['v'].get(q['m'][0]) is not None]
            if len(recorded) < len(games):
                p['incomplete'] = True
                p['omitted'] = len(games) - len(recorded)
                if 'short_years' in p:
                    p['short_years'].update(g['s'] for g in games if g['v'].get(q['m'][0]) is None)
                games = recorded
        if 'first' in q:
            games = games[: q['first']]
        if 'last' in q:
            games = games[-q['last'] :]
        if not games and not p.get('published'):
            raise Cannot(f'No {league_name(q)} games in that window for {p["bio"]["name"]}.')
        if q.get('cut') and any(not g.get('normal') for g in games):
            raise Cannot('Some games lack reliable substitutions. I can’t remove garbage time.')
        if len(data) > 1 and q.get('league'):
            entries = feeds.get(f'{sports.SOCCER}/athletes/{pid}/statisticslog')['entries']
            for e in entries:
                m = re.search(r'/leagues/([a-z]{3}\.\d+|usa\.nwsl|eng\.w\.1)/seasons/(\d{4})\?', e['season']['$ref'])
                if m and m[1] != q['league'] and (not p['year'] or int(m[2]) == p['year']):
                    raise Cannot('That comparison would include other leagues. Choose a season with just one league each.')
        p['games'] = games


def fmt(k, x, basis='total'):
    if x is None:
        return '–'
    if k in PERCENT:
        return f'{100 * x:.1f}%'
    if k in ('ops', 'avg', 'obp', 'slg', 'svp', 'sv'):
        return f'{x:.3f}'.removeprefix('0')
    if k == 'rating':
        return f'{x:.1f}'
    if k in RATES:
        return f'{x:.2f}'
    if basis == 'total':
        return feeds.fmt(x)
    return f'{x:.1f}' if k in ('points', 'assists', 'rebounds', 'blocks', 'steals', 'minutes', 'three') else f'{x:.2f}'


def conditions(q):
    text = []
    for key, op, n in q['c']:
        if key == 'dbl':
            text.append('triple-double' if n == 3 else 'double-double')
        else:
            text.append(f'{label(key)} {op} {n:g}')
    return text


def selected(q, p, a):
    games = p['games']
    lines = a['all']
    if 'win' in q and q['sport'] == 'nhl':
        feeds.nhl_results(games)
    if 'win' in q and any(not g.get('result') for g in games):
        raise Cannot('Some game results are unavailable. I can’t apply that win/loss filter.')
    if q.get('position') and q['position'] not in (a['role'], (p['bio']['pos'] or '').lower()):
        raise Cannot('That position does not match this game log.')
    if 'unit' in q:
        unit = q['unit'].replace('minutes', 'min').replace('plate appearances', 'pa').removeprefix('per ')
        expected = '100 possessions' if q['basis'] == 'poss' else UNITS[a['role']]
        if unit != expected and not (' ' not in unit and expected.startswith(unit + ' ')):
            raise Cannot('Try ' + a['rate'].lower() + ' for this role.')
    tests = {
        '>=': lambda x, y: x >= y,
        '<=': lambda x, y: x <= y,
        '>': lambda x, y: x > y,
        '<': lambda x, y: x < y,
        '=': lambda x, y: x == y,
    }
    eligible, out = [], []
    for i, g in enumerate(games):
        if 'home' in q and int(g['h']) != q['home']:
            continue
        if 'win' in q and g.get('result') != ('W' if q['win'] else 'L'):
            continue
        if 'opp' in q and g.get('opp') not in (q['opp'], q['oppname']):
            continue
        if 'club' in q and g.get('tm') != q['club']:
            continue
        eligible.append(i)
        ok = True
        for key, op, n in q['c']:
            v = lines[i].get(key)
            if v is None:
                raise Cannot(f'The log lacks {label(key)} for some games. I can’t test that condition.')
            ok &= tests[op](100 * v if key in PERCENT else v, n)
        if ok:
            out.append(i)
    return eligible, out


def game_table(p, lines, indices, keys, title):
    rows = []
    for i in indices:
        g = p['games'][i]
        rows.append([g['d'], ('vs. ' if g['h'] else 'at ') + str(g['opp']), *[fmt(k, lines[i].get(k)) for k in keys]])
    return table(['Date', 'Opponent', *[label(k) for k in keys]], rows, title)


def page(q, data, role, indices):
    mode = data[0]['mode']
    # Use precisely the exclusions that unchecking these rows would produce.
    over = {}
    for side, p, ix in zip('ab', data, indices):
        kept = {p['games'][i]['id'] for i in ix}
        over.update({side + eid: False for eid in sorted(p['page_ids'] - kept)})
    a, b = [q['sport'] + ':' + pid for pid in q['players']]
    return dict(
        a=a,
        b=b,
        mode=mode,
        n=q.get('first', 0),
        sa=data[0]['year'] or 0,
        sb=data[1]['year'] or 0,
        role=role if q['sport'] == 'mlb' else '',
        basis=q.get('basis', 'game'),
        ty=q['ty'],
        garb=q.get('cut', 0),
        inj=0,
        pull=0,
        blow=0,
        over=over,
    )


def player_line(q, player, n, metrics, agg, bases, rate):
    totals = []
    averages = []
    rates = []
    for m in metrics:
        value = agg[bases[0]].get(m)
        if value is None:
            continue
        if m in RATES:
            rate_label = label(m).replace(' %', ' percentage')
            article = 'an' if rate_label[0].lower() in 'aeiou' else 'a'
            rates.append(f'{article} {rate_label} of {fmt(m, value)}')
        elif bases[0] == 'total':
            totals.append(words.amount(fmt(m, value), label(m)))
            if 'game' in bases:
                averages.append(words.per_game(m, agg['game'].get(m)))
        else:
            v = words.per_game(m, value) if bases[0] == 'game' else fmt(m, value, bases[0])
            totals.append(words.amount(v, label(m)))
    unit = re.sub(r'\bmin\b', 'minutes', rate.lower())
    unit = re.sub(r'\bpa\b', 'plate appearances', unit)
    denominator = {'game': 'per game', 'poss': 'per 100 possessions', 'rate': unit}.get(bases[0])
    parts = []
    if totals:
        if denominator:
            parts.append(f'averaged {words.listed(totals)} {denominator}')
        else:
            parts.append('had ' + words.listed(totals))
    if rates:
        parts.append('recorded ' + words.listed(rates))
    if not parts:
        parts.append('had no recorded stats')
    line = player['bio']['name'] + ' ' + words.listed(parts)
    combined = (q.get('first') == n or q.get('last') == n) and not q['c']
    if not combined:
        line += ' in ' + words.games(n)
    if q['c']:
        line += ' with ' + words.conditions(q, label, PERCENT)
    line += ' ' + words.scope(q, league_name(q), player['year'], combined=combined)
    if averages and n > 1 and len(averages) <= 3:
        line += f' ({words.listed(averages)} per game' + (', respectively' if len(averages) > 1 else '') + ')'
    return line + touchdown_note(player)


def touchdown_note(player):
    return '. ' + player['td_sources'] if 'td_sources' in player else ''


def evaluate(q):
    data = espn.many(load_player, [(q, pid) for pid in q['players']])
    sentence, tables, notes, opened = compute(q, data)
    for p in data:
        if not p.get('incomplete'):
            continue
        if p.get('omitted'):
            sentence = 'Incomplete log: ' + sentence + f' {words.games(p["omitted"])} without a recorded value excluded.'
            continue
        if p.get('published'):
            sentence += f' {p["bio"]["name"]}: published totals used because the game log is incomplete.'
        else:
            sentence += f' {p["bio"]["name"]}: only available games are counted; the game log may be incomplete.'
    return sentence, tables, notes, opened


def compute(q, data):
    if q['sport'] in ('nfl', 'cfb'):
        for pid, player in zip(q['players'], data):
            fields = set(q['m']) | {key for key, _, _ in q['c']}
            if not q['m'] and q['kind'] in ('stat', 'compare') and player['bio']['pos'] in ('RB', 'TE', 'WR', 'FB', 'HB'):
                fields.add('scrimmageTD')
            if fields & {'scores', 'scoredTD', 'scrimmageTD'}:
                player['page_ids'] = {g['id'] for g in player['games']}
                player['games'] = [
                    dict(g) for g in player['games'] if q.get('from_year', 0) <= g['s'] <= q.get('to_year', 9999)
                ]
                details.touchdowns(player, fields, pid)
    partition(q, data)
    # Games are the cardinality of the selection. The G column already
    # reports it for every row; never send it through rate calculations.
    requested = [m for m in q['m'] if m != 'games']
    a = measure(data, requested, q.get('role'), cut=q.get('cut'))
    p = data[0]
    name = p['bio']['name']
    role = a[0]['role']
    lines = a[0]['all']
    same_td = q['sport'] in ('cfb', 'nfl') and requested and set(requested) <= set(details.TOUCHDOWNS) and not q['c']
    if not same_td and any(z['role'] != role for z in a):
        raise Cannot('Choose players with comparable roles in one league.')
    selections = [selected(q, player, values) for player, values in zip(data, a)]
    indices = [matches for _, matches in selections]
    ix = indices[0]
    k = q['kind']
    notes = [player['bio']['name'] + ': ' + note for player in data for note in player['notes']]
    for player in data:
        if q.get('nth') or q.get('rookie'):
            notes.append(
                f'{player["bio"]["name"]}: {player["year"]}, season {q.get("nth", 1)} by recorded appearances, not award eligibility.'
            )
        n = q.get('first') or q.get('last')
        if n and len(player['games']) < n:
            notes.append(f'Only {len(player["games"])} games available for {player["bio"]["name"]}.')
    if (
        not p.get('published')
        and q.get('basis') == 'rate'
        and q['sport'] == 'soccer'
        and k == 'stat'
        and q['m'] != ['games']
    ):
        complete = [
            i
            for i in ix
            if lines[i].get('minutes') and all(lines[i].get(m) is not None for m in requested or DEFAULTS[role])
        ]
        if len(complete) != len(ix):
            if not complete:
                raise Cannot('No matches have both minutes and the requested stats.')
            notes.insert(
                0,
                f'Per 90 uses only the {len(complete)} of {len(ix)} matches with minutes and complete stats. The others are excluded from both numerator and denominator.',
            )
            ix = indices[0] = complete
    if not p.get('year') and not p.get('published'):
        notes.append(
            f'Available game logs only. {league_name(q)} coverage starts in {sports.START[q["sport"]]}; some early games or fields may be missing.'
        )
    if q.get('league') == 'usa.1':
        notes.append('MLS credits secondary assists.')
    if k == 'qb_record':
        sentence, tables = details.qb_record(q, p, ix)
        return sentence, tables, notes, None
    if q.get('split') == 'game':
        keys = requested or DEFAULTS[role]
        if not ix:
            raise Cannot('No games matched this breakdown.')
        if q.get('basis') in ('rate', 'poss'):
            raise Cannot('Ask for actual game values, without a rate conversion.')
        if any(not any(lines[i].get(key) is not None for i in ix) for key in keys):
            raise Cannot('That stat is not in these game logs.')
        sentence = f'{name}’s game log covers {words.games(len(ix))} {words.scope(q, league_name(q), p["year"])}.'
        return sentence, [game_table(p, lines, ix, keys, 'By game')], notes, None
    if q.get('split'):
        sentence, tables = details.grouped(q, p, ix, q['m'] or DEFAULTS[role], measure, fmt, label, RATES)
        return sentence, tables, notes, None
    if q['m'] == ['games'] and k in ('stat', 'compare'):
        rows = [
            [player['bio']['name'], player.get('published', {}).get('games', len(g))] for player, g in zip(data, indices)
        ]
        text = (
            '. '.join(
                f'{name} played {words.games(n)} {words.scope(q, league_name(q), player["year"])}'
                for (name, n), player in zip(rows, data)
            )
            + '.'
        )
        return text, [table(['Player', 'G'], rows)], notes, page(q, data, role, indices) if k == 'compare' else None
    if k in ('count', 'find', 'streak'):
        keys = list(dict.fromkeys(c[0] for c in q['c']))
        tests = words.conditions(q, label, PERCENT)
        scope = words.scope(q, league_name(q), p['year'])
        if k == 'streak':
            # A road game doesn't interrupt a home streak. A qualifying
            # home game below the threshold does, even at the end.
            passed = set(ix)
            run, longest = [], []
            for i in selections[0][0]:
                if i not in passed:
                    run = []
                    continue
                run.append(i)
                if len(run) > len(longest):
                    longest = run
            if q.get('order') == 'last':
                ix = run
                title = 'Current streak'
            else:
                ix = longest
                title = 'Longest streak'
            sentence = f'{name}’s {title.lower()} with {tests} {scope} was {words.games(len(ix))}.'
        elif k == 'find':
            title = 'Last match' if q['order'] == 'last' else 'First match'
            ix = ix[-1:] if q['order'] == 'last' else ix[:1]
            sentence = (
                f'{name}’s {q["order"]} game with {tests} {scope} was on {words.day(p["games"][ix[0]]["d"])}.'
                if ix
                else f'{name} had no games with {tests} {scope}.'
            )
        else:
            title = 'Matching games'
            sentence = f'{name} had {words.games(len(ix))} with {tests} {scope}.'
        if 'td_sources' in p:
            sentence = sentence.rstrip('.') + touchdown_note(p) + '.'
        return sentence, [game_table(p, lines, ix, keys, title)] if ix else [], notes, None
    if any(not g and not p.get('published') for g, p in zip(indices, data)):
        raise Cannot('No games matched all those conditions. Try a wider window.')
    if k == 'best':
        metric = q['m'][0]
        if any(lines[i].get(metric) is None for i in ix):
            raise Cannot('Some games have no value for that stat. I can’t rank them reliably.')
        lo = bool(q.get('low'))
        ix = sorted(ix, key=lambda i: lines[i][metric], reverse=not lo)
        first = lines[ix[0]][metric]
        ix = ix[: q['limit']] if q.get('limit') else [i for i in ix if lines[i][metric] == first]
        scope = words.scope(q, league_name(q), p['year'])
        if q['c']:
            scope += ' in games with ' + words.conditions(q, label, PERCENT)
        extreme = 'lowest' if lo else 'highest'
        result = words.amount(fmt(metric, first), label(metric))
        sentence = f'{name}’s {extreme} single-game mark {scope} was {result} on {words.day(p["games"][ix[0]]["d"])}.'
        if 'td_sources' in p:
            sentence = sentence.rstrip('.') + touchdown_note(p) + '.'
        if q.get('limit'):
            sentence += f' The table shows up to {words.games(q["limit"])}.'
        return (
            sentence,
            [game_table(p, lines, ix, [metric], 'Single games')],
            notes,
            None,
        )
    metrics = requested or DEFAULTS[role]
    groups = [[g] for g in indices]
    result = measure(data, metrics, q.get('role'), groups, cut=q.get('cut'), published=[[p.get('published')] for p in data])
    bases = [q['basis']] if q.get('basis') else ['total', 'game']
    if all(m in RATES for m in metrics):
        bases = bases[:1]
    headers = {'total': 'Total', 'game': 'Per game', 'poss': 'Per 100 possessions', 'rate': a[0]['rate']}
    rows = []
    phrases = []
    for player, z, g in zip(data, result, indices):
        agg = z['groups'][0]
        count = player.get('published', {}).get('games', len(g))
        for basis in bases:
            row = [fmt(m, agg[basis].get(m), basis) for m in metrics]
            if q['m'] and any(v == '–' for v in row):
                missing = label(metrics[row.index('–')])
                raise Cannot(f'No usable {missing} for all selected games. I won’t substitute zero or a different stat.')
            rows.append(
                [player['bio']['name'], count, headers[basis] if not all(m in RATES for m in metrics) else 'Rate', *row]
            )
        phrases.append(player_line(q, player, count, metrics, agg, bases, a[0]['rate']))
    tables = [table(['Player', 'G', 'Basis', *[label(m) for m in metrics]], rows)]
    if len(data) == 1 and (q.keys() & PROPS or q['c']):
        tables.append(game_table(p, lines, ix, metrics, 'Games used'))
    if ix and not p.get('incomplete') and len(data) == 1 and q.get('career') and not q.get('first') and not q.get('last'):
        notes.append(f'From {p["games"][ix[0]]["d"]} to {p["games"][ix[-1]]["d"]}.')
    return '. '.join(phrases) + '.', tables, notes, page(q, data, role, indices) if k == 'compare' else None


def chips(q, alts):
    out = []

    def add(k, t, options=(), remove=(), num=False, guess=False):
        ch = {'k': k, 't': t, 'o': [{'t': n, 'q': v} for n, v in options], 'guess': guess}
        if remove:
            ch['rm'] = {a: b for a, b in q.items() if a not in remove}
        if num:
            ch['num'] = {'v': q[k], 'q': q, 'k': k}
        out.append(ch)

    s = q['sport']
    k = q['kind']
    add(
        'sport',
        league_name(q),
        [
            (
                LABELS[a['sport']],
                {**q, 'sport': a['sport'], 'players': [str(a['id'])], 'ty': 0 if a['sport'] in COLLEGE else 2},
            )
            for a in alts
        ],
        guess=bool(alts),
    )
    if k in ('kick_record', 'final_score'):
        return out
    for pid in q.get('players', []):
        add('player', sports.bio(s, pid)['name'])
    for key in ('team', 'group', 'club', 'role', 'position', 'award'):
        if key in q:
            add(key, q[key])
    if 'opp' in q:
        add('opp', 'vs. ' + q['oppname'], remove=('opp', 'oppname'))
    if q.get('career'):
        add('career', 'Career')
    elif q.get('nth'):
        add('nth', f'Career season {q["nth"]}', remove=('nth',))
    elif not q.keys() & {'rookie', 'year', 'date', 'calendar_year', 'from_year', 'to_year', 'per'} and k not in LIVE | {
        'leaders',
        'awards',
    }:
        add('scope', 'Available career', guess=True)
    elif q.get('rookie'):
        add('rookie', 'Rookie season', remove=('rookie',))
    elif q.get('per') == 'season':
        add('per', 'Single-season record')
    elif 'year' in q and 'date' not in q:
        y = q['year']
        add(
            'year',
            f'{y - 1}–{y % 100:02}' if s in SPLIT else str(y),
            [(str(z), {**q, 'year': z}) for z in range(y - 1, max(y - 5, sports.START[s] - 1), -1)] if k not in LIVE else [],
        )
    if k in teams.KINDS or k in LIVE:
        if q.get('rival'):
            add('rival', 'vs. ' + q['rival'])
        if 'home' in q:
            add('home', 'Home' if q['home'] else 'Away')
        if k in teams.KINDS:
            add('kind', k.replace('_', ' ').title())
        if q.get('date'):
            add('date', q['date'])
        return out
    if k == 'awards':
        if q.get('circuit'):
            add('circuit', q['circuit'])
        return out
    if k == 'best':
        add('order', 'Lowest' if q.get('low') else 'Highest')
    if k == 'streak':
        add('order', 'Current streak' if q.get('order') == 'last' else 'Longest streak')
    if q.get('league') in feeds.CUPS:
        if q.get('stage'):
            add('stage', q['stage'].replace('-', ' ').title(), remove=('stage',))
    elif 'phase' in q:
        scope = {'bowl': 'Bowl games', 'cfp': 'College Football Playoff', 'post': 'Bowls + playoffs'}[q['phase']]
        add('phase', ('Regular season + ' if q['ty'] == 0 else '') + scope)
    elif k != 'leaders' or not q.get('career'):
        types = {0: 'Regular + playoffs', 2: 'Regular season', 3: 'Playoffs'}
        if s == 'cfb':
            types = {0: 'Including bowls + playoffs', 2: 'Regular season', 3: 'Postseason'}
        add(
            'ty',
            types[q['ty']],
            [(name, {**q, 'ty': t}) for t, name in types.items() if t != q['ty']] if k != 'leaders' else [],
        )
    for key in ('first', 'last', 'limit', 'rank'):
        if key in q:
            add(key, {'first': 'First', 'last': 'Last', 'limit': 'Top', 'rank': 'Rank'}[key] + ' ' + str(q[key]), num=True)
    for key in ('date', 'since', 'until', 'from_year', 'to_year', 'calendar_year', 'month', 'dow', 'home', 'win', 'cut'):
        if key not in q:
            continue
        v = q[key]
        words = {
            'home': 'Home' if v else 'Away',
            'win': 'Wins' if v else 'Losses',
            'cut': 'No garbage time',
            'date': str(v),
            'calendar_year': str(v),
        }
        if key == 'month':
            words[key] = calendar.month_name[v]
        if key == 'dow':
            words[key] = days_text(v)[0].upper() + days_text(v)[1:]
        add(
            key,
            words.get(key, key.replace('_year', '').title() + ' ' + str(v)),
            remove=('month', 'calendar_year') if key == 'month' else (key,),
        )
    if q.get('split'):
        add('split', 'By ' + q['split'], remove=('split',))
    if q.get('circuit'):
        add('circuit', q['circuit'])
    if q.get('active'):
        add('active', 'Active MLB players')
    if cup_career(q):
        add('m', 'Goals')
        return out
    if q.get('hand'):
        add('hand', 'vs ' + ('lefties' if q['hand'] == 'L' else 'righties'))
    if q.get('m'):
        add('m', ', '.join(map(label, q['m'])))
    for t in conditions(q):
        add('c', t)
    if k in ('stat', 'compare', 'leaders') and not q.get('hand') and not (q['m'] and set(q['m']) <= RATES | {'games'}):
        choices = {'total': 'Total', 'game': 'Per game'}
        old = q.get('basis')
        add(
            'basis',
            choices.get(old, q.get('unit', 'Totals + per game')),
            [(t, {**{a: b for a, b in q.items() if a != 'unit'}, 'basis': new}) for new, t in choices.items() if new != old]
            if k != 'leaders'
            else [],
        )
    if k == 'stat' and not q.get('hand'):
        options = [
            (t, {**q, key: v})
            for key, v, t in [('home', 1, 'Home'), ('home', 0, 'Away'), ('first', 10, 'First 10'), ('last', 10, 'Last 10')]
            if key not in q
            and (key == 'home' and q.get('league') not in feeds.CUPS or key != 'home' and not q.keys() & {'first', 'last'})
        ]
        if options:
            add('add', 'Add a condition', options)
    return out


EXAMPLES = {
    'nfl': 'Lamar Jackson passing yards 2024',
    'mlb': 'Mike Trout 2018 home runs',
    'wnba': 'Sabrina Ionescu assists 2024',
    'nhl': 'Sidney Crosby career points',
    'cfb': 'College football passing yards leaders 2024',
    'ncaam': 'Zach Edey college rebounds',
    'ncaaw': 'Caitlin Clark college assists 2024',
    'soccer': 'Premier League goals leaders',
}


def answer(text='', query=None, prev=None, key=''):
    import ask_route

    start = time.monotonic()
    q = {}
    try:
        raw, alts = (query, []) if query is not None else parse(text, prev)
        # Resolve the final league before doing any evaluation, for both
        # text and chip requests. Never offer a disabled alternate reader.
        if isinstance(raw, dict) and raw.get('sport') not in ENABLED:
            return ask_route.closed(text)
        alts = [alt for alt in alts if alt.get('sport') in ENABLED]
        q = check(raw)
        s = q['sport']
        k = q['kind']
        notes = []
        opened = None
        src = {'mlb': 'MLB Stats API', 'nhl': 'NHL game logs'}.get(s, 'ESPN game logs')
        if k == 'final_score':
            sentence, tables = scores.answer(q)
            src = 'ESPN schedules'
        elif k == 'kick_record':
            sentence, tables, notes = records.longest_kick()
            src = 'NFL Football Information'
        elif teams.handles(q):
            sentence, tables = teams.answer(q)
            src = 'NHL standings' if k == 'standings' and s == 'nhl' else 'ESPN'
        elif k in LIVE:
            try:
                sentence, tables = feeds.live(q)
            except Cannot:
                if k != 'record' or s not in COLLEGE or q.keys() & {'group', 'date'}:
                    raise
                sentence, tables = teams.results(q)
            src = (
                'NHL standings'
                if s == 'nhl' and k == 'standings'
                else 'MLB standings'
                if q.get('date') and k == 'standings'
                else 'ESPN'
            )
            notes.append(
                dt.datetime.now(CT).strftime(
                    'Checked %b %-d, %Y at %-I:%M %p CT. Scores and schedules may lag by two minutes.'
                )
            )
        elif cup_career(q):
            sentence, tables, notes = records.career(q, sports.bio(s, q['players'][0]))
            src = 'Champions League all-time scorers (Wikipedia)'
        elif k == 'leaders' and q.get('active'):
            sentence, tables, notes = records.active_mlb(q, label(q['m'][0]))
        elif k == 'leaders' and s == 'nfl' and q.get('per') == 'season':
            sentence, tables, notes = records.nfl(q)
            src = 'NFL annual leaders (Wikipedia and ESPN)'
        elif q.get('hand'):
            sentence, tables = details.handed(q, sports.bio(s, q['players'][0]), label)
        elif k == 'leaders':
            sentence, tables, notes = feeds.leaders(q, label(q['m'][0]) + (' per game' if q['basis'] == 'game' else ''))
            if s != 'mlb':
                src = 'ESPN league statistics'
        elif k == 'awards':
            person = None
            if q.get('players'):
                pid = q['players'][0]
                person = (pid, sports.bio(s, pid)['name'])
            sentence, tables = feeds.awards(q, person)
            src = {'mlb': 'MLB awards', 'nhl': 'NHL awards'}.get(s, 'ESPN awards and playoff logs')
            if q.get('award') == 'title':
                if not person:
                    src = 'ESPN championship games'
                if s in ('nfl', 'cfb'):
                    notes.append('Seasons are labeled by starting year; the championship game is played the following year.')
        else:
            sentence, tables, notes, opened = evaluate(q)
            if s == 'wnba':
                src = 'Basketball Reference season totals and ESPN logs'
        if alts:
            notes.insert(0, f'I used {league_name(q)}. Tap the league chip to switch to {LABELS[alts[0]["sport"]]}.')
        if q.get('league') in feeds.CUPS and not teams.handles(q) and not cup_career(q):
            notes.append(
                'ESPN tournament appearances only. Club seasons use their starting year. Shootout kicks are not goals.'
            )
        elif s == 'soccer' and k not in LIVE and not teams.handles(q) and not cup_career(q):
            notes.append('Domestic leagues only, grouped by starting year. No international matches or cups.')
        parts = chips(q, alts)
        title = ' · '.join(c['t'] for c in parts if c['k'] != 'add')
        return dict(
            ok=True,
            text=text,
            query=q,
            title=title,
            sentence=sentence,
            tables=tables,
            chips=parts,
            notes=notes,
            open=opened,
            source=src,
            suggestions=[],
            fixed=[],
            asof=str(today()),
            followed=bool(q.get('followed')),
            ms=round(1000 * (time.monotonic() - start)),
        )
    except Exception as e:
        if isinstance(e, Cannot):
            message = str(e)
        elif getattr(e, 'detail', None):
            message = e.detail
        elif isinstance(e, ValueError):
            message = 'I couldn’t check that date or value. Try a full date or a single season.'
        else:
            logging.exception('Non-NBA lookup failed')
            message = 'I couldn’t verify that answer from the available league records. Try a more recent season or a different stat.'
        s = q.get('sport') or clues(clean(text))[0] or named(clean(text))
        if not s and not prev and clean(text).startswith('vs '):
            target = ask_route.sports_reading(clean(text)[3:])
            if target:
                s = target['sport']
        if s in LABELS and s not in ENABLED:
            return ask_route.closed(text)
        examples = [EXAMPLES[k] for k in dict.fromkeys([s, *ENABLED]) if k in ENABLED][:3]
        if isinstance(e, (NoCollegeGames, feeds.UnboundedRecord)) and len(ENABLED) == len(LABELS):
            examples = [e.suggestion]
        return dict(
            ok=False,
            text=text,
            sentence=message,
            suggestions=[{'t': z, 'ask': z} for z in examples],
            words=[],
            ms=round(1000 * (time.monotonic() - start)),
        )
