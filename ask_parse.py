"""Plain English -> a structured, checked query. Rules only: nothing here computes a number, and any word it can't place is reported, never ignored."""
import calendar, datetime, inspect, re
from pathlib import Path
from ask_data import fold

# ---------- stats ----------
# key: (name in a sentence, short column name, kind). Kinds: avg = adds up and can be per game / per 36 / total, pct = a rate, val = any other rating.
STAT = {
    "pts": ("points", "PTS", "avg"), "reb": ("rebounds", "REB", "avg"), "ast": ("assists", "AST", "avg"), "stl": ("steals", "STL", "avg"), "blk": ("blocks", "BLK", "avg"), "tov": ("turnovers", "TOV", "avg"),
    "f3": ("threes", "3PM", "avg"), "f3a": ("three-point attempts", "3PA", "avg"), "fgm": ("field goals", "FGM", "avg"), "fga": ("shot attempts", "FGA", "avg"), "ftm": ("free throws", "FTM", "avg"), "fta": ("free throw attempts", "FTA", "avg"),
    "orb": ("offensive rebounds", "OREB", "avg"), "drb": ("defensive rebounds", "DREB", "avg"), "pf": ("fouls", "PF", "avg"), "min": ("minutes", "MIN", "avg"), "pm": ("plus/minus", "+/-", "avg"),
    "dunk": ("dunks", "DUNK", "avg"), "stocks": ("steals plus blocks", "STL+BLK", "avg"), "pra": ("points, rebounds and assists combined", "PRA", "avg"), "pa": ("points plus assists", "PTS+AST", "avg"), "pr": ("points plus rebounds", "PTS+REB", "avg"), "ra": ("rebounds plus assists", "REB+AST", "avg"),
    "f2": ("two-pointers", "2PM", "avg"), "f2a": ("two-point attempts", "2PA", "avg"),
    "fgp": ("field goal percentage", "FG%", "pct"), "f3p": ("three-point percentage", "3P%", "pct"), "f2p": ("two-point percentage", "2P%", "pct"), "ftp": ("free throw percentage", "FT%", "pct"), "efg": ("effective field goal percentage", "eFG%", "pct"), "ts": ("true shooting percentage", "TS%", "pct"),
    "rts": ("true shooting vs. league average", "rTS", "val"), "atr": ("assists per turnover", "AST/TO", "val"), "ftr": ("free throw attempts per shot", "FTr", "val"), "tpar": ("share of shots that were threes", "3PA rate", "pct"), "tovp": ("turnover percentage", "TOV%", "pct"),
    "usg": ("usage rate", "USG%", "pct"), "astp": ("assist percentage", "AST%", "pct"), "drbp": ("defensive rebound percentage", "DREB%", "pct"), "orbp": ("offensive rebound percentage", "OREB%", "pct"), "stlp": ("steal percentage", "STL%", "pct"), "blkp": ("block percentage", "BLK%", "pct"),
    "astpts": ("points created by assists", "AST PTS", "val"), "p75": ("points per 75 possessions", "PTS/75", "val"), "self": ("share of baskets he created himself", "Unassisted", "pct"),
    "gmsc": ("Game Score", "GmSc", "val"), "per": ("PER", "PER", "val"), "bpm": ("Box Plus/Minus", "BPM", "val"), "vorp": ("VORP per 82 games", "VORP/82", "val"), "ws": ("Win Shares per 48 minutes", "WS/48", "val"), "ort": ("offensive rating vs. league", "ORtg vs. lg", "val"), "drt": ("defensive rating vs. league", "DRtg vs. lg", "val"),
    "diff": ("point difference", "Diff", "val"),  # teams only
    "on": ("net rating on court", "On-court net", "val"), "onoff": ("on/off swing", "On/off", "val"),
    "dd": ("double-doubles", "DD", "cnt"), "td": ("triple-doubles", "TD", "cnt"), "gp": ("games", "G", "cnt"), "w": ("wins", "W", "cnt"), "rec": ("team record", "W-L", "rec"),
}
ADV = {"usg", "astp", "drbp", "orbp", "stlp", "blkp", "astpts", "p75", "self", "per", "bpm", "vorp", "ws", "ort", "drt", "on", "onoff"}  # need play-by-play rows
LOWER = {"tov", "tovp", "pf", "drt"}
LINE = ["pts", "reb", "ast", "stl", "blk", "tov", "f3", "f3a", "fgm", "fga", "ftm", "fta", "orb", "drb", "pf", "min", "pm", "stocks", "pra", "pa", "pr", "ra", "dunk", "gmsc", "fgp", "f3p", "ftp", "ts", "efg", "f2p", "dbl", "f2", "f2a"]  # can be a condition on, or the best of, single games

WORDS = [  # first match wins, so longer phrases come first
    (r"points rebounds (?:and )?assists(?: combined)|pra\b", "pra"), (r"points (?:plus|\+) assists", "pa"), (r"points (?:plus|\+) rebounds", "pr"), (r"rebounds (?:plus|\+) assists", "ra"),
    (r"game ?scores?|gmsc", "gmsc"), (r"box plus ?minus|bpm", "bpm"), (r"on ?off(?: swing| splits?)?|onoff", "onoff"), (r"(?:raw )?plus ?minus|plusminus", "pm"), (r"net rating|net rtg|on court rating", "on"),
    (r"offensive rating|off(?:ensive)? ?r(?:a)?t(?:in)?g|ortg", "ort"), (r"defensive rating|def(?:ensive)? ?r(?:a)?t(?:in)?g|drtg", "drt"), (r"value over replacement(?: player)?|vorp", "vorp"), (r"win shares(?: per 48)?|ws ?48|ws", "ws"), (r"player efficiency(?: rating)?|per\b(?! (?:game|\d+|minute|possession|season|year|contest|month|quarter|half))", "per"),
    (r"usage(?: rate| pct)?|usg(?: pct)?", "usg"), (r"assists? (?:to|per|/) turnovers?(?: ratio)?|ast ?/? ?tov?(?: ratio)?|a ?/ ?to", "atr"), (r"(?:ast|assist) (?:pct|rate)", "astp"), (r"(?:offensive|off) (?:reb(?:ound)?(?:ing)?) (?:pct|rate)|oreb pct", "orbp"), (r"(?:defensive|def) (?:reb(?:ound)?(?:ing)?) (?:pct|rate)|dreb pct", "drbp"),
    (r"(?:stl|steal) (?:pct|rate)", "stlp"), (r"(?:blk|block) (?:pct|rate)", "blkp"), (r"(?:tov|turnover) (?:pct|rate)", "tovp"), (r"points created by assists|points (?:off|from) assists", "astpts"), (r"points per 75(?: possessions)?|pts per 75", "p75"),
    (r"relative (?:true shooting|ts)(?: pct)?|rts(?: pct)?", "rts"), (r"true shooting(?: pct)?|ts(?: pct)?", "ts"), (r"(?:effective|e) ?(?:fg|field goal)(?: pct)?|efg(?: pct)?", "efg"),
    (r"3p(?:a| attempts?) rate|3p rate", "tpar"), (r"(?:ft|free throw)(?: attempt)? rate", "ftr"),
    (r"3pa\b|3p (?:attempts?|attempted|shots|taken)|attempted 3p", "f3a"), (r"(?:shoot(?:ing|s)?|shot) from 3p|3p (?:shooting|shooters?|accuracy)(?: pct)?|(?:shooting |shot )?pct (?:from|on) 3p|3p pct|3 pct|shooting 3p", "f3p"),
    (r"from 3p", "f3p"), (r"3pm\b|3p (?:made|makes?|per game)|made 3p|made from 3p|3p", "f3"), (r"2p (?:shooting|pct)(?: pct)?|pct on 2p", "f2p"), (r"2pa\b|2p attempts?", "f2a"), (r"2p(?:m| made| makes)?", "f2"),
    (r"(?:ft|free throws?|foul (?:shooting|shots?)|foul line)(?: shooting| shooters?)? ?pct|free throw shooting|free throw shooters?|(?:from the|at the) (?:free throw|foul|charity) (?:line|stripe)", "ftp"), (r"fta\b|(?:ft|free throw)s? attempts?|free throws attempted", "fta"), (r"ftm\b|(?:ft|free throw)s?(?: made| makes)?", "ftm"),
    (r"(?:fg|field goal|shooting|shot)s? ?(?:pct)|pct from the field|from the field|shooting splits?|fgp|fg efficiency", "fgp"), (r"fga\b|(?:fg|field goal|shot)s? (?:attempts?|attempted|taken)|shots per game|shots", "fga"), (r"fgm\b|(?:fg|field goal)s?(?: made| makes)?|made shots", "fgm"),
    (r"offensive (?:rebound(?:s|ing|er|ers)?|boards?)|oreb|orb|off reb", "orb"), (r"defensive (?:rebound(?:s|ing|er|ers)?|boards?)|dreb|drb|def reb", "drb"), (r"steals (?:and|plus|\+) blocks|blocks (?:and|plus|\+) steals|stocks", "stocks"),
    (r"triple doubles?|trip dubs?|trip dubs", "td"), (r"double doubles?|dub dubs?", "dd"),
    (r"ppg\b|points?|pts|scor(?:e|es|ed|ing|er|ers)|buckets", "pts"), (r"rpg\b|rebounds?|rebounding|rebounders?|rebs?|boards?|trb", "reb"), (r"apg\b|assists?|asts?|dimes?|passers?|passing|playmakers?", "ast"), (r"spg\b|steals?|stls?|stealers?", "stl"), (r"bpg\b|blocks?|blks?|blocked shots?|shot ?blockers?|swats?|blockers?", "blk"),
    (r"topg\b|turnovers?|tovs?|tos\b", "tov"), (r"mpg\b|minutes?|mins|playing time", "min"), (r"personal fouls?|fouls?|pfs?", "pf"), (r"games played|gp\b|appearances", "gp"), (r"(?:win loss |w l )?record|winning pct|win pct", "rec"),
]
NOUN = {"pts": r"(?:points?|pts|pointers?|balls?|burgers?|bombs?|pieces?|pt)", "reb": r"(?:rebounds?|rebs?|boards?)", "ast": r"(?:assists?|asts?|dimes?)", "stl": r"(?:steals?|stls?)", "blk": r"(?:blocks?|blks?|swats?|blocked shots)", "tov": r"(?:turnovers?|tovs?|tos)",
        "f3a": r"(?:3p attempts?|3pa|attempted 3p|3p attempted)", "f3": r"(?:made 3p|3p made|3pm|3p(?! (?:pct|shooting|rate)))", "fta": r"(?:free throw attempts?|fta|free throws attempted)", "ftm": r"(?:free throws?(?: made)?|ftm|made free throws)", "fga": r"(?:shot attempts?|field goal attempts?|fga|shots)", "fgm": r"(?:field goals?(?: made)?|fgm|made shots|baskets?|fg)",
        "min": r"(?:minutes?|mins?)", "orb": r"(?:offensive (?:rebounds?|boards?)|oreb|orb)", "drb": r"(?:defensive (?:rebounds?|boards?)|dreb|drb)", "pf": r"(?:fouls?)", "stocks": r"(?:stocks|steals plus blocks)", "pra": r"(?:pra)", "gmsc": r"(?:game score)", "pm": r"(?:plusminus)"}

TEAMS = {1: "atlanta hawks|hawks|atlanta|atl", 2: "boston celtics|celtics|celtic|celts|boston|bos", 3: "new orleans pelicans|new orleans hornets|pelicans|pels|new orleans|nola|nop", 4: "chicago bulls|bulls|chicago|chi", 5: "cleveland cavaliers|cavaliers|cavs|cav|cleveland|cle", 6: "dallas mavericks|mavericks|mavs|mav|dallas|dal", 7: "denver nuggets|nuggets|nuggs|denver", 8: "detroit pistons|pistons|detroit|det",
         9: "golden state warriors|golden state|warriors|dubs|gsw", 10: "houston rockets|rockets|houston|hou", 11: "indiana pacers|pacers|pacer|indiana|indy", 12: "los angeles clippers|la clippers|clippers|clips|lac", 13: "los angeles lakers|la lakers|lakers|laker|lal", 14: "miami heat|heat|miami|mia", 15: "milwaukee bucks|bucks|milwaukee|mil", 16: "minnesota timberwolves|timberwolves|twolves|t wolves|wolves|minnesota",
         17: "brooklyn nets|new jersey nets|nets|brooklyn|new jersey|bkn", 18: "new york knicks|knicks|knick|knickerbockers|new york|nyk|ny", 19: "orlando magic|magic|orlando|orl", 20: "philadelphia 76ers|philadelphia sixers|76ers|sixers|sixer|philadelphia|philly|phi", 21: "phoenix suns|suns|phoenix|phx", 22: "portland trail blazers|trail blazers|trailblazers|blazers|portland", 23: "sacramento kings|kings|sacramento|sac",
         24: "san antonio spurs|spurs|san antonio|sas", 25: "oklahoma city thunder|thunder|oklahoma city|okc|seattle supersonics|supersonics|sonics|seattle", 26: "utah jazz|jazz|utah", 27: "washington wizards|wizards|wiz|washington bullets|bullets|washington", 28: "toronto raptors|raptors|raps|toronto|tor", 29: "memphis grizzlies|grizzlies|grizz|memphis|vancouver grizzlies|vancouver", 30: "charlotte hornets|hornets|charlotte bobcats|bobcats|charlotte"}
TEAM = {1: "Hawks", 2: "Celtics", 3: "Pelicans", 4: "Bulls", 5: "Cavaliers", 6: "Mavericks", 7: "Nuggets", 8: "Pistons", 9: "Warriors", 10: "Rockets", 11: "Pacers", 12: "Clippers", 13: "Lakers", 14: "Heat", 15: "Bucks", 16: "Timberwolves", 17: "Nets", 18: "Knicks", 19: "Magic", 20: "76ers", 21: "Suns", 22: "Trail Blazers", 23: "Kings", 24: "Spurs", 25: "Thunder", 26: "Jazz", 27: "Wizards", 28: "Raptors", 29: "Grizzlies", 30: "Hornets"}
THEN = {1: [(1951, "Blackhawks")], 3: [(2013, "Hornets")], 12: [(1978, "Braves")], 20: [(1963, "Nationals")], 23: [(1972, "Royals")], 25: [(2008, "SuperSonics")], 27: [(1962, "Packers"), (1963, "Zephyrs"), (1997, "Bullets")], 30: [(2002, "Hornets"), (2014, "Bobcats")]}


def team_then(t, when, other=""):
    """What a team was called in a season, given as its year or as the day of a game."""
    y = when if isinstance(when, int) else when.year + (when.month >= 10)
    return next((n for last, n in THEN.get(t, []) if y <= last), TEAM.get(t, other))


EAST = [1, 2, 4, 5, 8, 11, 14, 15, 17, 18, 19, 20, 27, 28, 30]
WEST = [t for t in TEAM if t not in EAST]
NICK = {"wemby": "Victor Wembanyama", "wembanyama": "Victor Wembanyama", "alien": "Victor Wembanyama", "greek freak": "Giannis Antetokounmpo", "giannis": "Giannis Antetokounmpo", "sga": "Shai Gilgeous-Alexander", "shai": "Shai Gilgeous-Alexander", "kd": "Kevin Durant", "slim reaper": "Kevin Durant", "steph": "Stephen Curry", "steph curry": "Stephen Curry", "chef curry": "Stephen Curry", "chef": "Stephen Curry",
        "joker": "Nikola Jokic", "the joker": "Nikola Jokic", "big honey": "Nikola Jokic", "ant": "Anthony Edwards", "ant man": "Anthony Edwards", "antman": "Anthony Edwards", "cp3": "Chris Paul", "bron": "LeBron James", "king james": "LeBron James", "lebron": "LeBron James", "lbj": "LeBron James", "the king": "LeBron James", "spida": "Donovan Mitchell", "dame": "Damian Lillard", "dame dolla": "Damian Lillard", "melo": "Carmelo Anthony", "ad": "Anthony Davis", "the brow": "Anthony Davis", "pg13": "Paul George", "pg 13": "Paul George",
        "black mamba": "Kobe Bryant", "mamba": "Kobe Bryant", "kobe": "Kobe Bryant", "mj": "Michael Jordan", "jordan": "Michael Jordan", "his airness": "Michael Jordan", "ai": "Allen Iverson", "the answer": "Allen Iverson", "timmy": "Tim Duncan", "big fundamental": "Tim Duncan", "kg": "Kevin Garnett", "big ticket": "Kevin Garnett", "the beard": "James Harden", "beard": "James Harden", "boogie": "DeMarcus Cousins", "the claw": "Kawhi Leonard", "klaw": "Kawhi Leonard", "kawhi": "Kawhi Leonard", "jimmy buckets": "Jimmy Butler", "jimmy": "Jimmy Butler", "the process": "Joel Embiid", "embiid": "Joel Embiid",
        "ja": "Ja Morant", "zion": "Zion Williamson", "chet": "Chet Holmgren", "cade": "Cade Cunningham", "coop": "Cooper Flagg", "cooper": "Cooper Flagg", "maine event": "Cooper Flagg", "luka magic": "Luka Doncic", "the don": "Luka Doncic", "luka legend": "Luka Doncic", "shaq": "Shaquille O'Neal", "shaquille oneal": "Shaquille O'Neal", "diesel": "Shaquille O'Neal", "russ": "Russell Westbrook", "brodie": "Russell Westbrook", "beastbrook": "Russell Westbrook", "kat": "Karl-Anthony Towns", "bam": "Bam Adebayo", "trae": "Trae Young", "ice trae": "Trae Young", "tatum": "Jayson Tatum", "jt": "Jayson Tatum", "jb": "Jaylen Brown",
        "dbook": "Devin Booker", "d book": "Devin Booker", "book": "Devin Booker", "uncle drew": "Kyrie Irving", "kyrie": "Kyrie Irving", "ky": "Kyrie Irving", "dirk": "Dirk Nowitzki", "d wade": "Dwyane Wade", "dwade": "Dwyane Wade", "flash": "Dwyane Wade", "vinsanity": "Vince Carter", "tmac": "Tracy McGrady", "t mac": "Tracy McGrady", "d rose": "Derrick Rose", "drose": "Derrick Rose", "hakeem": "Hakeem Olajuwon", "the dream": "Hakeem Olajuwon", "the admiral": "David Robinson", "the mailman": "Karl Malone", "the glove": "Gary Payton", "magic johnson": "Magic Johnson", "wilt": "Wilt Chamberlain", "kareem": "Kareem Abdul-Jabbar", "dr j": "Julius Erving",
        "larry legend": "Larry Bird", "big o": "Oscar Robertson", "dejounte": "Dejounte Murray", "lauri": "Lauri Markkanen", "fox": "De'Aaron Fox", "swipa": "De'Aaron Fox", "jdub": "Jalen Williams", "j dub": "Jalen Williams", "dray": "Draymond Green", "splash brother": "Klay Thompson", "manu": "Manu Ginobili", "pau": "Pau Gasol", "nash": "Steve Nash", "yao": "Yao Ming", "rj": "RJ Barrett", "og": "OG Anunoby", "scoot": "Scoot Henderson", "bones": "Bones Hyland", "nembhard": "Andrew Nembhard", "hali": "Tyrese Haliburton", "maxey": "Tyrese Maxey", "lamelo": "LaMelo Ball", "melo ball": "LaMelo Ball", "zo": "Lonzo Ball", "lu dort": "Luguentz Dort", "pistol pete": "Pete Maravich", "sengun": "Alperen Sengun", "kp": "Kristaps Porzingis", "zinger": "Kristaps Porzingis", "unicorn": "Kristaps Porzingis"}
MONTHS = {"january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9, "sept": 9, "sep": 9, "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12}
MON = r"(?:" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")"
NUMS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())} | {"twenty five": 25, "thirty five": 35, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "a hundred": 100, "one hundred": 100, "hundred": 100, "a dozen": 12}
ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10}
SHOTS = {"step": r"step ?backs?", "pull": r"pull ?ups?", "fade": r"fade ?aways?|faders?", "float": r"floaters?|floating|teardrops?", "hook": r"(?:sky ?)?hooks?(?: shots?)?", "layup": r"lay ?ups?|finger rolls?", "dunk": r"dunk(?:s|ed|ing)?|slams?|jams?", "turn": r"turn ?arounds?"}
SHOTNAME = {"step": "step-back", "pull": "pull-up", "fade": "fadeaway", "float": "floater", "hook": "hook shot", "layup": "layup", "dunk": "dunk", "turn": "turnaround"}

STOP = set("""honestly actually basically literally seriously truly a an the is are was were be been being am do does did done has have had having of in on at to for with and or by from his her hers their theirs he she they him them it its i me my we us our you your show tell give get gets got find see look looking want know let lets please pls can could would should what whats which who whos whom whose when where how many much that this these those there here during while
all any some each every game games gm gms matchup player players guy guys nba basketball league hoops average averages averaged averaging avg stat stats statistic statistics number numbers line statline performance performances put up puts drop drops dropped record records post posts posted make makes made making hit hits play plays played playing shoot shoots shooting shot go goes went going time times season seasons year years career
about compared compare comparison versus than so far just also really actually like kind bro yo hey ok okay thanks thank up as if then ever yet s t re ve d ll m rate rates value total totals overall entire whole full still now currently current date list names name dude man bruh lol lmao ur u gimme wanna dropping cooking balling best good great well team teams nbas amount quick question happened occur occurred stand stands reach reached recorded recording recorded logged tally tallied through throughout much since""".split())
# Words the grammar below uses, so they are never mistaken for a surname or "corrected" into one.
VOCAB = STOP | set("night nights evening evenings explosion explosions outburst outbursts eruption eruptions effort efforts showing showings affair affairs award awards honor honors winner winners champion champions championship championships title titles ring rings trophy trophies teammate teammates multiple repeat rookie defensive improved selection selections franchise every history standings schedule scores score next tonight tomorrow yesterday".split()) | set("allow allows allowed allowing defense defence defenses defensive offense offence offenses offensive standings differential difference teams record records winningest gives gave".split()) | set(MONTHS) | set(NUMS) | set(ORD) | set("""vs v against facing without no not excluding exclude except minus cut drop remove ignoring garbage time clutch crunch injury injuries injured exits exit left early hurt pulled benched blowout blowouts close tight won win wins winning lost lose loses losses losing victory victories defeat defeats home road away regular postseason playoff playoffs finals final conference semifinals round quarter quarters qtr half halves overtime ot first last past previous recent latest
next most least fewest highest lowest best worst top bottom leaders leader leading leads led lead rank ranks ranking rankings ranked max maximum min minimum streak streaks consecutive straight row high highs low lows double doubles triple triples quadruple doubledouble points point pts ppg rebounds rebound rpg assists assist apg steals steal spg blocks block bpg turnovers turnover minutes minute mpg threes three pointers pointer free throw throws field goal goals percentage percent pct shooting shooter shooters scorer scorers scoring rebounder rebounders true
effective usage rating offensive defensive net plus plusminus possessions possession per attempts attempt attempted made makes corner midrange paint rim feet foot ft range distance deep downtown layup layups dunk dunks floater floaters fadeaway pullup stepback hook assisted unassisted created rookie sophomore year decade christmas day yesterday tonight today week month days rest back bench starter starting started starts reserve reserves age old turning turned before after until between over under above below least more fewer less exactly better worse who whos
head games eastern western east west all-time alltime history career splits split month opponent season log box highest scored score scores longest shortest current active biggest largest largest average team record rookies lately recently combined together total 3p 2p fg fga fgm ts efg usg bpm vorp ws ortg drtg gmsc pra stocks tov ast reb stl blk step pull fade turn finger mid middy hoop basket lobs slam slams jams teardrop dub dubs stat facing alongside playing starts who guy""".split())
_all = r"(?: (?:teams?|selections?|honou?rs|nods?))*"
HONORS = {  # code: (words, one, many). The first match wins, so the longer phrases come first.
    "fmvp": (r"finals mvps?|finals most valuable players?", "Finals MVP", "Finals MVPs"), "roy": (r"rook(?:ie|ies|e) of the years?|roy", "Rookie of the Year", "Rookie of the Year awards"), "dpoy": (r"defensive players? of the years?|dpoys?", "Defensive Player of the Year", "Defensive Player of the Year awards"),
    "smoy": (r"(?:sixth|6th) (?:man|men|woman) of the years?|6moy|smoy", "Sixth Man of the Year", "Sixth Man of the Year awards"), "mip": (r"most improved players?(?: of the year)?|mips?", "Most Improved Player", "Most Improved Player awards"), "cpoy": (r"clutch players? of the years?|cpoy", "Clutch Player of the Year", "Clutch Player of the Year awards"),
    **{f"allnba{n}": (rf"(?:{w}) team all nba{_all}|all nba (?:{w}) teams?", f"All-NBA {w.split('|')[0].title()} Team", f"All-NBA {w.split('|')[0].title()} Teams") for n, w in ((1, "first|1st"), (2, "second|2nd"), (3, "third|3rd"))},
    **{f"alldef{n}": (rf"(?:{w}) team all defen[sc](?:e|ive){_all}|all defen[sc](?:e|ive) (?:{w}) teams?", f"All-Defensive {w.split('|')[0].title()} Team", f"All-Defensive {w.split('|')[0].title()} Teams") for n, w in ((1, "first|1st"), (2, "second|2nd"))},
    "allnba": (rf"all nba(?: teams?)?{_all}", "All-NBA selection", "All-NBA selections"), "alldef": (rf"all defen[sc](?:e|ive)(?: teams?)?{_all}", "All-Defensive selection", "All-Defensive selections"),
    "allstar": (r"all ?stars?(?: (?:games?|teams?|selections?|appearances?|nods?))*", "All-Star selection", "All-Star selections"),
    "scoring": (r"scoring (?:titles?|champ(?:ion)?(?:ship)?s?|crowns?)", "scoring title", "scoring titles"), "rebounding": (r"rebound(?:ing|s)? (?:titles?|champ(?:ion)?s?|crowns?)", "rebounding title", "rebounding titles"), "assists": (r"assists? (?:titles?|champ(?:ion)?s?|crowns?)", "assist title", "assist titles"),
    "steals": (r"steals? (?:titles?|champ(?:ion)?s?|crowns?)", "steals title", "steals titles"), "blocks": (r"(?:blocks?|shot blocking) (?:titles?|champ(?:ion)?s?|crowns?)", "blocks title", "blocks titles"),
    "mvp": (r"(?:league |regular season )?(?:mvps?|most valuable players?)(?: (?:awards?|trophy|trophies))?", "MVP", "MVPs"), "ring": (r"(?:nba )?(?:championship )?rings?|(?:nba )?(?:championships?|titles?|chips?|champs?|champions?)(?: teams?)?", "championship", "championships"), "awards": (r"awards?|accolades|hono?u?rs|trophies", "award", "awards")}
ABOUT = {"height": r"tall|height", "weight": r"weigh[ts]?|heavy", "dob": r"how old|birthday|birth ?date|date of birth|born", "draft": r"drafted|draft(?: pick| position)?"}
STAT_WORDS = ("scoring", "rebounding", "assists", "steals", "blocks")
TOPICS = [(r"\b(yards|touchdowns?|quarterbacks?|home runs?|rbis?|strikeouts?|hat tricks?|nfl|mlb|nhl|soccer|premier league)\b", "sports other than the NBA yet. To compare players from other sports, go back to the comparison and tap a player"), (r"\b(salar(?:y|ies)|contracts?|paid|earn(?:s|ed|ings)?|net worth|cap hit)\b", "salaries or contracts"), (r"\b(odds|bet(?:s|ting)?|parlay|spread|prop|over under)\b", "betting"), (r"\b(will|predict(?:ion|ions|ed)?|project(?:ion|ed|ions)?|going to win|gonna)\b", "the future"),
          (r"\b((?:defended|guarded|covered) by|matched up)\b", "who was guarding whom"), (r"\b(schedule|next game|play tonight|tomorrow|when do(?:es)? .* play next|tickets?)\b", "schedules"), (r"\b(college|ncaa|duke|high school|euroleague|wnba|g league|summer league|olympics?|fiba)\b", "games outside the NBA"), (r"\b(trade[ds]?|trading|rumou?rs?|free agen(?:t|cy))\b", "trades"),
          (r"\b(girlfriend|wife|married|kids|shoes?|sneakers?|instagram|religion|vertical|wingspan)\b", "a player's life off the court"), (r"\b(all ?star(?: game)?s?)\b", "All-Star games"), (r"\b((?:shot|depth|lineup|rotation|zone|heat) (?:charts?|maps?))\b", "shot charts, depth charts or lineups"), (r"\b(channel|tv|television|stream(?:ing)?|broadcast)\b", "what is on TV"), (r"\b(coach(?:es|ed)?|referees?|refs)\b", "coaches or referees"), (r"\b(deflections?|contested|speed|miles|touches|drives|screens?|charges?|hustle|passes)\b", "camera-tracking stats like touches, drives and deflections")]


# Verbs that change what the number after them means, so they are never waved through.
TURNS = re.compile(r"(?:miss|allow|conced|surrender|giv|guard|defend|contest|need|requir|lack|sit|rest|fac|trail|lead|los|win|won|hold|held|limit|forc|draw|drew|foul|wear|start|finish|averag|follow|assist|cost|pay|turn|avoid|prevent|deny|den|chas|creat|generat|block|swat|reject|bench|suspend|fin|age|combin|split|exceed|beat|cover|share|wait|remain|deflect|chang|protect|wast|fail|refus|dunk|driv|play|pass|receiv|catch|screen|touch|run|travel|foul)\w*$")
INJ = r"(?:injury exits?|injury games?|injur(?:y|ies)(?: shortened)?(?: games?)?|games? (?:he|where he|when he|that he|in which he)? ?(?:left|exited)(?: early)?(?: (?:with|due to|because of|for))?(?: (?:an? )?(?:injury|injured|hurt|injuries))?|(?:early|injured) exits?|games? he (?:got|was) (?:hurt|injured)|when he (?:got hurt|left early))"


CITIES = set("atlanta boston chicago cleveland dallas denver detroit houston indiana memphis miami milwaukee minnesota brooklyn orlando philadelphia philly phoenix portland sacramento toronto utah washington charlotte seattle vancouver".split()) | {"golden state", "new york", "san antonio", "new orleans", "oklahoma city", "los angeles"}
STATWORDS = set("""points point rebounds rebound assists assist steals steal blocks block turnovers turnover minutes minute threes three pointers pointer free throws throw field goals goal percentage percent shooting scoring scorer scorers rebounder
rebounders rebounding true effective usage rating ratings offensive defensive plusminus possessions possession attempts attempt triple double doubles triples efficiency shares fouls dunks layups floaters midrange corner""".split())
FRAME = {"season", "seasons", "game", "games", "average", "averages", "averaged", "career", "playoffs", "against", "stats"}  # say what kind of question it is; none of them turns an answer round
STEER = {w for w in VOCAB - STATWORDS - FRAME if len(w) >= 4 and not re.fullmatch("|".join(f"(?:{r})" for r, _ in WORDS), w) and not any(w in v.split("|") for v in TEAMS.values())}
PLAIN = r"\b(?:stats?|statistics?|stat ?line|numbers|games?|seasons?|career|nba|basketball|hoops|players?|averag\w*|plays?|played|playing|vs|versus|v)\b"  # basketball words the grammar needs no setting for


class Unsure(Exception):
    """The question can't be answered as asked. words: what wasn't understood. options: [(label, new question)]."""
    def __init__(self, msg, words=(), options=(), near=None, rate=False):
        super().__init__(msg)
        self.rate = rate  # the total can't be given, but the rate can
        self.msg, self.words, self.options, self.near = msg, list(words), list(options), near  # near: a query close to this one that can be answered


def edits(a, b, cap=3):
    """Edit distance, counting a swap of two neighbours as one."""
    if abs(len(a) - len(b)) >= cap:
        return cap
    p2, p = None, list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        c = [i]
        for j, y in enumerate(b, 1):
            v = min(p[j] + 1, c[-1] + 1, p[j - 1] + (x != y))
            if p2 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                v = min(v, p2[j - 2] + 1)
            c.append(v)
        if min(c) >= cap:
            return cap
        p2, p = p, c
    return min(p[-1], cap)


# Optionally supply a local word list to keep ordinary words out of spelling repair.
WORDS_FILE = Path(__file__).parent / "data" / "words.txt"
ENGLISH = set(WORDS_FILE.read_text().split()) if WORDS_FILE.is_file() else VOCAB | {"table", "flag", "game", "score"}
SUFFIX = re.compile(r" (?:jr|sr|ii|iii|iv|v)$")


class Names:
    """Everyone who has played, ranked by how likely people are to mean him."""
    def __init__(self, rows):  # (pid, name, career minutes, minutes in the last two seasons, first season, last season)
        self.by, self.full, self.last, self.first = {}, {}, {}, {}
        for pid, n, mins, recent, a, z in rows:
            f = fold(n)
            b = SUFFIX.sub("", f)
            w = mins + 5 * recent
            self.by[pid] = {"pid": pid, "n": n, "f": f, "b": b, "w": w, "a": a, "z": z}
            for k in {f, b}:
                self.full.setdefault(k, []).append(pid)
            t = b.split(" ")
            if len(t) > 1:
                for k in {t[-1], " ".join(t[1:])}:
                    self.last.setdefault(k, []).append(pid)
                self.first.setdefault(t[0], []).append(pid)
        self.tokens = {}
        for idx, k in ((self.last, 1.0), (self.first, .5)):
            for t, ps in idx.items():
                if " " not in t:
                    self.tokens[t] = max(self.tokens.get(t, 0), k * max(self.by[p]["w"] for p in ps))
        self.nick = {k: self.full[fold(v)][0] for k, v in NICK.items() if fold(v) in self.full}
        for k in self.nick:
            if " " not in k:
                self.tokens.setdefault(k, 60000)

    def rank(self, pids, exact=None):
        s = lambda p: self.by[p]["w"] * (1.5 if exact and self.by[p]["f"] == exact else 1)
        return sorted(pids, key=s, reverse=True), s

    def choose(self, pids, said, exact=None):
        r, s = self.rank(dict.fromkeys(pids), exact)
        if len(r) > 1 and s(r[0]) < 2 * s(r[1]):
            full = exact and [p for p in r if self.by[p]["f"] == exact]
            if not full or len(full) > 1:
                raise Unsure(f"Which {said.title()} do you mean?", [said], [(self.label(p), p) for p in r[:5] if s(p) > s(r[0]) * .1])
            r = full + [p for p in r if p not in full]
        return r[0], r[1:4]

    def label(self, p):
        x = self.by[p]
        same = len({q for q in self.full.get(x["f"], [])}) > 1
        return x["n"] + (f" ({x['a'] - 1}–{str(x['z'])[2:]})" if same else "")


def season_label(y):
    return f"{y - 1}-{str(y)[2:]}"


def grammar_words():
    """Every word the grammar can use, read from its own patterns, so the speller never "fixes" one of them."""
    src = " ".join([*(rx for rx, _ in WORDS), *NOUN.values(), *SHOTS.values(), *(rx for rx, _ in TOPICS), *map(inspect.getsource, (Parser.when, Parser.scope, Parser.shots, Parser.conditions, Parser.tail_n, Parser.measures, Parser.intent, Parser.layout, Parser.list_length, Parser.running, Parser.listing))])
    src = re.sub(r"  # .*", "", re.sub(r'"""".*?"""|"""[^"].*?"""', "", src))  # examples in comments and docstrings aren't grammar
    return set(re.findall(r"(?<![A-Za-z\\\\])[a-z]{3,}", src.replace("s?", "s "))) | set(re.findall(r"(?<![A-Za-z\\\\])[a-z]{3,}", src.replace("s?", "").replace("?", "")))


class Parser:
    def __init__(self, names, today=None):
        VOCAB.update(grammar_words())
        self.N, self.today, self.mark, self.skipped = names, today or datetime.date.today(), " | ", []
        self.q, self.f, self.held, self.flags = {}, {}, [], []
        self.cur = self.today.year + (self.today.month >= 9)

    # ----- text helpers -----
    def take(self, rx, fn=None, count=0):
        """Consume every match. fn(match) returning False leaves it in place."""
        hit = 0

        def f(m):
            nonlocal hit
            old = [{k: list(v) if isinstance(v, list) else v for k, v in d.items()} for d in (self.q, self.f)]
            if fn and fn(m) is False:
                return m[0]
            hit += 1
            for was, d, log in zip(old, (self.q, self.f), (self.held, self.flags)):
                for k, v in d.items():
                    if v is not None and v is not False and v != [] and (v != 0 or k in ("home", "win", "start")) and v != was.get(k):
                        log.append((m[0].strip(), k, [x for x in v if x not in (was.get(k) or [])] if isinstance(v, list) and k in ("metrics", "conds", "having", "quals") else v))
            return self.mark
        self.s = re.sub(r"(?<![\w§])(?:" + rx + r")(?![\w§])", f, self.s, count=count)
        self.s = re.sub(r"\s+", " ", self.s)
        return hit

    def has(self, rx):
        return re.search(r"(?<![\w§])(?:" + rx + r")(?![\w§])", self.s)

    # ----- step 1: spelling, shorthand, names -----
    def clean(self, text):
        s = text.lower().replace("’", "'").replace("–", "-").replace("—", " ")
        s = re.sub(r"\b(\d{4})-(\d\d)-(\d\d)\b", r" d\1x\2x\3 ", s)  # before "2026-11" can look like a season
        s = re.sub(r"\+\s*/\s*-|plus[ /-]?minus", " plusminus ", s)
        s = re.sub(r"\b(\d{4})\s*-\s*(\d{2}|\d{4})\b", lambda m: f" y{m[1]}y{m[2]} ", s)
        s = re.sub(r"(?<!\d)'?(\d{2})\s*[-/]\s*'?(\d{2})\b(?!\s*[-/]\s*\d)", lambda m: f" y{m[1]}y{m[2]} " if (int(m[1]) + 1) % 100 == int(m[2]) and not re.match(r"\s*(?:games?|point|line)", s[m.end():]) else m[0], s)
        s = re.sub(r"\b(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b", lambda m: f" d{int(m[3]) + (2000 if len(m[3]) == 2 else 0)}x{m[1]}x{m[2]} ", s)
        s = re.sub(r"\b(\d+)/36\b", r"\1 per 36", s)
        s = s.replace("a/to", "ast to ratio").replace("%", " pct ").replace("&", " and ").replace("w/o", "without").replace("w/", "with ").replace("/", " ")
        s = re.sub(r"'s\b|s'(?=\s)", lambda m: "" if m[0] == "'s" else "s", s)
        s = re.sub(r"(\d)\s*\+", r"\1 plus", s)
        s = fold_num(s)
        s = re.sub(r"\b(?:percentages?|percents?|percentge|pctg|perc)\b", "pct", s)
        s = re.sub(r"\bplus minus\b", "plusminus", s)
        for w in sorted(NUMS, key=len, reverse=True):
            s = re.sub(rf"\b{w}\b(?!\s*(?:way|time all|on one))", str(NUMS[w]), s) if w not in ("three", "one") else s
        s = re.sub(r"\bone (?=(?:games?|season|year)\b)", "1 ", s)
        s = re.sub(r"\b(?:3|three|tre) ?(?:pt|pts|ptr|pters?|ptrs|point|pointers?|p)(?:er|ers)?\b(?!s)", "3p", s)
        s = re.sub(r"\b(?:3s|threes|treys?|3ball|3 ball|three ball|3 balls)\b|\btriples\b(?! doub)|\b3 pct\b|\bthree pct\b", lambda m: "3p pct" if "pct" in m[0] else "3p", s)
        s = re.sub(r"\bfrom (?:deep|downtown|distance|beyond the arc|beyond the 3p line|behind the arc|three|3|range|long range)\b(?! \d)", "from 3p", s)
        s = re.sub(r"\bbeyond the arc\b|\b3p range\b", "3p", s)
        s = re.sub(r"\b(?:2|two) ?(?:pt|ptr|point|pointers?|p)(?:er|ers)?\b(?!s)|\b2s\b|\btwos\b", "2p", s)
        s = re.sub(r"\bin (?:a|1|one|any) (?:single )?(playoff|postseason|finals) game\b", r"in a game in the \1", s)
        s = re.sub(r"\bplayoff career (high|low)", r"career \1 in the playoffs", s)
        s = re.sub(r"\b(?:highest|best|top) scoring (?:game|performance|night)s?\b", "most points in a game", s)
        s = re.sub(r"\b(\d+) (?:most recent|last|latest) games\b", r"last \1 games", s)
        s = re.sub(r"\b(?:most recent|latest|previous) (?=\d)", "last ", s)
        s = re.sub(r"\b(\d+(?: plus| ?\+)) (?:3|three) (?=games?\b)", r"\1 3p ", s)
        s = re.sub(r"\bevery (?=(?:single )?(?:season|year)\b)", "each ", s)
        s = re.sub(r"\b((?:did|does|has|have) .*?) (?:grab(?:bed)?|haul(?:ed)? in|snag(?:ged)?|dish(?:ed)?(?: out)?)(?= (?!\d)|$)", r"\1", s)  # "how many rebounds did he grab"
        s = re.sub(r"\bwins and losses (did|do|does|have|has)\b", r"record \1", s)
        s = re.sub(r"\bthrough (?:the |their |his |each )*(?:first )?(\d+) (?:career )?games\b", r"first \1 games", s)
        s = re.sub(r"\bszn\b", "season", s)
        s = re.sub(r"\bclose (wins|losses)\b", r"\1 in close games", s)
        s = re.sub(r"\b(?:hoist|jack|chuck|launch|heav|huck|fir)(ing|ed|es|s|e)?(?: up)?(?= (?:at least |over |more than |fewer than |under )?\d)", lambda m: "attempt" + {"e": ""}.get(m[1], m[1] or ""), s)
        s = re.sub(r"\b(?:swat|reject|block)\w* ((?:at least |over |more than )?\d+(?: plus| or more)?) shots?\b", r"\1 blocks", s)
        s = re.sub(r"\b(?:attempt(?:s|ed|ing)?|tak(?:es?|ing)|took|shoot(?:s|ing)?) ((?:at least |over |more than |fewer than |under )?\d+(?: plus| or more)?) 3p\b", r"\1 3p attempts", s)
        s = re.sub(r"\bscoring averages?\b", "ppg", s)
        s = re.sub(r"\byrs?\b", "year", s)
        s = re.sub(r"\b(longest|deepest|furthest|farthest) (?:made )?(?:3|three)\b", r"longest 3p", s)
        s = re.sub(r"\b(a|an|any|made|hit|1|one|another|from) three\b", r"\1 3p", s)
        s = re.sub(r"\bthree\b", "3", s)
        s = re.sub(r"\b(\d+)(pts?|points?|pt|rebs?|asts?|min|mins|feet|ft|stl|blk)\b", r"\1 \2", s)
        s = re.sub(r"\bper ?(36|100|75|48)(?: ?(?:min|mins|minutes|poss|possessions))?\b", r"per\1", s)
        return f" {re.sub(r'\s+', ' ', s).strip()} "

    def harmless(self):
        """Drop words that can't change the meaning, and remember them so the answer can say so. Two kinds only:
        a plain verb sitting right in front of "10+ rebounds" (that number is what the verb acts on, unless the verb turns it around), and a word for "game" right behind it."""
        def verb(m):
            w = m[2]
            if w in STOP or w in VOCAB and not re.fullmatch(r"\w+(?:ing|ed)", w) or TURNS.match(w) or not (re.fullmatch(r"\w{2,}(?:ing|ed|es|s|en)", w) or re.search(r"\b(?:does|did|do|he|to|can|could|would)(?: §P\d§)?$", self.s[:m.end(1)].strip())):
                return m[0]
            self.skipped.append((w + " " + (m[3] or "")).strip())
            return m[1] + " ¦"
        self.s = re.sub(r"((?:^|(?<!\S)(?:when|while|by|he|with|where|games|nights|who|and|does|did|do|to|often|times|§P\d§|[|¦])) (?:he |has |have |was |is |ever |he has |had )*)([a-z]+)(?: (up|down|out|in|off|away|home|over|through))? ¦", verb, self.s)
        self.s = re.sub(r"¦ (nights?|explosions?|outbursts?|eruptions?|efforts?|masterpieces?|masterclass(?:es)?|gems?|showings?|affairs?|evenings?|bangers?|displays?)\b", lambda m: self.skipped.append(m[1]) or "¦", self.s)
        self.s = re.sub(r"\bnights? (?=(?:with|when|where|¦))", "games ", self.s).replace("¦", "|")

    def spell(self):
        """Fix typos, but only in words nothing else recognises."""
        out, known = [], self.N.tokens
        nicks = {t for k in self.N.nick for t in k.split()} | {t for v in TEAMS.values() for k in v.split("|") for t in k.split()}
        vocab = {w for w in STATWORDS | FRAME | nicks if len(w) >= 4}  # a fix may give a name or a stat, never a word that steers the question
        toks = self.s.split()
        for i, w in enumerate(toks):
            if re.fullmatch(r"\w{3,}(?:ing|ed)", w) and re.match(r"(?:(?:up|down|out|in|off|away|home|over|at least|more than|fewer than|less than|over|under) )*\d+ ", " ".join(toks[i + 1:i + 5]) + " ") and w not in known:  # "hoisting 10 plus": a verb in front of a number is judged later, not respelled
                out.append(w)
                continue
            if len(w) < 4 or not w.isalpha() or w in VOCAB or w in nicks or w in known or re.fullmatch("|".join(f"(?:{r})" for r, _ in WORDS) + "|" + "|".join(NOUN.values()) + "|" + "|".join(SHOTS.values()), w) or " ".join(toks[max(0, i - 1):i + 1]) in self.N.full:
                out.append(w)
                continue
            cap = 2 if len(w) < 7 else 3
            best = min(((edits(w, v, cap), v[0] != w[0], 0, v) for v in vocab), default=(9, 1, 0, '')) if w not in ENGLISH else (9, 1, 0, '')  # an everyday word is what it says
            name = min(((edits(w, v, cap), v[0] != w[0], -k, v) for v, k in known.items() if len(v) >= 4 and k > 1500 and (w not in ENGLISH or i and f"{toks[i - 1]} {v}" in self.N.full)), default=(9, 1, 0, ''))  # "table" is not Cable, but "cooper flag" is Flagg
            b = name if name[0] < best[0] or (name[0] == best[0] and name[2] < -15000) else best
            steer = min((edits(w, v, cap) for v in STEER), default=9)  # "carreer" is no Carter: when a steering word is as close, nothing is fixed and the answer asks
            if b[0] < cap and (b[0] < steer + (b[2] < -15000) or b is best and b[0] == steer and b[3] in STATWORDS) and b[3] not in STEER:
                self.fixed.append((w, b[3]))
                out.append(b[3])
            else:
                out.append(w)
        self.s = " " + " ".join(out) + " "

    def people(self):
        N, self.pl, self.tm, self.alt = self.N, [], [], {}
        self.loose = {}  # a player or team known only by an everyday word or a city: "price", "snow", "chicago"

        def person(p, others=()):
            if p not in self.pl:
                self.pl.append(p)
            self.alt.setdefault(p, [o for o in others if o != p])
            return f"§P{self.pl.index(p)}§"

        def team(t):
            if t not in self.tm:
                self.tm.append(t)
            return f"§T{self.tm.index(t)}§"
        toks = self.s.split()
        i, out = 0, []
        teams = {k: t for t, v in TEAMS.items() for k in v.split("|")}
        while i < len(toks):
            for n in (4, 3, 2):
                k = " ".join(toks[i:i + n])
                if len(toks[i:i + n]) < n:
                    continue
                if k in teams:
                    out.append(team(teams[k]))
                    if k in CITIES:
                        self.loose[out[-1]] = k
                    break
                if k in N.nick:
                    out.append(person(N.nick[k]))
                    break
                if k in N.full:
                    out.append(person(*N.choose(N.full[k], k, k)))
                    break
                if n == 2 and k.split()[1] in N.last and k.split()[0] not in VOCAB and k.split()[0] not in teams:  # a short or misspelled first name: "steven curry", "vic wembanyama"
                    a, b = k.split()
                    ok = [p for p in N.last[b] if (f := N.by[p]["b"].split()[0]) and (f.startswith(a[:3]) or edits(a, f) <= 1 + (len(a) > 5) or N.nick.get(a) == p)]
                    if ok and a not in N.last:
                        out.append(person(*N.choose(ok, k)))
                        break
            else:
                w = toks[i]
                if w in teams and not (w in ("chi", "mia", "sac", "det", "tor", "mil") and w in N.first and False):
                    out.append(team(teams[w]))
                    if w in CITIES:
                        self.loose[out[-1]] = w
                elif w in N.nick:
                    out.append(person(N.nick[w]))
                elif w not in VOCAB and not w.startswith("§") and len(w) > 2 and (w in N.last or w in N.first):
                    ids = {}
                    for p in N.last.get(w, []):
                        ids[p] = 1
                    s = lambda p: N.by[p]["w"] * (1 if p in N.last.get(w, []) else .35)
                    r = sorted({*N.last.get(w, []), *N.first.get(w, [])}, key=s, reverse=True)
                    if N.by[r[0]]["w"] < 1500:  # nobody means a player this obscure by one name alone
                        out.append(w)
                        i += 1
                        continue
                    if len(r) > 1 and s(r[0]) < (1.8 if r[0] in N.last.get(w, []) else 3) * s(r[1]):
                        raise Unsure(f"Which {w.title()} do you mean?", [w], [(N.label(p), p) for p in r[:5] if s(p) > .15 * s(r[0])])
                    out.append(person(r[0], r[1:4]))
                    if w in ENGLISH:
                        self.loose[out[-1]] = w
                elif w == "la":
                    raise Unsure("Lakers or Clippers?", ["la"], [("Lakers", "t:lakers"), ("Clippers", "t:clippers")])
                else:
                    out.append(w)
                i += 1
                continue
            i += n
        self.s = " " + " ".join(out) + " "

    # ----- step 2: when -----
    def year(self, a, b=None):
        a = int(a)
        if len(str(a)) <= 2:
            a += 2000 if a < 50 else 1900
        if b is None:
            return a
        b = int(b) if len(b) == 4 else a // 100 * 100 + int(b)
        return b + 100 if b < a else b

    def when(self):
        q, cur, T = self.q, self.cur, self.today
        D = datetime.date

        def seasons(a, b=None):
            q["seasons"] = [max(a, 1947), min(b or a, cur)] if a <= cur else [a, b or a]

        def on(m):  # one date expression -> (from, to)
            x = m.strip()
            if g := re.fullmatch(r"d(\d{4})x(\d+)x(\d+)", x):
                d = D(int(g[1]), int(g[2]), int(g[3]))
                return d, d
            if g := re.fullmatch(rf"(?:({MON}) )?(\d{{1,2}})?(?:st|nd|rd|th)?(?: of)?(?: ?({MON}))? ?(\d{{4}})?", x):
                mo = MONTHS.get(g[1] or g[3] or "")
                if not mo:
                    return None
                y = int(g[4]) if g[4] else T.year if (mo, int(g[2] or 1)) <= (T.month, T.day) else T.year - 1
                try:
                    return (D(y, mo, int(g[2])),) * 2 if g[2] else (D(y, mo, 1), D(y, mo, calendar.monthrange(y, mo)[1]))
                except ValueError:
                    return None
            if g := re.fullmatch(r"christmas(?: day)?(?: (\d{4}))?", x):
                y = int(g[1]) if g[1] else T.year if (T.month, T.day) >= (12, 25) else T.year - 1
                return D(y, 12, 25), D(y, 12, 25)
            if g := re.fullmatch(r"new years(?: day)? (\d{4})", x):
                return (datetime.date(int(g[1]), 1, 1),) * 2
            if x in ("new years", "new years day"):
                return D(T.year, 1, 1), D(T.year, 1, 1)
        DATE = rf"d\d{{4}}x\d+x\d+|{MON}(?: \d{{1,2}}(?:st|nd|rd|th)?)?(?: \d{{4}})?|\d{{1,2}}(?:st|nd|rd|th)? (?:of )?{MON}(?: \d{{4}})?|christmas(?: day)?(?: \d{{4}})?|new years(?: day)?(?: \d{{4}})?"
        YR = r"(?:y(\d{2,4})y(\d{2,4})|(?:the )?((?:19|20)\d\d))"

        def span(x, y):
            """Two dates where one or both leave out the year: the most recent stretch that runs forwards."""
            a, b = on(x), (T, T) if y in ("now", "today") else on(y)
            if not a or not b:
                return False
            said = lambda z: re.search(r"\d{4}", z)
            move = lambda d, n: d.replace(year=d.year + n, day=min(d.day, 28) if d.month == 2 else d.day)
            if a[0] > b[1] and not said(x):
                a = (move(a[0], b[1].year - a[0].year - ((a[0].month, a[0].day) > (b[1].month, b[1].day))),)
            elif a[0] > b[1] and not said(y):
                b = (None, move(b[1], a[0].year - b[1].year + ((a[0].month, a[0].day) > (b[1].month, b[1].day))))
            elif said(y) and not said(x) or not said(y) and said(x):
                if not said(x):
                    a = (move(a[0], b[1].year - a[0].year - ((a[0].month, a[0].day) > (b[1].month, b[1].day))),)
                else:
                    b = (None, move(b[1], a[0].year - b[1].year + ((a[0].month, a[0].day) > (b[1].month, b[1].day))))
            return dates(a[0], b[1])

        def yr(m, i=1):
            return self.year(m[i], m[i + 1]) if m[i] else int(m[i + 2])

        def dates(a, b):
            q["dates"] = [a.isoformat() if a else None, b.isoformat() if b else None]
        sfx = r"(?: (?:nba )?(?:seasons?|campaign|year))?"
        self.take(rf"(?:as of|as at)(?: the (end|start|beginning) of)? (?:({DATE})|today|right now|now|tonight|this morning)", lambda m: False if m[2] and not (a := on(m[2])) else q.update(asof=(a[1] if m[2] and m[1] in (None, "end") else a[0] if m[2] else T).isoformat()))
        self.take(r"(?:as of )?(?:right now|at the moment|at present|as (?:things|it) stands?|presently)", lambda m: None)
        # Ranges first
        self.take(rf"(?:from |between )?(?:the )?{YR}{sfx} (?:to|through|thru|until|and|til|till) (?:the )?{YR}{sfx}", lambda m: seasons(yr(m), yr(m, 4)))
        self.take(rf"(?:from |between )({DATE}) (?:to|through|thru|until|and|til|till) ({DATE}|now|today)", lambda m: span(m[1], m[2]))
        self.take(rf"(?:since|from) (?:the )?(?:start of )?(?:the )?{YR}{sfx}(?: on(?:wards?)?)?(?: started)?" if self.has(rf"since (?:the )?(?:start of )?(?:the )?{YR}") or self.has(rf"from {YR}{sfx} on") else r"\bzzz", lambda m: seasons(yr(m), cur))
        self.take(rf"since ({DATE})", lambda m: False if not (a := on(m[1])) else dates(a[0], None))
        self.take(rf"(?:before|prior to) (?:the )?{YR}{sfx}", lambda m: seasons(1947, yr(m) - 1))
        self.take(rf"after (?:the )?{YR}{sfx}", lambda m: seasons(yr(m) + 1, cur))
        self.take(rf"(?:before|until|prior to) ({DATE})", lambda m: False if not (a := on(m[1])) else dates(None, a[0] - datetime.timedelta(1)))
        self.take(rf"(?:through|thru|up to|up until|by) ({DATE}|today|yesterday|last night)", lambda m: False if not (a := on(m[1]) or (T if m[1] == "today" else T - datetime.timedelta(1),) * 2) else q.update(asof=a[1].isoformat()))
        self.take(rf"after ({DATE})", lambda m: False if not (a := on(m[1])) else dates(a[1] + datetime.timedelta(1), None))
        self.take(r"(?:in )?(?:the )?y(\d{4})y(\d{2,4})" + sfx, lambda m: (lambda a, b: seasons(b) if b == a + 1 else seasons(a, b))(int(m[1]), self.year(m[1], m[2])))
        self.take(r"(?:in )?(?:the )?y(\d{2})y(\d{2})" + sfx, lambda m: seasons(self.year(m[1], m[2])))
        self.take(r"(?:in |during )?(?:the )?((?:19|20)\d)0 ?s", lambda m: seasons(int(m[1]) * 10 + 1, int(m[1]) * 10 + 10))
        self.take(r"(?:in |during )?the ([5-9])0 ?s", lambda m: seasons(1900 + int(m[1]) * 10 + 1, 1900 + int(m[1]) * 10 + 10))
        self.take(r"(?:(?:over |in |for |during |through )?(?:the |his |her |their )?(?:last|past|previous|most recent) (\d+) (?:seasons?|years?)|last couple (?:of )?(?:seasons?|years?))", lambda m: seasons(cur - int(m[1] or 2) + 1, cur))
        self.take(r"(?:over |in |for |during |through )?(?:the |his |her |their )?first (\d+) (?:seasons?|years?)(?: in the (?:nba|league))?", lambda m: q.update(nth=[1, int(m[1])]))
        self.take(r"(?:in |as |during )?(?:a |an |the |his |her |their )?(?:rookie|rooke|freshman)(?: (?:season|year|campaign))?s?", lambda m: q.update(nth=[1, 1]))
        self.take(r"(?:in |as |during )?(?:a |the |his |her |their )?sophomore(?: (?:season|year|campaign))?", lambda m: q.update(nth=[2, 2]))
        self.take(r"(?:in |during )?(?:a |the |his |her |their )?(" + "|".join(ORD) + r"|\d+(?:st|nd|rd|th)) (?:season|year)(?: in the (?:nba|league))?", lambda m: q.update(nth=[n := ORD.get(m[1]) or int(re.sub(r"\D", "", m[1])), n]))
        self.take(r"(?:so far )?(?:in |during |for )?(?:this|the current|current) (?:nba )?(?:season|year|campaign)(?: so far)?|so far this (?:season|year)|the season so far|(?:of|on|for) the (?:season|year)(?! \\d)", lambda m: seasons(cur))
        self.take(r"(?:in |during |from )?(?:the )?(?:last|previous|prior) (?:nba )?(?:season|year|campaign)", lambda m: seasons(cur - 1))
        week = T - datetime.timedelta(T.weekday())
        first = T.replace(day=1)
        for rx, a, b in ((r"(?:last night|yesterday)(?:s)?(?: games?)?", T - datetime.timedelta(1), T - datetime.timedelta(1)), (r"tonight|today", T, T), (r"(?:in |over |during )?(?:the )?(?:last|past) week", T - datetime.timedelta(7), T), (r"this week", week, T), (r"(?:in |over )?(?:the )?(?:past|last) month" if not self.has("last month") else r"(?:in )?the (?:past|last) month", T - datetime.timedelta(30), T),
                         (r"(?:in |during )?last month", (first - datetime.timedelta(1)).replace(day=1), first - datetime.timedelta(1)), (r"(?:in |during )?this month", first, T)):
            self.take(rx, lambda m: dates(a, b))
        self.take(r"(?:in |over )?(?:the )?(?:last|past) (\d+) days", lambda m: dates(T - datetime.timedelta(int(m[1])), T))
        self.take(r"(?:in |over )?(?:the )?(?:last|past) (\d+) weeks", lambda m: dates(T - datetime.timedelta(7 * int(m[1])), T))
        self.take(rf"(?:on |in |during )({MON}(?: \d{{1,2}}(?:st|nd|rd|th)?)? \d{{4}}|{MON} \d{{1,2}}(?:st|nd|rd|th)?|d\d{{4}}x\d+x\d+)|({MON} \d{{1,2}}(?:st|nd|rd|th)?(?: \d{{4}})?|{MON} \d{{4}}|d\d{{4}}x\d+x\d+)", lambda m: False if not (a := on(m[1] or m[2])) else dates(*a))
        self.take(r"(?:on |in )?christmas(?: day)?(?: games?)?(?: (\d{4}))?", lambda m: dates(*on("christmas " + m[1])) if m[1] else q.update(xmas=1))
        mons = [k for k in MONTHS if k not in ("may", "mar")]
        months = rf"(?:in |during |for |the month of )*((?:{MON})(?: (?:and|or) (?:{MON}))*)" if self.has(rf"(?:in|during|for|of) {MON}") else rf"((?:{'|'.join(mons)})(?: (?:and|or) (?:{'|'.join(mons)}))*)"
        self.take(months + r"(?: games?)?", lambda m: q.update(months=[MONTHS[w] for w in m[1].split() if w in MONTHS]))
        self.take(r"(?:in |during |for |from |the )*((?:19|20)\d\d)" + sfx, lambda m: (seasons(int(m[1])), q.update(bare=int(m[1]))) if not re.search(r"season|playoff|postseason|final", m[0] + self.s[m.end():m.end() + 14]) else seasons(int(m[1])))
        self.take(r"(?:before|until) (?:turning|he turned|age|his) (\d\d)(?:th birthday|st birthday|nd birthday|rd birthday)?", lambda m: q.update(age=[0, int(m[1]) - 1]))
        self.take(r"(?:after|since) (?:turning|he turned|age) (\d\d)", lambda m: q.update(age=[int(m[1]), 99]))
        self.take(r"(?:at |when he was |when |in his )?(?:the )?age(?:d)? (?:of )?(\d\d)(?: season)?", lambda m: q.update(age=[int(m[1]), int(m[1])]))
        self.take(r"(?:when he was |at |as a )?(\d\d) years? old|(?:when |while )he was (\d\d)(?! (?:points|pts))", lambda m: q.update(age=[int(m[1] or m[2])] * 2))
        self.take(r"(?:in |during |over |of |for |throughout )?(?:his |her |their |the |nba |a )*(?:whole |entire |full )?(?:career|all ?time|history|nba history|of all time)|\bever\b|ever|all time", lambda m: q.update(career=1))
        # Kind of game
        self.take(r"(?:in |during |of )?(?:the )?(?:eastern |western |east |west )(?:conference |conf )?(?:semi ?finals?|semis)(?: series)?|(?:in |during |of )?(?:the )?(?:conference |conf )(?:semi ?finals?|semis)(?: series)?", lambda m: q.update(ty=3, rnd=2))
        self.take(r"(?:in |during )?(?:the )?(?:nba )?finals(?: games?)?" if not self.has("(?:conference|conf|east|west|eastern|western) finals?") else r"(?:in |during )?(?:the )?(?:eastern |western |east |west )?(?:conference|conf)? ?finals?(?: games?)?", lambda m: q.update(ty=3, rnd=3 if re.search("conf|east|west", m[0]) else 4))
        self.take(r"(?:in |during |of )?(?:the )?(?:(first|1st|opening|second|2nd) round|(?:eastern |western |east |west )?(?:conference |conf )?(?:semi ?finals?|semis))(?: games?| series)?", lambda m: q.update(ty=3, rnd=1 if m[1] in ("first", "1st", "opening") else 2))
        self.take(r"(?:everything |all games |all |anything )?(?:not|except(?: for)?|outside(?: of)?|other than|aside from|apart from|besides|but|minus|not counting|leaving out|excluding|without|no|never) (?:in |the |during |counting |for |any )*(?:playoffs?|post ?season)(?: games?| stats?)?", lambda m: q.update(ty=2))
        self.take(r"only (?:in |during |from )?(?:the )?(?:playoffs?|post ?season)(?: games?)?", lambda m: q.update(ty=3))
        self.take(r"(?:including|counting|plus|with|and) (?:the )?(?:playoffs?|post ?season)(?: games?)?(?: included)?|(?:playoffs?|post ?season) included|regular season (?:and|plus) (?:the )?(?:playoffs?|post ?season)|playoffs and regular season", lambda m: False if re.match("with|and", m[0]) and not self.has("regular season") and "included" not in m[0] else q.update(ty=23))
        self.take(r"(?:not |excluding |without |no )(?:the |counting )?(?:playoffs?|post ?season)|(?:in |during )?(?:the )?(?:regular|reg) season(?: games?)?(?: only)?", lambda m: q.update(ty=2))
        self.take(r"(?:in |during )?(?:the )?(?:playoffs?|post ?season|playoff games?)(?: games?)?(?: only)?", lambda m: q.update(ty=3))

    # ----- step 3: which games -----
    def scope(self):
        q = self.q
        neg = r"(?:without|w o|no|excluding|exclude|minus|cut|cutting|drop|dropping|remove|removing|ignoring|ignore|not counting|except(?: for)?|less|taking out|take out)(?: (?:the|any|all|his|out))*"
        gt = r"(?:garbage(?: time)?|garb time|garbage minutes)(?: (?:minutes|removed|excluded|out|cut))?"
        items = {"garb": gt, "inj": INJ, "pull": r"(?:games? (?:he|where he) (?:was|got) (?:pulled|benched)|pulled games?|benchings?|pulls)", "blow": r"blow ?outs?(?: games?)?"}
        one = "(?:" + "|".join(items.values()) + ")"
        self.take(rf"{neg} {one}(?: (?:and |or )*(?:{neg} )?{one})+", lambda m: q.update({k: 1 for k, rx in items.items() if re.search(rx, m[0])}))
        self.take(rf"{neg} {gt}|(?:garbage time|garbage) (?:removed|excluded|cut|cut out|filtered|taken out)|non garbage(?: time)?|outside (?:of )?{gt}", lambda m: q.update(garb=1))
        self.take(rf"(?:including|with|counting) {gt}", lambda m: q.update(garb=0))
        self.take(rf"(?:in|during) {gt}|{gt}", lambda m: q.update(garb=2))
        inj = INJ
        self.take(rf"{neg} {inj}(?: (?:or|and) (?:pulled games?|benchings?))?", lambda m: q.update(inj=1, **({"pull": 1} if re.search("pulled|bench", m[0]) else {})))
        self.take(rf"(?:with|including|counting) {inj}", lambda m: q.update(inj=0))
        self.take(rf"{neg} (?:games? (?:he|where he) (?:was|got) (?:pulled|benched)|pulled games?|benchings?)", lambda m: q.update(pull=1))
        self.take(rf"{neg} blow ?outs?(?: games?)?", lambda m: q.update(blow=1))
        # clutch and parts of a game
        self.take(r"(?:in |during )?(?:the )?(?:clutch|crunch)(?: time| situations?| minutes)?", lambda m: q.update(clutch=1))
        o = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4}
        self.take(r"(?:in |during )?(?:the |a )?(" + "|".join(o) + r") (?:quarters?|qtrs?|q)(?: (?:and|or) (?:overtime|ot))?", lambda m: q.update(qs=sorted({*q.get("qs", []), o[m[1]]} | ({5} if re.search("overtime|ot$", m[0]) else set()))))
        self.take(r"(?:in |during )?(?:the )?(?:q([1-4])|([1-4])q)", lambda m: q.update(qs=[int(m[1] or m[2])]))
        self.take(r"(?:in |during )?(?:the )?(first|1st|second|2nd) (?:half|halves)", lambda m: q.update(qs=[1, 2] if o[m[1]] == 1 else [3, 4]))
        self.take(r"(?:in |during )?(?:overtimes?|ot)(?: games?)?", lambda m: q.update(qs=[5]))
        self.take(r"(?:in|for) (?:a|one|1|any|single) (quarter|half)|(quarter|half) (?:high|record)|single (quarter|half)", lambda m: q.update(unit=m[1] or m[2] or m[3]))
        # result
        self.take(r"(?:in |during )?(?:close|tight|one possession) (?:games?|wins|losses|ones)", lambda m: (q.update(margin=[0, 3 if "possession" in m[0] else 5]), q.update(win=1) if "wins" in m[0] else q.update(win=0) if "losses" in m[0] else None))
        self.take(r"(?:in )?blow ?out (wins|losses)|(?:in )?blow ?outs?(?: games?)?", lambda m: (q.update(margin=[20, 200]), q.update(win=int(m[1] == "wins")) if m[1] else None))
        self.take(r"(?:in |when )?(?:games? )?(won|wins|winning|lost|losses|losing|decided)(?: games)? by (?:at least |more than |over )?(\d+) ?(plus|or more|or fewer|or less)?(?: points?| pts)?(?: or (more|fewer|less))?", lambda m: q.update(margin=[0, int(m[2])] if re.search("fewer|less", m[0]) else [int(m[2]) + bool(re.search("more than|over", m[0])), 200], **({"win": 1} if m[1][:1] == "w" else {"win": 0} if m[1][:1] == "l" else {})))
        self.take(r"(?:in games )?(?:decided by |within )(?:under |fewer than |less than )?(\d+)(?: points?| pts)?(?: or (?:fewer|less))?", lambda m: q.update(margin=[0, int(m[1])]))
        # Opponents, teammates, team
        self.take(r"(?:vs|v|versus|against|facing|playing) (?:the |teams (?:from|in) (?:the )?)?(eastern|western|east|west)(?: conference| conf)?(?: teams?| opponents?)?", lambda m: q.update(opp=EAST if m[1][0] == "e" else WEST, conf=1))
        tms = r"§T\d§(?:(?: (?:and|or))? (?:the )?§T\d§)*"
        ids = lambda x, k="T": [(self.tm if k == "T" else self.pl)[int(i)] for i in re.findall(rf"§{k}(\d)§", x)]
        if not (self.has(rf"^ ?(?:the )?§T\d§") and not self.pl):
            self.take(rf"(?:(?:in )?games )?(?:vs|v|versus|against|facing|playing|over) (?:the )?({tms})", lambda m: q.update(opp=ids(m[1])))
            self.take(rf"(?:at|in) (?:the )?(§T\d§)(?! (?:uniform|jersey))", lambda m: q.update(opp=ids(m[1]), home=0) if self.pl else False)
        play = r"(?: (?:in the lineup|in|on the (?:floor|court|team)|plays?|playing|played))?"
        out = r"(?:(?:when|with|if|games?)(?: where)? (§P\d§) (?:(?:is |was )?(?:out|absent|injured|sidelined|off)|did ?n[o']?t play|does ?n[o']?t play|didnt play|doesnt play|sits|sat|not playing|misses|missed))"
        self.take(out, lambda m: q.update(wo=ids(m[1], "P")[0]))
        self.take(rf"(?:without|w o) (§P\d§){play}", lambda m: q.update(wo=ids(m[1], "P")[0]))
        if re.match(r"\s*(?:playing )?(?:with|alongside|next to) §P0§[ ,|]*(?:how many |what (?:is|was) |§P1§)", self.s) and len(self.pl) == 2:  # "with davis, lebron points"
            self.take(r"(?:playing )?(?:with|alongside|next to) (§P0§)", lambda m: q.update(wi=ids(m[1], "P")[0]), 1)
        if self.has(rf"(?:with|when|alongside|next to|playing with|when playing with) §P\d§") and (len(self.pl) > 1 or self.tm):
            self.take(rf"(?:playing |when playing )?(?:with|when|alongside|next to) (§P[1-9]§|§P0§(?= (?:plays|playing|is playing|in the lineup))){play}(?: (?:is )?(?:plays|playing))?", lambda m: q.update(wi=ids(m[1], "P")[0]))
        # Where, how he played
        self.take(r"home (?:and|vs|versus|or) (?:away|road)(?: splits?)?|(?:home|road)[ /]+(?:away|home) splits?", lambda m: q.update(by="home"))
        self.take(r"(?:in )?wins? (?:and|vs|versus|or) loss(?:es)?(?: splits?)?|win loss splits?", lambda m: q.update(by="win"))
        self.take(r"(?:splits? |broken down |split )?by (season|year|month|opponent|team|quarter)|(monthly|quarterly|yearly|season by season|year by year|quarter by quarter|month by month|annually|season to season|year over year)(?: splits?)?|(?:in |for |of )?(?:every|each)(?: single)? (?:season|year)|per (?:season|year)|(?:his )?(?:monthly) splits?", lambda m: q.update(by={"y": "season", "s": "season", "m": "month", "o": "opp", "t": "opp", "q": "quarter", "a": "season"}[(m[1] or m[2] or "s")[0]]))
        self.take(r"(?:at |in |his )?home(?: games?)?(?: only)?", lambda m: q.update(home=1))
        self.take(r"(?:on the |in |his )?(?:road|away)(?: games?)?(?: only)?", lambda m: q.update(home=0))
        self.take(r"as (?:a )?starters?|when (?:he )?start(?:s|ing|ed)|(?:in )?games? (?:he )?started|in (?:his )?starts", lambda m: q.update(start=1))
        self.take(r"off (?:of )?the bench|(?:as |in )?(?:a )?(?:bench|reserves?|sixth man)(?: role| games?)?|from the bench|coming off the bench", lambda m: q.update(start=0))
        self.take(r"(?:on |in |the )*(?:second (?:night|half|leg) of (?:a )?)?back ?to ?backs?(?: games?)?|(?:on |with )?(?:no|zero|0) (?:days? )?(?:of )?rest", lambda m: q.update(rest=[0, 0]))
        self.take(r"(?:on |with )?(?:less|fewer) than (\d) days?(?: of)? rest", lambda m: q.update(rest=[0, max(0, int(m[1]) - 1)]))
        self.take(r"(?:on |with )?(\d) ?(plus|or more)? days? (?:of |off )?(?:rest)?(?: or more)?", lambda m: q.update(rest=[int(m[1]), 99 if re.search("plus|more", m[0]) else int(m[1])]))
        mn = NOUN["min"]
        self.take(rf"(?:when |while |in games |games |with )*(?:he )?(?:playing|plays|played|play|logging|with)? ?(at least|over|more than|under|fewer than|less than|exactly|at most|up to)? ?(\d+) ?(plus|or more|or fewer|or less)? {mn}(?: (?:or (?:more|less|fewer)|plus))?(?: games?| played)?(?! per)", self.minutes)
        self.take(rf"(?:playing |plays )?between (\d+) and (\d+) {mn}|(\d+) to (\d+) {mn}", lambda m: q.update(mins=[int(m[1] or m[3]), int(m[2] or m[4])]))

    def minutes(self, m):
        n, t = int(m[2]), m[0]
        self.q["mins"] = [0, n - bool(re.search("under|fewer than|less than", t))] if re.search("under|fewer|less|at most|up to", t) else [n, n] if "exactly" in t else [n + bool(re.search("over|more than", t)), 99]

    # ----- step 4: shots -----
    def shots(self):
        q, sh = self.q, {}
        self.take(r"(?:the )?longest(?: made)?(?: (?:3p|shot|basket|bucket|field goal|make))(?: made)?", lambda m: (sh.update(far=1), sh.update(three=1) if "3p" in m[0] else None))
        for k, rx in SHOTS.items():
            self.take(rx, lambda m: sh.update(kind=k))
        self.take(r"alley ?oops?|lobs?", lambda m: sh.update(x="oop"))
        self.take(r"(?:from |in )?(?:the )?(?:left |right )?corners?", lambda m: sh.update(corner=1, three=1))
        self.take(r"above the break", lambda m: sh.update(corner=0, three=1))
        self.take(r"unassisted|self created|off the dribble|isolation|iso", lambda m: sh.update(ast=0) if not re.search("iso|dribble", m[0]) else False)
        self.take(r"assisted|catch and shoot", lambda m: sh.update(ast=1) if m[0] == "assisted" else False)
        ft = r"(?:feet|foot|ft|footers?)"
        self.take(rf"(?:from |between )?(?:between )?(\d+) (?:to |and )?(\d+) {ft}(?: away| out| range)?", lambda m: sh.update(lo=int(m[1]), hi=int(m[2])))
        self.take(rf"(?:from |shots? |at )?(?:beyond |over |more than |at least |outside |farther than |further than |deeper than )(\d+) ?(?:plus )?{ft}(?: away| out| range)?(?: or (?:more|longer|deeper))?|(?:from )?(\d+) ?(?:plus|or more) {ft}(?: away| out| range)?|(?:from )?(\d+) {ft} (?:and (?:out|beyond|deeper)|or (?:more|longer|deeper|farther|further)|plus)", lambda m: sh.update(lo=int(m[1] or m[2] or m[3])))
        self.take(rf"(?:from )?(\d+) {ft}(?= (?:attempted |made )?3p\b)", lambda m: sh.update(lo=int(m[1])))
        self.take(rf"(?:from )?(?:within|inside|under|less than|closer than)(?: of)? (\d+) {ft}(?: of the (?:rim|basket|hoop))?", lambda m: sh.update(hi=int(m[1])))
        self.take(r"(?:shots? |finishing |finishes )?(?:at|around|near) the (?:rim|basket|hoop)|rim (?:finishing|attempts|shots)|at rim|restricted area", lambda m: sh.update(hi=3, three=0))
        self.take(r"(?:from |in )?(?:the )?mid ?range(?: (?:shots?|jumpers?))?|(?:from )?(?:the )?middy|(?:from )?mid", lambda m: sh.update(lo=10, three=0))
        self.take(r"(?:shots? )?(?:in|inside|from) the paint(?: shots?)?|paint(?: shots?| scoring|(?= points))", lambda m: sh.update(paint=1, three=0))
        if not sh:
            return
        self.take(r"(?:3|3p) (?:point )?shooters?|shooters?", lambda m: q.update(smetric="pct"))
        self.take(r"(?:attempted |made )?3p(?: (?:jumpers?|shots?))?", lambda m: sh.update(three=1))
        self.take(r"(?:made )?2p(?: (?:jumpers?|shots?))?", lambda m: sh.update(three=0))
        self.take(r"how many|number of|total|made|makes|count", lambda m: q.update(agg="total") if m[0] != "made" and m[0] != "makes" else None)
        self.take(r"per game|a game", lambda m: q.update(agg="avg"))
        self.take(r"points|pts|scoring|scored", lambda m: q.update(smetric="pts"))
        self.take(r"(?:fg|field goals?|shooting|shots?)? ?pct|accuracy|efficien(?:t|cy)|(?:how (?:well|good|often)|shoot(?:s|ing)?|jumpers?|shots?|jump shots?|baskets?|field goals?|fg|buckets|finish(?:es|ing|er)?|finishes)|attempts?|attempted|taken|take", lambda m: q.update(smetric="pct" if re.search("pct|accur|effic|well|good|shooting", m[0]) else "att" if re.search("attempt|take", m[0]) else q.get("smetric")))
        q["shot"] = sh

    # ----- step 5: conditions like "40 point" -----
    def conditions(self):
        q, C, H = self.q, self.q["conds"], self.q["having"]
        self.s = re.sub(r"\b(per game)(?= (?:with|when|if|while|in)\b)", r"\1 |", self.s)  # "per game with 10 rebounds" is not "game with 10 rebounds"
        lead = r"(?:(at least|min|minimum|min of|minimum of|over|more than|above|exactly|under|below|fewer than|less than|no more than|at most|up to) )?"
        tail = r"(?: (plus|or more|or better|or fewer|or less|and up|exactly))?"

        def add(k, n, words, after=""):
            n = float(n)
            words = f"{words or ''} {after or ''}"
            op = "<=" if re.search("under|below|fewer|less|no more|at most|up to", words) else "=" if "exactly" in words else ">="
            if re.search("fewer than|less than|under|below", words):
                op = "<"
            elif re.search(r"over|more than|above", words) and not re.search("no more", words):
                op = ">"
            pct = k in ("fgp", "f3p", "ftp", "ts", "efg", "f2p")
            return {"k": k, "op": op, "v": n / 100 if pct else int(n) if n == int(n) else n}
        # minimums for a leaderboard
        att = r"(attempts?|att|shots|3pa|fga|fta|3p attempts?|3p|makes|made|games?(?: played)?|gp|starts|minutes|mins|points|fgm|ftm|3pm)"
        def qual(m):
            u = m[3]
            k = "gp" if re.match("games?|gp", u) else "min" if u.startswith("min") else "f3a" if u.startswith("3p") and u not in ("3pm",) else "fta" if u == "fta" else "fga" if u in ("fga", "shots") else "pts" if u == "points" else {"3pm": "f3", "fgm": "fgm", "ftm": "ftm"}.get(u) or ("made" if u in ("makes", "made") else "att")
            n = float(m[2])
            per = bool(m[4]) or (k not in ("gp",) and n <= (48 if k == "min" else 15) and not re.search("total", m[0]))
            q["quals"].append({"k": k, "v": int(n) if n == int(n) else n, "per": int(per and k != "gp")})
        self.take(rf"(?:with )?(?:a )?(min|minimum|at least|mins|qualified)(?: of)? (\d+(?:\.\d+)?)(?: plus)? {att}( per game| a game| pg)?(?: total)?", qual) if not self.pl and not self.has(r"(?:games? with|scored|had) (?:at least|min)") else None
        self.take(r"(?:among )?(?:qualified|qualifying|qualifiers)(?: players?)?(?: only)?")
        if not self.pl:  # "averaging 25 points and 10 rebounds": the second number is an average too
            each = rf"(?:at least |over |more than )?\d+(?:\.\d+)?(?: plus| or more)? (?:{'|'.join(NOUN.values())})(?!\w)(?: per game| a game)?"
            self.s = re.sub(rf"\baverag(?:e|es|ed|ing) {each}(?:,? (?:and )?{each})+", lambda m: re.sub(each, lambda z: re.sub(r" (?:per|a) game$", "", z[0]) + " per game", m[0]), self.s)
        # "averaging 25 points", "players who average 25 5 and 5"
        if not self.pl or self.has(r"seasons? (?:averaging|with)"):
            for k, rx in NOUN.items():
                self.take(rf"(?:averag(?:e|es|ed|ing) |avg )?{lead}(\d+(?:\.\d+)?){tail} {rx}(?: (plus|or more))? (?:per game|a game|pg|per36|per100)", lambda m: H.append(add(k, m[2], m[1], (m[3] or "") + (m[4] or ""))))
            self.take(rf"(?:averag(?:e|es|ed|ing) |avg ){lead}(\d+(?:\.\d+)?){tail} (?:points|ppg|pts)?", lambda m: H.append(add("pts", m[2], m[1], m[3])))
            for k, rx in (("pts", "ppg"), ("reb", "rpg"), ("ast", "apg")):
                self.take(rf"{lead}(\d+(?:\.\d+)?){tail} {rx}", lambda m: H.append(add(k, m[2], m[1], m[3])))
        self.take(r"(?:scored|scores|scoring|dropped|drops|dropping|score|drop)(?: (at least|over|more than|under|fewer than|less than|exactly))? (\d\d)(?: ?(plus|or more|or less|or fewer))?(?! (?:plus|or (?:more|less|fewer)|points?|pts|\d+|\w+ ?(?:rebounds|assists)|pct))", lambda m: C.append(add("pts", m[2], m[1], m[3])))
        self.take(r"5x5s?|5 by 5s?", lambda m: C.extend({"k": k, "op": ">=", "v": 5} for k in ("pts", "reb", "ast", "stl", "blk")))
        self.take(r"quadruple doubles?", lambda m: C.append({"k": "dbl", "op": ">=", "v": 4}))
        verb = r"(?:(?:when|while|where|with|games?|and|he|has|had|have|scor(?:es|ed|ing|e)|gets?|got|record(?:s|ed|ing)?|grab(?:s|bed|bing)?|drop(?:s|ped|ping)?|dish(?:es|ed|ing)?|making|makes|made|hits?|hitting|puts? up|posts?|posted|goes for|went for|of) )*"
        for k, name in (("fgp", r"(?:from the field|shooting|fg|field goals?)"), ("f3p", r"(?:from 3p|on 3p|3p)"), ("ftp", r"(?:from the line|on free throws|free throws)"), ("ts", r"(?:true shooting|ts)"), ("efg", "(?:effective field goal|efg)")):
            self.take(rf"{verb}(?:shoot(?:s|ing)?|shot)? ?{lead}(\d\d(?:\.\d)?) pct(?: (or better|or more|plus|or worse|or less))? ?{name}?" if k == "fgp" and self.has(r"shoot(?:s|ing)? (?:\w+ ){0,2}\d\d pct|shot (?:\w+ ){0,2}\d\d pct") and not self.has(r"\d\d pct (?:or \w+ )?(?:from 3p|on 3p|true|ts)") else rf"{verb}(?:shoot(?:s|ing)?|shot)? ?{lead}(\d\d(?:\.\d)?) pct(?: (or better|or more|plus|or worse|or less))? {name}", lambda m: C.append(add(k, m[2], m[1], (m[3] or "").replace("worse", "less"))))
        order = ["f3a", "f3", "fta", "ftm", "orb", "drb", "fga", "pts", "reb", "ast", "stl", "blk", "tov", "fgm", "pf", "stocks", "pra", "gmsc", "pm"]
        for k in order:
            rx = NOUN[k]
            self.take(rf"{verb}(?:between )?(\d+) (?:to|and) (\d+) {rx}(?: games?)?", lambda m: C.extend([{"k": k, "op": ">=", "v": int(m[1])}, {"k": k, "op": "<=", "v": int(m[2])}]) if int(m[2]) > int(m[1]) and int(m[2]) - int(m[1]) <= 15 and "between" in m[0] else False)
            self.take(rf"{verb}(?:a |an )?(?:no|zero|0) {rx}(?: games?)?|without (?:a |any |committing a |committing )?{rx}|{rx} ?less(?: games?)?", lambda m: C.append({"k": k, "op": "=", "v": 0}))
            sfx = r"(?: per game)" if False else ""
            self.take(rf"{verb}{lead}(?:a |an )?(\d+){tail} {rx}(?: (plus|or more|or fewer|or less|exactly))?{sfx}(?! (?:per|pct|a game))", lambda m: C.append(add(k, m[2], m[1], (m[3] or "") + (m[4] or ""))))
            if k in ("f3", "ast", "blk", "stl", "reb"):
                self.take(rf"(?:with|hit|made|has|had) (?:a|at least 1|at least one|one|any) {rx}", lambda m: C.append({"k": k, "op": ">=", "v": 1}))
        # quarters as units: "20 point quarters"
        if self.has("quarters?") and (C or self.has("most|best|highest")):
            self.take(r"(?:in (?:a|one|1) |single )?quarters?", lambda m: q.update(unit="quarter"))
        if self.has("half|halves") and (C or self.has("most|best|highest")):
            self.take(r"(?:in (?:a|one|1) |single )?(?:half|halves)", lambda m: q.update(unit="half"))

        def line(m):  # 30 10 10, 30 and 10
            v = [int(x) for x in re.findall(r"\d+", m[0])]
            if not 10 <= v[0] <= 100 or max(v[1:]) > 40:
                return False
            C.extend({"k": k, "op": ">=", "v": x} for k, x in zip(("pts", "reb", "ast"), v))
            if len(v) == 2:
                q["pair"] = v[1]
        self.take(r"(?<!last )(?<!first )(\d+)(?: plus)?(?: and| by)? (\d+)(?: plus)?(?:(?: and| by)? (\d+)(?: plus)?)?(?: (?:games?|statlines?|lines?))?(?! (?:game|point|pct|feet))", line)

    # ----- step 6: how many games, what to measure, what to do -----
    def tail_n(self):
        q = self.q
        w = r"(career |regular season |playoff |home |road |away )?"
        g = r"(games?|gms?|contests|starts|wins|losses|matchups?|meetings|outings|appearances)"

        def f(m, side):
            q[side] = int(m[1])
            t = m[0]
            q.update({"home": 1} if "home" in t else {"home": 0} if re.search("road|away", t) else {})
            q.update({"win": 1, "pre": 1} if "wins" in t else {"win": 0, "pre": 1} if "losses" in t else {"start": 1} if "starts" in t else {})  # pre: pick the wins first, then the last five of them
            if m[2] and "career" in m[2]:
                q["career"] = 1
        pre = r"(?:over |in |through |during |for |of |from |across |after )?(?:the |his |her |their |each |both )*(?:of )?"
        thing = bool(q["conds"]) or self.has(r"triple doubles?|double doubles?")
        for side, word in (("first", r"(?:first|1st|opening|initial)"), ("last", r"(?:last|past|previous|most recent|latest|recent)")):
            self.take(rf"{pre}{word} (\d+) {w}{g}(?: of (?:his |their |the )?(?:career|season|careers))?(?: each)?", lambda m: f(m, side) if not (thing and re.search(r"games?$", m[0]) and self.s[:m.start()].strip().endswith("zz")) else False)
            self.take(rf"{pre}{word} (\d+)(?= (?:\||$)| $)()", lambda m: f(m, side) if not thing else q.update(limit=int(m[1]), order=side))
            self.take(rf"{pre}{word} (\d+)(?= )()", lambda m: q.update(limit=int(m[1]), order=side) if thing else f(m, side))
            self.take(rf"{pre}{word} {w}(?:game|matchup|meeting|outing|appearance)()", lambda m: q.update({side: 1}))
        if self.has(r"(?:last|latest|recent|previous)") and not thing and self.has("recent form|lately|recently"):
            pass
        self.take(r"lately|recently|recent form|these days", lambda m: q.update(last=10, guess="last"))

    def measures(self):
        q = self.q
        self.take(r"(?:pts reb ast|points rebounds (?:and )?assists|stat ?lines?|basic stats)", lambda m: False if self.has("combined") else q["metrics"].extend(x for x in ("pts", "reb", "ast") if x not in q["metrics"]))
        self.take(r"per ?game|(?<!in )(?<!for )a game|per contest|pg|per night|a night", lambda m: q.update(agg="avg"))
        self.take(r"per36|per100|per75|per48", lambda m: q.update(basis={"per36": "36", "per100": "100"}[m[0]], agg="avg") if m[0] in ("per36", "per100") else q["metrics"].append("p75") if m[0] == "per75" else q.update(agg="avg") if m[0] == "per48" and self.has("win shares|ws") else False)
        at = {}

        def add(k):
            def f(m):
                if k not in q["metrics"]:
                    q["metrics"].append(k)
                at[k] = min(at.get(k, 999), m.start())
                if re.fullmatch(r"[prasbmt](?:o)?pg", m[0]):
                    q["agg"] = "avg"
            return f
        self.take(r"(?:best )?(?:defenders?|defensive players?)", add("drt"))
        if self.tm and not self.pl:
            self.take(r"points? allowed(?: per game)?|opponents? points?(?: per game)?|(?:points? )?(?:do|does|did)? ?(?:they|§T0§)? ?(?:allow|give up|gave up|allowed)(?: per game)?", add("pts"))
        if self.tm or q.get("rank"):
            self.take(r"(?:(?:average|avg|raw) )*(?:margins? of (?:defeat|loss|(victory))|(losing|winning) margins?)", lambda m: (add("diff")(m), q.update(win=int(bool(m[1]) or m[2] == "winning"))))
            self.take(r"(?:(?:average|avg|raw) )*(?:(?:points?|scoring|score) )?(?:differentials?|difference|diff|margins?)(?: of victory)?|(?:outscored|outscore|outscores|outscoring)(?: (?:their |the )?opponents?)?(?: by)?", add("diff"))
        self.take(r"efficient(?:ly)? (?:scorers?|scoring|shooters?|players?)|scoring efficiency", add("ts"))
        for rx, k in WORDS:
            if k == "ws" and not self.has(r"win shares|ws ?48|\bws\b"):
                continue
            if k == "rec" and re.search(r"record (?:for|high)|has the record|records? (?:in|at) ", self.s):
                continue
            self.take(rx, add(k))
        self.take(r"efficient|efficiency", add("ts"))
        self.take(r"(?:sharp|3p) ?shooters?|sharpshooters?", add("f3p"))

    def intent(self):
        q, P = self.q, len(self.pl)
        conds = bool(q["conds"]) or bool({"td", "dd"} & set(q["metrics"]))
        f = self.f
        self.take(r"(?:what (?:is|was) |whats )?(?:the |his |a )?(?:longest |biggest |current |active |best )?(?:streaks?|runs? of)(?: (?:of|for|with))?|(?:games )?(?:in a row|consecutive(?:ly)?|straight|back to back to back)(?: games?)?(?: with)?", lambda m: f.update(streak=1, now=bool(re.search("current|active", m[0])) or f.get("now")))
        if f.get("streak"):
            self.take(r"longest|current|active|most", lambda m: f.update(now=True) if re.search("current|active", m[0]) else None)
            self.take(r"win(?:ning)?s?|won", lambda m: q["conds"].append({"k": "win", "op": "=", "v": 1}))
            self.take(r"los(?:ing|t|ses|s)", lambda m: q["conds"].append({"k": "win", "op": "=", "v": 0}))
            q.pop("win", None) and q["conds"].append({"k": "win", "op": "=", "v": 1})
        self.take(r"head (?:to|2) head|h2h|matchups?|(?:when|games) they (?:played|faced|play|met)(?: each other| against each other)?|(?:against|vs|facing) each other|each other|games between|heads up|when facing", lambda m: f.update(h2h=1))
        self.take(r"(?:in )?wins|(?:when|games?) (?:he|they|his team|the team|the §T\d§|§T\d§) (?:wins?|won|win)|(?:in )?victories|(?:in )?(?:a )?win", lambda m: q.update(win=1))
        self.take(r"(?:in )?loss(?:es)?|(?:when|games?) (?:he|they|his team|the team) (?:loses?|lost|lose)|(?:in )?defeats?|(?:in )?(?:a )?loss", lambda m: q.update(win=0))
        if P > 1:
            self.take(r"against|facing|(?:who )?(?:scores?|has|had|gets?|got|made|makes|averages?|hit|hits|shoots?) (?:more|better|higher)|more|higher", lambda m: f.update(cmp=1) if not re.match("against|facing", m[0]) else None)
        self.take(r"who (?:has|had|holds)(?: the)? (?:more|better|higher)|which (?:one|player) (?:has|had)|who (?:is|was) (?:better|the better)(?: at| from| in)?|better|who shoots better|whos better", lambda m: f.update(cmp=1))
        self.take(r"(?:where|what) (?:does|did|is|do) (§P0§) ranks?|(§P0§) ranks?|ranks? (?:is|of)|where does|(?:in )?(?:the )?rank(?:ing|ings|s|ed)?(?: among)?", lambda m: f.update(lead=1, rank=1))
        if re.search(r"\b(?:(?:top|best|highest) \d+|\d+ (?:best|highest)) (?:\w+ )?seasons\b", self.raw_) and not re.search(r"\b(?:last|past|first)\b", self.raw_):  # "top 3 seasons by points per game"
            f.update(per=1, best=1)
        self.take(r"(\d+) (?:best|highest|biggest|top|greatest)(?= )", lambda m: q.update(limit=int(m[1])) or f.update(lead=1, top=1))
        self.take(r"(?:top|best|first|highest) (\d+)", lambda m: q.update(limit=int(m[1])) or f.update(lead=1, top=1))
        self.take(r"(career|season|personal|game|playoff|single game) ?(?:highs?|best)|highs?", lambda m: f.update(best=1, hi=1) or (q.update(ty=3) if m[1] == "playoff" else f.update(season=1) if m[1] == "season" else q.update(career=1) if m[1] == "career" and not q.get("seasons") else None))
        self.take(r"(?:in|for) (?:a|one|1|any|1) (?:single )?game|single game|one game|individual game", lambda m: f.update(best=1, one=1))
        self.take(r"(?:in|for) (?:a|one|1|any|1) (?:single )?season|single season|(?:best|highest|top|worst|lowest)(?: \|)? seasons?", lambda m: f.update(per=1, best=1))
        self.take(r"(?:the )?(?:league |nba |statistical |category )?(?:leaders?|leading|leads?|led|leaderboard)(?: (?:the )?(?:league|nba))?(?: in| for)?", lambda m: f.update(lead=1))
        self.take(r"who (?:has|had|have|scored|made|hit|got|averages?|averaged)(?: the)?(?= (?:most|\|))|(?:the )?(?:most|highest|biggest|largest|max(?:imum)?|top|best|greatest)", lambda m: f.update(best=1))
        self.take(r"(?:the )?(?:fewest|lowest|worst|least|smallest|min(?:imum)?)", lambda m: f.update(best=1, low=1))
        self.take(r"(?:when (?:was|is|did) )?(?:the |his |their )?(?:last|most recent|latest|previous)(?: time)?(?: that)?|when(?: was| did)?(?= .*(?:last|most recent))", lambda m: f.update(order="last"))
        self.take(r"(?:when (?:was|is|did) )?(?:the |his |their )?first(?: time| ever| career)?", lambda m: f.update(order="first"))
        self.take(r"how many(?: times| games)?|how often|number of(?: times| games)?|(?:total )?count of|count|total number of", lambda m: f.update(count=1) if "how often" not in m[0] else f.update(count=1))
        self.take(r"totals?|combined|altogether|in total|sum of", lambda m: q.update(agg="total"))
        self.take(r"game ?logs?|games? list|list of games?|recent games", lambda m: f.update(log=1))
        self.take(r"splits?|breakdown", lambda m: None)
        if f.get("best") and not q["conds"]:  # "best true shooting game": one game, not a season
            self.take(r"(?<!per )(?<!a )(?<!each )game", lambda m: f.update(one=1))
        self.take(r"games with|games where he|games when he|in games(?: where| when| with)?|games?")
        self.take(r"and|or|vs|v|versus|than|compared to|compare", lambda m: f.update(vs=1) if m[0] in ("vs", "v", "versus", "compared to", "compare", "or", "than") and P > 1 else False if m[0] in ("vs", "v", "versus") else None)
        if f.get("season") and not any(k in q for k in ("each", "seasons", "nth", "dates", "first", "last", "career", "age")):
            if P and self.N.by[self.pl[0]]["z"] < self.cur:
                n = self.N.by[self.pl[0]]["n"]
                raise Unsure(f"Which season? {n} hasn’t played this season. Name one, or ask for his career high.", ["season high"])
            q["seasons"] = [self.cur, self.cur]
        order = f.get("order") or q.pop("order", None)
        met = q["metrics"]
        if re.search(r"\brecord (?:when|with|in games)", self.orig) and not met:
            met.append("rec")
        if not P and len(self.tm) > 1:
            self.take(r"vs|v|versus|against")
        line = [k for k in met if k in LINE]
        if q.get("wi") in self.pl[1:] or q.get("wi") and len(self.pl) == 2 and re.match(r"\s*(?:playing )?(?:with|alongside|next to)\b", self.orig) or q.get("wo") in self.pl:
            who = [p for p in self.pl if p not in (q.get("wi"), q.get("wo"))]
        else:
            who = list(self.pl)
        if self.tm and met == ["diff"] and q.get("wi") in self.pl:  # his team's results when he plays
            who = [p for p in who if p != q["wi"]]
        if q["conds"] and not met and not who and f.get("one") and not re.search(r"\b(?:most|highest|best|biggest|fewest|lowest|worst|leaders?|high)\b", self.orig):  # "players with 5 blocks in a game" wants the list
            f.pop("one"), f.pop("best", None)
        against = re.search(r"(?:against|facing|\brecord (?:vs|versus|v)) (?:the )?§P1§|when facing", self.orig)
        # ---- decide ----
        if f.get("streak"):
            for k in ("dd", "td"):
                if k in met:
                    met.remove(k)
                    q["conds"].append({"k": "dbl", "op": ">=", "v": 2 if k == "dd" else 3})
            q["kind"], q["now"] = "streak", int(bool(f.get("now")))
        elif len(who) == 2 and (f.get("h2h") or against) and not q.get("first") and not q.get("last"):
            q["kind"] = "h2h"
        elif len(who) > 1:
            q["kind"] = "compare"
            if {"td", "dd"} & set(met) and len(met) == 1:
                q["cnt"] = 1
            if q["conds"] and (f.get("count") or f.get("cmp") or f.get("best") or not met):
                q["cnt"] = 1
        elif f.get("rank") and who:
            q["kind"], q["rankof"] = "leaders", who[0]
            who = []
        elif not who and self.tm and not f.get("lead") and not (f.get("best") and (met or q["conds"])) and not q["conds"] and not f.get("one") and not q.get("shot") and (set(met) <= {"rec", "pts", "gp", "w", "diff", "on", "ort", "drt"} and not (set(met) & {"on", "ort", "drt"} and re.search(r"\b(?:best|worst|who|players?|defenders?|leaders?|top)\b", self.orig)) or q.get("win") is not None):
            q["kind"] = "team"
        elif f.get("per"):
            q["kind"], q["per"] = "leaders", "season"
            if q["conds"] and not [k for k in met if k not in ("dd", "td")]:
                q["cnt"] = 1
        elif not who and (f.get("one") or q.get("unit") or (f.get("hi") and not f.get("lead"))) and not q.get("shot"):
            q["kind"] = "best"
        elif not who and order and (conds or q["conds"]):
            q["kind"] = "find"
        elif not who and (q.get("dates") or q.get("last") == 1) and (q["conds"] or conds) and not f.get("best"):
            q["kind"] = "find"
        elif not who and q["conds"] and not met and not any(f.get(z) for z in ("best", "lead", "cmp")) and not re.search(r"\bwho\b.*\b(?:has|have)\b", self.orig) and not q.get("career"):
            q["kind"], order = "find", order or "last"
            q["limit"] = q.get("limit", 100)
        elif not who:
            q["kind"] = "leaders"
            if (q["conds"] and not (met and not {"td", "dd"} & set(met)) ) or (q["conds"] and f.get("count")):
                q["cnt"] = 1
        elif q.get("shot"):
            q["kind"] = "stat"
        elif order and (q["conds"] or conds):
            q["kind"] = "find"
        elif f.get("count") and (q["conds"] or {"td", "dd"} & set(met)):
            q["kind"] = "count"
        elif (f.get("best") or f.get("top")) and (line or not met) and not q["conds"] or f.get("hi") or f.get("one") or q.get("unit") and line and not q["conds"]:
            q["kind"] = "best"
        elif (q["conds"] and not met and not (q["conds"] and re.search(r"\b(?:stats?|numbers|averages?|stat ?lines?) (?:when|while|with|in games)\b", self.orig))) or ({"td", "dd"} & set(met) and len(met) == 1):
            q["kind"] = "count"
        elif f.get("log") or (q.get("last") == 1 or q.get("first") == 1) and not met:
            q["kind"] = "find"
            order = order or "last"
        else:
            q["kind"] = "stat"
        if q["kind"] in ("find", "count", "streak") or (q["kind"] == "leaders" and q.get("cnt")) or (q["kind"] == "compare" and q.get("cnt")):
            for k in ("dd", "td"):
                if k in met:
                    met.remove(k)
                    q["conds"].append({"k": "dbl", "op": ">=", "v": 2 if k == "dd" else 3})
        if q["kind"] == "leaders" and {"td", "dd"} & set(met):
            q["cnt"] = 1
            for k in ("dd", "td"):
                if k in met:
                    met.remove(k)
                    q["conds"].append({"k": "dbl", "op": ">=", "v": 2 if k == "dd" else 3})
        if q["kind"] == "leaders":
            good_low = met and met[0] in LOWER  # for turnovers, fouls and defensive rating the best is the lowest
            if good_low and re.search(r"\b(?:best|worst|most|highest)\b", self.orig):
                q["low"] = int(bool(re.search(r"\bbest\b", self.orig)))
            elif f.get("low"):
                q["low"] = 1
        if q["kind"] == "leaders" and q["having"] and f.get("count"):
            q["limit"] = 25
        if q["kind"] == "best" and f.get("low"):
            q["low"] = 1
        if q["kind"] == "find":
            q["order"] = order or "last"
            q.setdefault("limit", 1 if order and not f.get("log") else 15)
        q["players"] = who
        tm = [t for t in self.tm if q.pop("conf", 0) or t not in q.get("opp", [])]
        if tm:
            q["team"] = tm[0]
            if len(tm) > 1:
                if q["kind"] == "team" and "opp" not in q:
                    q["opp"] = tm[1:]
                else:
                    raise Unsure("That names more than one team, and I can’t tell which one the question is about.", [TEAM[t] for t in tm])
        self.take(r"(?:for|on|with|as a|of|by|at|in) (?:the )?§T\d§|§T\d§ uniform|§T\d§")
        self.take(r"(?:by|for|of) §P\d§|§P\d§")
        if not who and "§P" in self.orig and q["kind"] == "team":
            pass

    # ----- all of it -----
    RANKED = {"rec": ("best record", "worst record"), "w": ("most wins", "fewest wins"), "l": ("most losses", "fewest losses"), "pts": ("most points per game", "fewest points per game"), "allow": ("most points allowed per game", "fewest points allowed per game"),
              "diff": ("best point differential", "worst point differential"), "net": ("best net rating", "worst net rating"), "ort": ("best offensive rating", "worst offensive rating"), "drt": ("highest defensive rating", "best defensive rating")}

    def after_teams(self, text, prev):
        """What follows a ranking of teams: a season, "by season", the playoffs, a conference, home or road, another ranking, "worst" or "top 5". The parts make up a full question, which is read as if it had been asked outright. None: it is a new question."""
        s = " ".join(self.clean(text).split())
        said = re.sub(r"^(?:(?:and|ok|okay|now|so|but|just|only|what about|how about) (?=\S))+", "", s)
        old = {k: v for k, v in prev.items() if k not in ("players", "metrics", "conds", "kind", "limit", "bare", "assumed") and k not in prev.get("assumed", []) and v is not None}
        if old.get("ty") == 2:
            del old["ty"]  # the regular season is what a ranking covers anyway
        if set(old) - {"rank", "low", "seasons", "career", "side", "home", "ty", "by"} or old.get("ty", 2) == 23 or old.get("by", "season") != "season":
            return None
        P = {"rank": self.RANKED[old["rank"]][bool(old.get("low"))], "side": f"in the {old['side']}" if old.get("side") else "", "home": {0: "on the road", 1: "at home"}.get(old.get("home"), ""), "ty": "in the playoffs" if old.get("ty") == 3 else "",
             "time": "all time" if old.get("career") else f"from {old['seasons'][0]} to {old['seasons'][1]}" if old.get("seasons") else "", "by": "by season" if old.get("by") else ""}
        ask = lambda: " ".join(["which team has the", *(v for v in P.values() if v)])
        def read(t):
            z = Parser(self.N, self.today)
            q = z.parse(t)
            return None if z.fixed or z.skipped or q["kind"] != "teams" else {k: v for k, v in q.items() if v is not None}
        plain = lambda q: {k: v for k, v in q.items() if k != "bare" and (v or k in ("home", "win"))}
        top = None

        def part(rx, key, fn):
            nonlocal said
            if m := re.search(rf"(?:^| )(?:{rx})(?= |$)", said):
                P[key], said = fn(m), " ".join((said[:m.start()] + " " + said[m.end():]).split())
        try:
            if plain(read(ask()) or {}) != plain({"players": [], "metrics": [], "conds": [], "kind": "teams", **old}):
                return None  # the question before can't be put together from these parts
            if m := re.fullmatch(r"(?:the )?top (\d{1,2})(?: teams)?(?: (.+))?", said):
                top, said = int(m[1]), m[2] or ""
            part(r"(?:the )?(?:(best|worst|most|fewest|highest|lowest) )?(net rating|offensive rating|defensive rating|record|wins|losses|points allowed(?: per game)?|points(?: scored)?(?: per game)?|point (?:differential|difference))", "rank",
                 lambda m: m[0].strip().removeprefix("the ") if m[1] else ("fewest " if "allowed" in m[2] else "most " if m[2].startswith(("wins", "losses", "points")) else "best ") + m[2])
            part(r"(?:the )?(?:worst|best)", "rank", lambda m: self.RANKED[old["rank"]][("worst" in m[0]) != (old["rank"] in ("allow", "drt", "l"))])  # the most points allowed is the worst
            part(r"by season", "by", lambda m: "by season")
            if P["by"] and len(set(old.get("seasons") or [])) == 1:
                P["time"] = ""  # one season on its own isn't season by season
            part(r"(?:in |for )?(?:the )?playoffs", "ty", lambda m: "in the playoffs")
            part(r"(?:in |for )?(?:the )?regular season", "ty", lambda m: "")
            part(r"(?:in |from )?(?:the )?(east|west)(?:ern)?(?: conference)?(?! (?:conference|semi|final))", "side", lambda m: f"in the {m[1]}")
            part(r"(?:at )?home|(?:on the )?road|away", "home", lambda m: "at home" if "home" in m[0] else "on the road")
            said = "this season" if re.fullmatch(r"(?:right )?now|currently", said) else said
            if said:
                P["time"] = said if re.match(r"(?:in|since|from|last|this|all|right|over|for|current|on)\b", said) else f"in {said}"
                q = read("which team has the best record " + P["time"])
                if not q or set(plain(q)) - {"kind", "rank", "seasons", "career", "asof", "bare", "assumed"} or not (q.get("seasons") or q.get("career") or q.get("asof")):
                    return None
                if q.get("asof") or len(set(q.get("seasons") or [])) == 1:
                    P["by"] = ""  # one season: every team, not one row per season
            return (ask(), top) if read(ask()) else None
        except Unsure:
            return None

    def parse(self, text, prev=None):
        self.q = q = {"players": [], "metrics": [], "conds": [], "having": [], "quals": []}
        self.f, self.held, self.flags = {}, [], []
        self.fixed, raw, self.followed = [], text, False
        if prev and prev["kind"] == "stat" and len(prev["players"]) == 1 and (m := re.match(r"\W*(?:(?:and|what about|how about) )?(?:vs?\.?|versus|compared (?:to|with)) (.+)", text.strip(), re.I)):  # "vs luka" after a question about curry
            try:
                q = self.parse("what about " + m[1], prev)
            except Unsure:
                q = {"kind": None}
            if q["kind"] == "stat" and len(q["players"]) == 1 and q["players"] != prev["players"]:
                self.q = q = {**q, "kind": "compare", "players": prev["players"] + q["players"]}
                who, years = self.N.by.get(q["players"][1]), q.get("seasons")
                if who and years and "seasons" in q.get("assumed", []) and (who["z"] < years[0] or who["a"] > years[1]):  # "vs jordan": this season was only our guess, so compare careers
                    q.update(career=1, assumed=[k for k in q["assumed"] if k != "seasons"])
                    q.pop("seasons")
                return q
            self.q = q = {"players": [], "metrics": [], "conds": [], "having": [], "quals": []}
            self.f, self.held, self.flags = {}, [], []
            self.fixed, self.followed = [], False
        if prev and prev["kind"] == "teams":
            if full := self.after_teams(text, prev):
                q = self.parse(full[0])
                self.followed = True
                return {**q, "limit": full[1]} if full[1] else q
            prev, self.q = None, {"players": [], "metrics": [], "conds": [], "having": [], "quals": []}
            q = self.q
        self.s = self.clean(text)
        self.raw_ = self.s.strip()
        self.layout()
        self.named_date()
        for find in () if q.get("part") else (self.live, self.tally, self.honors, self.about):
            if found := find(prev):
                return found
        for rx, what in TOPICS:
            if m := re.search(rx, self.s):
                raise Unsure(f"I can’t answer questions about {what}.", [m[1]])
        follow = bool(prev) and bool(re.match(r" (?:and |ok |okay |now |so |but )*(?:what about|how about|and|now|only|just|same|what if|but|instead|in|per36|per100|without|with|for|vs|against|since|last|first|this|career|playoffs|home|away|at|on|by)\b", self.s))
        self.s = re.sub(r"^ (?:(?:and|ok|okay|now|so|but|same|only|just|instead) )*(?:(?:what|how) about |what if (?:we |you )?|same (?:thing |question )?(?:for |but )?)?", " ", self.s) if prev else self.s
        self.spell()
        self.people()
        if 19 in self.tm and len(self.pl) == 1 and 1975 < self.N.by[self.pl[0]]["a"] < 1992 and re.search(r"\bmagic\b", raw.lower()) and not re.search(r"\b(?:the|orlando) magic\b", raw.lower()) and re.search(r"\b(?:vs|or|versus|and)\b", raw.lower()):  # "bird vs magic" is two people
            self.s = self.s.replace(f"§T{self.tm.index(19)}§", "§P1§")
            self.tm.remove(19)
            self.pl.append(self.N.nick["magic johnson"] if "magic johnson" in self.N.nick else self.N.full["magic johnson"][0])
        self.orig = self.s
        self.split_words()
        self.rank_teams()
        self.two_times()
        self.when()
        self.scope()
        self.shots()
        self.mark = " ¦ "
        self.conditions()
        self.mark = " | "
        self.harmless()
        if re.search(r"\|(?: games?)? or \|", self.s) and len(q["conds"]) > 1:
            raise Unsure("I can look for games that meet every condition, but not one or the other. Try one at a time.", ["or"])
        self.tail_n()
        self.measures()
        self.intent()
        self.unit()
        if q["metrics"]:  # "how many rebounds has he grabbed"
            self.take(r"grabbed|dished|collected|committed|racked|tallied|drained|snagged|handed|registered|notched")
        left = [w for w in re.sub(r"[|]", " ", self.s).split() if w not in STOP and not w.startswith("§")]
        if left:
            raise Unsure("I didn’t understand " + " or ".join(f"“{self.said(w, raw)}”" for w in dict.fromkeys(left)) + ".", list(dict.fromkeys(left)))
        q.pop("conf", None)
        if q.get("lead") and q["kind"] not in ("team", "teams") and not q.get("rank"):
            raise Unsure("I know the score during a game for team records only, so I can’t use “trailing by 10” or “up at halftime” for a player’s stats.", ["the score during the game"])
        if q.get("show"):
            if q["kind"] not in ("count", "find", "stat") or not q["conds"] or not q["players"]:
                raise Unsure("I can list the opponents or dates of one player’s games that meet a condition, like “which teams has Luka scored 50 against”.", ["which teams or dates"])
            q["kind"], q["metrics"] = "count", []
            q.pop("limit", None), q.pop("order", None)
        if "oo" in q:
            if q["kind"] not in ("stat", "team") or q["conds"] or q["metrics"] or q.get("shot"):
                raise Unsure("With a player on or off the floor I can give the team’s net, offensive and defensive rating, but not that.", ["on or off the floor"])
            q["kind"], q["metrics"], q["players"] = "onoff", q.pop("oo"), self.pl[:1]
            if self.tm and not q.get("opp"):
                q["team"] = self.tm[0]
        if q["kind"] == "team" and q.get("win") in (0, 1) and not q.get("pre") and set(q["metrics"]) <= {"rec", "w"}:  # a record in wins says nothing
            if re.search(r"\bin (?:their |the |its |all )?(?:wins?|losses|victories)\b|\bwhen\b|\bstreaks?\b", self.orig):
                q["metrics"] = ["pts"]
            else:
                q["metrics"] = ["w"]
                q["agg"] = None
                q.pop("win")
        if q["kind"] in ("stat", "compare") and not q["metrics"] and not q.get("shot") and not q["conds"] and re.search(r"\bshooting\b", self.orig):
            q["metrics"] = ["fgp", "f3p", "ftp"]
        if "onoff" in q["metrics"] and "on" in q["metrics"]:
            q["metrics"].remove("on")
        self.point_in_time(q)
        if q.get("each") and q["kind"] != "compare":
            raise Unsure("I can only use a different season for each player when comparing two players.", ["two seasons"])
        if q.get("rank"):
            met = [STAT[k][0] for k in q["metrics"] if k not in ("rec", "w", "pts", "gp", "diff")]
            if met or q["conds"] or q.get("shot") or q["having"]:
                raise Unsure("I can rank teams by record, wins, points scored, points allowed, point difference and ratings, but not by " + (met[0] if met else "that") + ".")
            q["kind"], q["metrics"] = "teams", []
        if q.get("wi") and q.get("wi") == q.get("wo"):
            raise Unsure("I can do with him or without him, one question at a time.", ["with and without"])
        if len(self.pl) > 1 and re.search(r"\b(?:combined?|together)\b", self.orig) and q["kind"] == "compare":
            raise Unsure("I can compare players, but I can’t add their numbers together.", ["combined"])
        if re.search(r"\b(?:best|worst) (?:shooting|free throw) (?:game|night|performance)", self.orig):
            raise Unsure("I can’t pick out a best or worst shooting game. I can count games over or under a shooting percentage.", ["shooting game"])
        if q.get("first") and q.get("last"):
            raise Unsure("I can’t compare one player’s first games with another’s last games.", ["first and last games"])
        if q["kind"] == "team" and re.search(r"\b(?:last|first|most recent) time\b", self.orig):
            raise Unsure("I can’t find the last time a team did something. I can show its last games, or its record.", ["last time"])
        self.kept(q)
        q["having"].sort(key=lambda c: list(STAT).index(c["k"]))
        q = {k: v for k, v in q.items() if v is not None and v != []} | {k: q[k] for k in ("players", "metrics", "conds")}
        if q.get("players") and any(k in q for k in ("having", "quals")) and q["kind"] != "leaders":
            raise Unsure("I can only use a minimum when ranking players.", ["minimum"])
        if prev and (follow or not q["players"] and not self.tm and q["kind"] in ("leaders", "find") and not re.search(r"\b(?:who|leaders?|most|top|highest|best|lowest)\b", raw.lower())):
            q = self.merge(prev, q)
            self.followed = True
        elif prev and not q["players"] and not self.tm and not q["metrics"] and not q["conds"] and q.get("limit") and not q.get("rank") and prev["kind"] in ("leaders", "best", "teams", "streak"):  # "top 3 last season"
            q, self.followed = self.merge(prev, q), True
        elif q["kind"] in ("stat", "compare", "team") and set(q["metrics"]) <= {"rec"} and not q["conds"] and not q.get("shot") and self.loose and len(self.loose) == len(self.pl) + len(self.tm) and self.chatter():
            self.pl, self.tm = [], []
            raise Unsure("I couldn’t find a player or a stat in that question.")
        elif not q["players"] and not q["metrics"] and not q["conds"] and q["kind"] in ("leaders", "best") and not q.get("shot") and not q.get("having"):
            raise Unsure("I couldn’t find a player or a stat in that question.")
        return q

    def chatter(self):
        """"the price of rice", "is it going to snow in denver": every name is an everyday word or a city, and the reader recognised nothing else. A name on its own is a question about him."""
        it = re.search(r"\bit\b", self.raw_)  # "how hot is it in phoenix today": a day says nothing about basketball there
        if self.flags or re.search(PLAIN, " ".join([self.raw_, *(b for _, b in self.fixed)])) or any(not (k in ("opp", "home") and w.startswith("in ")) and not (it and k in ("dates", "asof", "seasons")) for w, k, _ in self.held):
            return False
        names = " ".join(self.loose.values()).split()
        rest = " ".join(w for w in self.raw_.split() if w not in names and w not in ("and", "or", "please", "the"))
        return not re.fullmatch(r"(?:(?:show|give|tell) me(?: about)?|(?:what|how) about)?|(?:how )?(?:good )?(?:is|are|was|were|did|has|have)?(?: (?:been))?(?: ?(?:good|doing|do|done))?", rest)

    def kept(self, q):
        """The guard against answering a different question: everything the grammar consumed as a condition has to be in the final query, unchanged."""
        def lost(words, why="I understood “{}”, but I can’t use it in that kind of question."):
            raise Unsure(why.format(words), [words])
        each = [k for e in q.get("each", []) for k in e]
        for words, k, v in self.held:
            got = q.get(k)
            if k in ("conf", "bare", "pair", "guess", "assumed", "smetric") or k in each or v == got:
                continue
            if k in ("metrics", "conds", "having", "quals"):
                now = [*q["metrics"], *q["conds"], *q["having"], *q["quals"]]
                short = {"td": {"k": "dbl", "op": ">=", "v": 3}, "dd": {"k": "dbl", "op": ">=", "v": 2}}
                if q.get("rank") or q.get("oo") is not None or q["kind"] == "onoff" or all(x in now or short.get(x if isinstance(x, str) else "") in now or x == "on" and "onoff" in now for x in v):
                    continue
                lost(words)
            if got in (None, 0, []) or k not in q:
                if k == "win" and ({"k": "win", "op": "=", "v": v} in q["conds"] or q["kind"] == "team" and q["metrics"] == ["w"]) or k in ("limit", "order", "agg", "career", "low") and q["kind"] in ("find", "teams", "best", "leaders", "count") or k == "xmas" and q.get("asof") or k == "dates" and q.get("asof") or k == "low" and not v:
                    continue
                lost(words)
            if k in ("order", "limit", "ty", "agg", "low", "rnd", "career", "qs", "wi", "wo", "basis") and k not in ("rnd", "wi", "wo", "basis"):
                continue
            lost(words, "That has two different answers to the same thing, and I can only use one at a time: “{}” and something else.")
        uses = {"streak": ("streak",), "now": ("streak",), "h2h": ("h2h",), "hi": ("best",), "one": ("best", "teams", "find"), "log": ("find", "count"), "rank": ("leaders",), "low": ("best", "leaders", "teams"), "per": ("leaders", "teams")}
        for words, k, v in self.flags:
            if k in uses and q["kind"] not in uses[k]:
                lost(words)

    def split_words(self):
        """Numbered playoff games, the last minutes of games, a place in a ranking, and a team with a player on or off the floor."""
        q = self.q
        self.list_length()
        self.running()
        self.listing()
        self.s = re.sub(r"\bgame (?:sevens|7p|7s)\b", "game 7", self.s)
        self.take(r"(?:in |of |the |a |any )*(?:game|gm) ?([1-7])(?: (?:of|in) (?:the |his |a )?(?:series|playoffs?)?)?(?! (?:plus|3p|games?|points?$|pts$))|(?:in |of |the )*\bg([1-7])\b(?: (?:of|in) (?:the )?)?", lambda m: q.update(gn=int(m[1] or m[2]), ty=3) or (self.f.update(best=1, one=1) if re.search(r"\b(?:a|any) (?:game|gm)", m[0]) and self.has(r"most|highest|fewest|best|record") else None))
        if self.has(r"most|highest|fewest|best|record"):  # "most points in a 4th quarter" is one quarter, not all of them added up
            self.s = re.sub(r"\bin (?:a|one|1|any) (?:single )?((?:first|1st|second|2nd|third|3rd|fourth|4th) (quarter|half))\b", lambda m: q.update(unit=m[2]) or f"in the {m[1]}", self.s)
        self.take(r"(?:in |during |over )?(?:the )?(?:last|final|closing) (?:(\d+) )?(?:minutes?|mins?)(?: (?:of|in) (?:the |a )?(?:game|games|regulation|4th quarter|fourth quarter|4th|fourth))?(?: remaining| left)?(?! (?:of|in) (?:the )?(?:first|1st|second|2nd|third|3rd|half|quarter))", self.minutes_left)
        n = "|".join([*(k for k in ORD if k != "first"), r"\d+(?:st|nd|rd|th)"])
        num = lambda w: ORD.get(w) or int(re.sub(r"\D", "", w))
        self.take(rf"({n})(?= (?:most|highest|best|leading|fewest|lowest|worst|greatest|largest|all time (?:in|leading)|top|longest|biggest)\b)", lambda m: q.update(pos=num(m[1])))
        self.take(rf"(?:is |was |ranks? |ranked |who is |sits |came |finished )+({n})(?: place)?(?= (?:in|on|all time|for|among)\b)", lambda m: q.update(pos=num(m[1])))
        if len(self.pl) == 1:
            f = r"(?:the )?(?:court|floor|hardwood)"
            gap = r"(?:points? |scoring |score )?(?:differen(?:tials?|ce)|margins?)|plusminus|outscor(?:ed?|es|ing)(?: (?:their |the )?opponents?)?(?: by)?"
            rate = self.has(gap + r"|ratings?|net|offen[sc]e|defen[sc]e|ortg|drtg|outscored?|points per100|per100")
            side = lambda *w: q.update(side="both" if len(set(w)) > 1 else w[0])
            hit = self.take(rf"(?:with|when|while) §P0§ (?:is |was )?on {f}? ?(?:vs|versus|and|or|compared to)? ?(?:off|on the bench)(?: {f})?|(?:with|when|while) §P0§ (?:is |was )?on (?:vs|versus|and|or) off|§P0§ on (?:vs|versus|and|or) off {f}", lambda m: side("on", "off"))
            hit = hit or self.take(rf"(?:with|when|while|without)? ?§P0§ (?:is |was |being )?(?:on|off)(?: of)? {f}", lambda m: side("off" if " off" in m[0] or "without" in m[0] else "on"))
            hit = hit or rate and self.take(rf"(?:with|when|while) §P0§ (?:is |was )?(?:sits|sitting|rests|resting|on the bench|off|benched)", lambda m: side("off"))
            hit = hit or rate and self.take(rf"(on|off) {f}", lambda m: side(m[1]))
            if hit:
                got = ["drtg"] if self.take(r"points? (?:allowed|given up)(?: per100)?|(?:allowed?|allows|give up|gave up) (?:per100|points? per100)") else ["ortg"] if self.take(r"(?:points?|scored?|scoring)(?: scored)? per100") else []
                got = got or (["diff"] if not self.has(r"per100|ratings?|rtg") and self.take(gap) else [])  # plain points, not per 100 possessions
                self.take(r"raw|total|opponents?(?: by)?|per100|(?:how many )?points") if got == ["diff"] or self.has(gap) else None
                got = got or [k for k, rx in (("net", r"net ?(?:rating|rtg)?|plusminus|outscored?"), ("ortg", r"(?:offensive|offense|off|scoring) ?(?:rating|rtg|efficiency)?|ortg|offense"), ("drtg", r"(?:defensive|defense|def) ?(?:rating|rtg|efficiency)?|drtg|defense")) if self.take(rx)]
                self.take(r"how (?:much )?(?:good|better|worse|well)?(?: (?:do|does|are|is|were|did))?|perform(?:s|ed|ing)?|do|fare|teams?|§T0§|results?|splits?|with|and|than")
                if self.has(r"\b(?:points?|per100|ppg|rebounds?|assists?|record|pct|shooting|3p)\b"):
                    raise Unsure("With a player on or off the floor I can give the team’s net, offensive and defensive rating, but not that stat.", ["on or off the floor"])
                q["oo"] = got

    def layout(self):
        """How to lay the answer out ("side by side", "in a table") changes nothing about what is asked, so those words are dropped, never read as names."""
        if re.search(next(rx for rx, what in TOPICS if what.startswith("shot charts")), self.s):
            return
        self.s = re.sub(r"\bvisual comparison\b", "comparison", self.s)
        for rx in (r"(?:next to|beside|alongside) (?:each other|one another)|(?:lined up )?side by side(?: (?:comparison|view|stats?))?(?: of| for)?",
                   r"(?:in|as|on|with|using|into) (?:a |an |one |1 |the )?(?:(?:nice|simple|bar|line|single|comparison|quick|clean) )*(?:tables?|charts?|graphs?|list|grid|plot|spreadsheet)(?: (?:form|format))?",
                   r"(?:a |the )?(?:(?:nice|simple|bar|line|comparison|quick) )*(?:tables?|charts?|graphs?|plot|infographic|visual(?:ly|i[sz]ation|s)?)(?: (?:of|for|comparing|showing|with))?"):
            self.s = re.sub(rf"\b(?:{rx})\b", " ", self.s)
        self.s = f" {re.sub(r'\s+', ' ', self.s).strip()} "

    def named_date(self):
        """Before or after the All-Star break or Christmas, in whichever season the question is about."""
        y = r"(?:(\d{4}) )?"

        def day(m):
            """"since the All-Star break": from that day to now, as one stretch. The latest one, unless a year is given. In a season someone names, or season by season, it is a part of the season instead."""
            if re.search(r"\b(?:\w+ year|seasons?|career|all time|ever|yearly|annually|rookie|(?:19|20)\d\d)\b|\by\d\d", self.s[:m.start()] + " " + self.s[m.end():]):
                return False
            y, T = int(m[1] or m[4] or 0), self.today.isoformat()
            if m[3]:
                d = f"{y or self.today.year - (T[5:] < '12-25')}-12-25"
            else:
                d = str(self.N.brk.get(y) or "") if y else max((str(z) for z in self.N.brk.values() if str(z) <= T), default="")
            if not d or d > T:
                return False
            self.q["dates"] = [d, None]
        self.take(rf"since (?:the )?{y}(?:nba )?(?:(all ?stars?)(?: (?:break|weekend|game))?|(christmas)(?: day| break)?)(?: (?:in |of )?(\d{{4}})(?! \d\d\b))?(?! (?:selection|nod|appearance|team)s?)", day)
        self.take(rf"(before|after|since|post|pre|until|prior to|following) (?:the )?{y}(?:nba )?(?:(all ?stars?)(?: (?:break|weekend|game))?|christmas(?: day| break)?(?! \d{{4}}))(?! (?:selection|nod|appearance|team)s?)",
                  lambda m: self.q.update(part=[{"post": "after", "following": "after", "since": "after" if m[3] else "since", "after": "after"}.get(m[1], "before"), "asb" if m[3] else "xmas"], **({"seasons": [int(m[2]) + (not m[3])] * 2} if m[2] else {})))

    def list_length(self):
        """"top 5", "the 10 players with the most": how many rows to show. A number right before a stat and "games" is a threshold, unless "top" says it is a length."""
        q, f = self.q, self.f
        game = r"(?:points?|pts?|rebounds?|rebs?|assists?|steals?|blocks?|turnovers?|minutes?)(?: plus)? (?:games?|nights?|performances?)"

        def top(m):
            q["limit"] = int(m[2])
            f.update(lead=1, top=1)
            if m[1] in ("bottom", "worst", "lowest"):
                f.update(best=1, low=1)
            if re.match(r" (?:[a-z]+ ){1,2}games\b", self.s[m.end():]):  # "top 3 assist games" are single games
                f.update(best=1, one=1)
        self.s = re.sub(r"\b(top|best|bottom|worst) (\d{1,2})(?= (?:\w+ )?(?:teams|offen[sc]es|defen[sc]es|records)\b)", lambda m: q.update(limit=int(m[2])) or {"bottom": "worst"}.get(m[1], m[1]), self.s)
        self.take(r"(?<!ranked )(top|bottom) (\d{1,2})(?= [a-z§|\d])(?! (?:games?|times)\b)", top)
        self.take(rf"(best|highest|biggest|greatest|worst|lowest|leading) (\d{{1,2}})(?= )(?! (?:(?:plus )?{game}|games?\b|times\b))", top)
        who = r"(?:players?|guys?|people|names|men|leaders|scorers|rebounders|passers|shooters|bigs)"
        self.take(rf"(?<!with )(?<!by )(?<!for )(\d{{1,2}})(?= {who} .*\b(?:most|highest|best|fewest|lowest|top|leading)\b)|(?<=^ )(?:(?:name|list|show me|show|give me) )(\d{{1,2}})(?= {who}\b)", lambda m: q.update(limit=int(m[1] or m[2])))

    def running(self):
        """The score during a game: trailing by 15 at any point, up at halftime, down after three quarters. The final margin is something else ("won by", "decided by")."""
        if self.pl and self.has(r"(?:when|if|games?|where|that) §P\d§ (?:leads?|led|leading) (?:the |his |both |all )*(?:teams?|games?|§T\d§)"):
            raise Unsure("I can’t pick out the games a player led his team in something.", ["leads the team"])
        n = r"(?:at least |more than |over )?(\d{1,2}|double digits|double figures)(?: ?plus)?(?: points?| pts)?(?: or more| plus)?(?: points?)?"
        at = r"(?:at (?:the )?(half(?:time)?|break)|after (?:the )?(1st|first|2nd|second|3rd|third|[1-3])(?: (quarters?|half))?|(?:entering|going into|heading into|into|to start|at the start of) (?:the )?(2nd|second|3rd|third|4th|fourth)(?: quarters?)?)"
        pre = r"(?:(?:in|the|of|games?|when|whenever|while|if|after|that|where|they|have|has|had|were|was|are|is|been|being|ever|having|once|even|from|went|go|goes|at any point) )*"
        o = {"1st": 1, "first": 1, "2nd": 2, "second": 2, "3rd": 3, "third": 3, "4th": 4, "fourth": 4}

        def f(m):
            side, by, half, q1, q2, into = m[1], next((x for x in (m[2], m[3], m[8]) if x), None), m[4], m[5], m[6], m[7]
            k = 0
            if half or q2 and "half" in q2:
                k = 2
            elif q1:
                k = o.get(q1) or int(q1)
            elif into:
                k = o[into] - 1
            if side in ("up", "down") and not k and not (m[2] or m[8]) and m.start(1) == m.start():  # "racked up 10 rebounds"
                return False
            if k > 3 or not (by or k) or re.match(r"win|los", side) and not k:
                return False
            v = (10 if "double" in by else int(by)) + bool(re.search("more than|over", m[0])) if by else 1
            if v:
                self.q["lead"] = ["trail" if re.match(r"trail|down|behind|los", side) else "ahead", v, k]
        hit = self.take(rf"{pre}(trail(?:ing|ed|s)?|down|behind|losing|leading|leads?|led|up|ahead|winning)(?: by {n}| {n}(?! (?:\d|(?:games?|seasons?|players?|guys?|scorers?|rebound\w*|assists?|steals?|blocks?|3p|minutes?|spots?|places?|years?)\b|in (?:the |a )?(?:series|finals))))?(?: {at})?(?: by {n})?(?: in (?:the |a )?games?)?", f)
        if hit:
            self.take(r"(?:games? )?(?:won|wins?|come back|comebacks?|came back)(?: from)?")

    def listing(self):
        """The opponents or dates of a player's games that meet a condition."""
        if len(self.pl) != 1 or not re.search(r"\d|doubles?", re.sub(r"[§PT]\d§", "", self.s)):
            return
        end = r"(?: (?:this|last|in|since|during|career|over)\b| *$)"
        if re.search(rf"\b(?:teams?|opponents?|franchises?|who|whom)\b.*§P0§.*\b(?:against|vs|versus|on){end}", self.s) and not self.tm:
            if self.take(r"(?:(?:which|what|list|name|show|all|every|each|the|of) )*(?:teams?|opponents?|franchises?)|whom?(?= (?:did|has|had|have) §P0§)", lambda m: self.q.update(show="opp"), 1):
                self.take(rf"(?:against|vs|versus|on)(?={end})")
        else:
            not self.has(r"last|first|most recent|next") and self.take(r"when (?:did|has|was|were)(?= §P0§)", lambda m: self.q.update(show="dates"))
            self.take(r"(?:on )?(?:which|what|list|show)(?: (?:me|all|the|of|every))* (?:dates?|days?|nights?)(?: when| that)?", lambda m: self.q.update(show="dates"))

    def unit(self):
        """Total or average, decided once from the wording. Left out when it is open: then the average leads and the total stands next to it."""
        q, s = self.q, self.orig
        met = q["metrics"]
        whole = bool(met) and set(met) <= {"ws", "vorp"}  # Win Shares and VORP add up over a season, like points do
        if q["kind"] not in ("stat", "compare", "leaders") or q.get("cnt") or q["having"] or q.get("shot") or q.get("basis") or not (whole or any(STAT[k][2] == "avg" for k in met)):
            return
        rate = r"\baverag\w*|\bavg\b|\bper ?(?:game|night|contest|outing|36|48|75|100)\b|\b[prasbmt](?:o)?pg\b|(?<!in )(?<!for )\ba (?:game|night)\b|\bws ?48\b"
        total = r"\bhow (?:many|much)\b|\btotals?\b|\bnumber of\b|(?<!or )(?<!scores )(?<!rebounds )\bmore\b(?! than| efficient)|\bmost\b(?! recent| efficient)|\bfewest\b|\bfewer\b(?! than)|(?<!at )\bleast\b|\bcombined\b|\baltogether\b|\baccumulated\b|\bsum of\b|\bcount\b"
        if not q["conds"]:
            total += r"|\b(?:has|have|had|did)\b.*\b(?:scored|grabbed|dished|made|recorded|drained|collected|committed|tallied)\b|\b(?:who|which player) (?:scored|grabbed|dished|made|recorded|committed)\b" + r"|\b(?:scored|grabbed|made)\b" * (q["kind"] != "leaders")
        if q.get("agg") == "avg" or re.search(rate, s) or not whole and re.search(r"\bbetter\b", s):
            q["agg"] = "avg"
        elif whole or re.search(total, s) or q["kind"] == "leaders" and q.get("career") and not q.get("per") or q.get("career") and re.search(r"\bcareer (?:points|rebounds|assists|steals|blocks|turnovers|3p|minutes|fouls)\b", s):
            q["agg"] = "total"

    def minutes_left(self, m):
        n = int(m[1] or 1)
        if n > 6:
            raise Unsure("I can go down to the last 1 to 6 minutes of games, or a whole quarter.", [m[0].strip()])
        self.q["left"] = n
        if re.search(r"regulation|4th|fourth", m[0]):  # not overtime
            self.q["qs"] = [4]

    def rank_teams(self):
        """"best record in the west", "which team allows the fewest points": every team side by side."""
        s = self.s
        if not self.pl and (m := re.search(r"\b(?:smallest|narrowest|closest) (?:wins?|victory|victories|loss(?:es)?|defeats?)\b", s)):
            raise Unsure("I can find the biggest win or loss, but not the smallest one yet.", [m[0]])
        beat = re.search(r"\b(?:margins? of (?:defeat|loss|(victory))|(losing|winning) margins?)\b", s)
        num = re.search(r"\b(?:most|fewest|least|highest number of) (?:\w+ ){0,2}?(wins|losses|comebacks)\b|\b(won|lost) the (?:most|fewest|least)\b|\bby (?:total |number of )?(wins|losses)\b", self.orig)  # the number of wins, which isn't the best record
        rated = re.search(r"\bnet r(?:ating|tg)|\b(off)ensive (?:ratings?|rtg|efficiency)|\b(o)rtg|\bdefensive (?:ratings?|rtg|efficiency)|\bdrtg", s)
        self.s = s = re.sub(r"\bteams (?:ranked|sorted|ordered|listed) by (?=\w)", "every team by ", re.sub(r"\b(biggest|largest) (?:margin of (victory|defeat)|(?:winning|(losing)) margin) in (?:a|one) (?:single )?game\b", lambda m: m[1] + (" loss" if m[2] == "defeat" or m[3] else " win"), s))
        big = not self.pl and len(self.tm) < 2 and re.search(r"\b(?:biggest|largest|worst|greatest|most lopsided) (?:ever )?(?:blowout )?(wins?|victory|victories|blowouts?|loss(?:es)?|defeats?)\b(?! by (?:at least |more than |over )?\d)", s)
        if big:  # one game: "warriors biggest win ever"
            self.take(r"(?:the )?(?:biggest|largest|worst|greatest|most lopsided) (?:ever )?(?:blowout )?(?:wins?|victory|victories|blowouts?|loss(?:es)?|defeats?)(?: ever)?(?: by a team)?")
            self.q.update(rank="diff", one=1, low=1 if big[1][:2] in ("lo", "de") else None)
            if re.search(r"\bever\b", s):
                self.q["career"] = 1
            return
        alone = num and not re.search(r"\bplayers?\b|\bcoach", s) and (num[1] or num[3] or re.search(r"\bgames?\b", s))  # "most wins since 2015" is about teams
        if not self.pl and not self.q.get("lead") and re.search(r"\bcomebacks\b|\bcomeback (?:wins?|victor)", s) and not re.search(r"\b(?:biggest|largest|best|greatest) comeback", s):  # no size given: from 10 or more down
            self.q["lead"] = ["trail", 10, 0]
            self.s = s = re.sub(r"\bcomebacks\b", "wins", re.sub(r"\bcomeback (?=wins?|victor)", "", s))
        if not self.pl and not self.tm and re.search(r"\bteam (?:total )?(?:points|ppg|scoring)\b|\b(?:points|ppg|scoring) (?:per game )?(?:by|for each|for every) team\b", s) and not re.search(r"\bplayers?\b", s):
            self.s = s = re.sub(r"\bteam (?=(?:total )?(?:points|ppg|scoring)\b)", "every team ", re.sub(r"\b((?:points|ppg|scoring)(?: per game)?) (?:by|for each|for every) team\b", r"every team \1", s))
        if self.pl or self.tm or not (alone or re.search(r"\bteams? (?:with|that|who|by)\b|\bteam (?:net|offensive|defensive)\b", s) and not re.search(r"\bplayers?\b", s) or beat and re.search(r"\b(?:teams?|best|worst|highest|lowest|biggest|largest|smallest)\b", s) or re.search(r"\b(?:which|what|best|worst|top|highest|lowest|every|all|winningest) (?:\w+ ){0,2}teams?\b|\b(?:by|for) a team\b|\bstandings\b|\bteam (?:rankings?|ranks?|records?|leaders)\b", s) or re.search(r"\b(?:best|worst) (?:\w+ )?(?:records?|offen[sc]es?|defen[sc]es?)\b|\b(?:best|worst|highest|lowest|biggest|top) (?:average )?(?:points?|scoring|score) ?(?:margins?|differen\w+)", s)):
            return
        low = bool(re.search(r"\b(?:worst|fewest|lowest|least)\b", s))
        allow = re.search(r"\ballow|\b(?:giv(?:e|es|en|ing)|gave) up|\bdefen[sc]|\bopponents? (?:points?|ppg|scor)", s)
        if allow:
            k = "allow"
            if re.search(r"\b(?:best|worst)\b", s):
                low = not low
        else:
            k = "diff" if re.search(r"\b(?:point|scoring|score|points) ?(?:margins?|differen\w+)|\bdifferen(?:tials?|ce)|outscor", s) else "pts" if re.search(r"\bpoints?\b|\bscor|\boffen[sc]|\bppg", s) else "rec"
            self.take(r"opponents?")
        if rated:
            k = "net" if "net" in rated[0] else "ort" if rated[1] or rated[2] else "drt"
            low = bool(re.search(r"\b(?:worst|lowest|least)\b", s)) if k != "drt" else bool(re.search(r"\b(?:best|lowest|least)\b", s)) or not re.search(r"\b(?:worst|highest|most)\b", s)
            self.take(r"net r(?:atings?|tg)|(?:offensive|defensive) (?:ratings?|rtg|efficiency)|ortg|drtg")
        elif beat:
            k, won = "diff", bool(beat[1]) or beat[2] == "winning"
            small = bool(re.search(r"\b(?:lowest|smallest|least|worst)\b" if won else r"\b(?:lowest|smallest|least|best)\b", s))
            low, self.q["win"] = small == won, int(won)  # a loss counts below zero, so the largest one is the lowest number
            self.take(r"margins? of (?:defeat|loss|victory)|(?:losing|winning) margins?|(?:biggest|largest|smallest|average)")
        elif num and k in ("rec", "pts") and not re.search(r"\bpoints?\b", s):
            k = "l" if "losses" in num[0] or num[2] == "lost" else "w"  # "by losses" too
            self.take(r"(?:number of )?(?:comeback )?(?:wins|losses|comebacks)|lost|won(?= the (?:most|fewest|least))")
            if self.take(r"(?:in|for) (?:a|one|any) (?:single )?season"):
                self.q["per"] = "season"
        self.q["rank"] = k
        if k not in ("rec", "w", "l"):
            if self.take(r"(?:in|for) (?:a|one|1|any|1) (?:single )?game|single game"):
                self.q["one"] = 1
                if beat and low == won:
                    raise Unsure("I can find the biggest win or loss, but not the smallest one yet.", ["smallest"])
                self.q.pop("win", None) if beat else None
            elif self.take(r"(?:in )?total|combined|altogether|overall") or re.search(r"\bby a team\b", s) and re.search(r"\bmost\b", s) and not re.search(r"\bper|\bppg|averag", s):
                self.q["agg"] = "total"
        self.q["low"] = 1 if low else None
        self.take(r"(?:(?:in|from) )?(?:the )?(east|west)(?:ern)?(?: conference| conf)?(?! (?:conference|conf|semi ?finals?|finals?|teams?|opponents?))", lambda m: False if re.search(r"\b(?:against|vs|versus|v|facing|over|beat|playing) $", m.string[:m.start()]) else self.q.update(side=m[1]))
        self.take(r"(?:the )?(?:nba|league|team)?s? ?(?:standings|rankings?|ranks?|leaders)|by a team|(?:(?:points?|scoring|score) ?)?(?:differentials?|difference|margins?)(?: of victory)?|outscor(?:e|es|ed|ing)|(?:the )?(?:most|fewest|highest|lowest|least|best|worst|top|winningest)(?= )|(?:points?|ppg)(?: per game)?(?: allowed)?|allow(?:s|ed|ing)?|giv(?:es|en|ing|e) up|gave up|scor(?:es|ed|ing|e)|offen[sc](?:es?|ive)|defen[sc](?:es?|ive)|(?:win loss )?records?|(?<!in )(?<!their )wins|(?<!they )won|every|(?:in|of) the (?:nba|league)|teams?|per game|(?<!close )(?<!blowout )(?<!overtime )(?<!ot )games")

    def two_times(self):
        """"harden 2017-18 vs luka 2023-24" gives each player his own time."""
        if len(self.pl) != 2:
            return
        for m in re.finditer(r" (?:vs|v|versus|or|and|compared to|to|than|against) ", self.s):
            sides = self.s[:m.start()] + " ", " " + self.s[m.end():]
            has = [re.findall(r"§P\d§", z) for z in sides]
            if not all(len(set(h)) == 1 for h in has) or has[0][0] == has[1][0]:
                continue
            save, got, rest, other = (self.q, self.s), [], [], []
            for z in sides:
                self.q, self.s = {"players": [], "metrics": [], "conds": [], "having": [], "quals": []}, z
                self.when()
                got.append({k: self.q[k] for k in ("seasons", "nth", "age", "dates") if self.q.get(k)})
                other.append({k: v for k, v in self.q.items() if v and k not in ("seasons", "nth", "age", "dates", "bare")})
                rest.append(self.s)
            self.q, self.s = save
            if all(len(g) == 1 for g in got) and got[0] != got[1]:
                if other[0] and other[1] and other[0] != other[1]:
                    raise Unsure("I can give each player his own season, but the kind of game has to be the same for both, like playoffs against playoffs.", ["different kinds of games"])
                if bool(other[0]) != bool(other[1]) and self.s.strip().startswith("§") is False:
                    raise Unsure("Is that the playoffs for both players, or just one? Say it for both, like “2016 playoffs LeBron vs 2022 playoffs Curry”.", ["playoffs"])
                self.q.update(other[0] or other[1])
                self.q["each"] = got if has[0][0] == "§P0§" else got[::-1]
                self.s = f"{rest[0]} vs {rest[1]}"
                return

    def point_in_time(self, q):
        """A standing, a record or a season average "on" a day means as it stood that day. Points or a stat line on a day means that day's game."""
        one = q.get("dates") and q["dates"][0] == q["dates"][1] and q["dates"][0]
        if q.get("xmas") and (q.get("rank") or q["kind"] in ("teams", "team")):
            y = q.get("seasons", [self.cur])[0] - 1
            one = f"{y if (y, 12, 25) <= (self.today.year, self.today.month, self.today.day) else y - 1}-12-25"
            q.pop("xmas")
        stands = q.get("rank") or q["kind"] == "team" and set(q["metrics"]) <= {"rec", "w"} and not re.search(r"\b(?:score|play|win|won|beat|lose|lost)\b", self.orig) or q["kind"] == "leaders" and one == self.today.isoformat() and re.search(r"\b(?:leads?|leaders?|leading|average|per game|ppg|rpg|apg|pct|percentage)\b", self.orig) or q["kind"] in ("count", "streak") and one == self.today.isoformat()
        if one and stands:
            q["asof"] = one
            q.pop("dates", None)
        if q.get("asof"):
            d = datetime.date.fromisoformat(q["asof"])
            q.pop("bare", None)
            if not any(k in q for k in ("career", "seasons", "nth", "each", "first", "last")) and (q["kind"] not in ("best", "count", "streak", "find") or q.get("rank")):
                q["seasons"] = [d.year + (d.month >= 9)] * 2

    def live(self, prev=None):
        """Scores, last and next games and schedules, when that is all the question is about."""
        s = self.s
        if not re.search(r"\b(?:scores?|schedules?|next|tonights?|tomorrow|upcoming|last|latest|recent|last night|games|play|playing|played|do|did)\b", s) or re.search(r"\b(?:tickets?|odds|spread|stream|channel|tv)\b", s):
            return None
        save = self.q, self.s, self.fixed, self.f, self.held, self.flags
        self.q, self.fixed, self.f, self.held, self.flags = {"players": [], "metrics": [], "conds": []}, [], {}, [], []
        q, day = self.q, datetime.timedelta(1)
        self.s = re.sub(r"\btonights?\b", "today", s)
        odd = False
        try:
            self.spell()
            self.people()
            self.s = re.sub(r"\b(next|last|latest|previous|most recent) (§T0§) (games?)\b", r"\2 \1 \3", self.s)
            when = []
            self.take(r"(?:on |for )?tomorrow", lambda m: when.append(self.today + day))
            self.take(r"(?:on |for )?(?:today|right now|now)", lambda m: when.append(self.today))
            self.take(r"(?:on |for |from )?(?:last night|yesterday)", lambda m: when.append(self.today - day))
            kinds = [("next", r"next (?:(\d+) )?(?:games?|opponents?|match(?:up)?)|(?:who |when |where )*(?:do|does|are|is)?(?: the)? §T0§ (?:play|playing)(?: again)? next|(?:play|playing) next|(?:when |who )(?:do|does|are)(?: the)? §T0§ (?:play|playing)(?: again)?"), ("schedule", r"(?:upcoming )?schedule|upcoming games?"), ("last", r"(?:last|most recent|latest|previous) (?:game|score|result|match(?:up)?)s?(?: scores?| results?)?|(?:did|do)(?: the)? §T0§ (?:win|lose|do)|how did(?: the)? §T0§ do"), ("last", r"(?:final |game )?scores?"), ("games", r"(?:who |when |what |which |did |any |are there )*(?:do|does|are|is|did)?(?: the)?(?: §T0§)? (?:play|playing|played|plays)(?: a)?|(?:nba )?games?|on")]
            got = [k for k, rx in kinds if self.take(rx, lambda m: q.update(limit=int(m[1])) if m.re.groups and m.lastindex and m[1].isdigit() else None)]
            if not when:
                self.when()
                if any(q.get(k) for k in ("ty", "rnd", "gn", "asof")):  # the live schedule doesn't know playoff rounds
                    odd, got = bool(got), []
                elif q.get("dates") and q["dates"][0] == q["dates"][1]:
                    when = [datetime.date.fromisoformat(q["dates"][0])]
                elif q.get("xmas"):
                    when = [datetime.date(q.get("seasons", [self.cur])[0] - 1, 12, 25)]
                elif any(k in q for k in ("dates", "seasons", "career", "nth", "months", "first", "last", "age")):
                    got = []
            left = [w for w in re.sub(r"[|]", " ", self.s).split() if w not in STOP and not w.startswith("§") and w not in ("nba", "league", "score", "vs", "win", "lose")]
            odd = odd and not (self.pl or self.tm or left) and re.search(r"\bscores?\b", s)
            if got and not self.pl and len(self.tm) < 2 and not left:
                t = self.tm[0] if self.tm else None
                if t and (when or got[0] != "games"):
                    what = "game" if when else got[0]
                    return {"kind": "live", "what": what, "players": [], "metrics": [], "conds": [], "team": t, **({"date": when[0].isoformat()} if when else {}), **({"limit": q["limit"]} if q.get("limit") else {})}
                if not t and (when or got[0] in ("last", "schedule") and re.search(r"\bnba\b", s)):
                    return {"kind": "live", "what": "scores", "players": [], "metrics": [], "conds": [], "date": (when or [self.today])[0].isoformat()}
        except Unsure:
            odd = False
        self.q, self.s, self.fixed, self.f, self.held, self.flags = save
        if odd:
            raise Unsure("I can show the scores of one day, but not only the playoffs. Try “NBA scores last night” or a date.", ["playoffs"])
        return None

    def tally(self, prev=None):
        """Award counts next to each other: one player's MVPs against his All-Star selections, or two players' rings."""
        s = self.s
        if any(re.search(rx, s) for rx, what in TOPICS if what != "All-Star games"):
            return None
        whats = []
        while True:
            named = lambda m: any(" ".join(z) in self.N.full for z in ([*s[:m.start()].split()[-1:], m[0]], [m[0], *s[m.end():].split()[:1]]))
            hit = next(((k, m) for k, (rx, *_) in HONORS.items() if k != "awards" for m in re.finditer(rf"\b(?:{rx})(?: (?:awards?|trophy|trophies))?\b", s) if not named(m)), None)
            if not hit:
                break
            whats.append((hit[1].start(), hit[0]))
            s = s[:hit[1].start()] + "|" + " " * (len(hit[1][0]) - 1) + s[hit[1].end():]
        whats = list(dict.fromkeys(k for _, k in sorted(whats)))
        if not whats:
            return None
        save = self.q, self.s, self.fixed, self.f, self.held, self.flags
        self.q, self.fixed, self.f, self.held, self.flags = {"players": [], "metrics": [], "conds": []}, [], {}, [], []
        q, self.s = self.q, re.sub(r"\s+", " ", s)
        try:
            self.spell()
            self.people()
            self.when()
            ok = r"vs|v|versus|more|most|better|compare|compared|comparison|won|win|wins|made|earned|times?|selections?|appearances?|career|between|against|has|have|awards?"
            left = [w for w in re.sub(r"[|]", " ", self.s).split() if w not in STOP and not w.startswith("§") and not re.fullmatch(ok, w)]
            if self.pl and len(self.pl) + len(whats) > 2 and not self.tm and not left and not any(k in q for k in ("dates", "nth", "age", "months", "asof", "ty", "first", "last")):
                return {"kind": "tally", "whats": whats, "players": self.pl, "metrics": [], "conds": [], **({"seasons": q["seasons"]} if q.get("seasons") else {})}
        except Unsure as e:
            if e.options:
                raise
        self.q, self.s, self.fixed, self.f, self.held, self.flags = save
        return None

    def honors(self, prev=None):
        """Awards, All-Star and All-NBA selections and championships: one player's, a year's winners, or who has the most."""
        s0 = self.s
        if any(re.search(rx, s0) for rx, what in TOPICS if what != "All-Star games"):
            return None
        s = re.sub(r"\b(who won|winners? of|champions? of|won|win|winning) ((?:the )?(?:\S+ )?)(?:nba )?finals\b(?! (?:mvp|most|game))", r"\1 \2 championship ", s0)
        s = re.sub(r"(?<!\ball )\bnba (first|1st|second|2nd|third|3rd) team\b", r"all nba \1 team", re.sub(r"\ball nba (first|1st|second|2nd|third|3rd) teams?", r"all nba \1 team", s))
        named = lambda m: any(" ".join(z) in self.N.full for z in ([*s[:m.start()].split()[-1:], m[0]], [m[0], *s[m.end():].split()[:1]]))
        what, hit = next(((k, m) for k, (rx, *_) in HONORS.items() for m in re.finditer(rf"\b(?:{rx})(?: (?:awards?|trophy|trophies))?\b", s) if not named(m)), (None, None))
        again = not what and prev and prev.get("what") in HONORS and prev["kind"] in ("honor", "about") or not what and prev and prev["kind"] == "titles"
        if not what and not again:
            return None
        if again:
            what = prev.get("what", "ring")
        save = self.q, self.s, self.fixed, self.f, self.held, self.flags
        self.q, self.fixed, self.f, self.held, self.flags = {"players": [], "metrics": [], "conds": []}, [], {}, [], []
        q = self.q
        s = re.sub(r"\b(?:(?:when was )?the )?(?:last|most recent) time(?: that)?\b", "when", s)
        hit = hit and re.search(re.escape(hit[0]) + r"\b", s)
        self.s = s[:hit.start()] + " | " + s[hit.end():] if hit else re.sub(r"^ (?:(?:and|ok|so|now) )*(?:what|how) about ", " ", s)

        def back():
            self.q, self.s, self.fixed, self.f, self.held, self.flags = save
        if re.search(r"\b(?:stats?|averag\w*|ppg|rpg|apg|points|rebounds|game ?logs?|per game|odds|race|voting|votes|ladder|shares?)\b", self.s) and what not in STAT_WORDS:
            if what == "ring" or again:
                back()
                return None
            raise Unsure(f"I can list {HONORS[what][2]}, but I can’t mix them with other stats in one question.", [hit[0]])
        self.spell()
        self.people()
        self.orig = self.s
        n = "|".join([*(k for k in ORD if k != "first"), r"\d+(?:st|nd|rd|th)"])
        self.take(rf"({n})(?= most\b)", lambda m: q.update(pos=ORD.get(m[1]) or int(re.sub(r"\D", "", m[1]))))
        self.take(r"(?:(?:with|have|has|had|won|win|at least|over|more than) )*(\d+) ?(?:plus|or more)|at least (\d+)|(?:won |win |with )?(?:more than|over) (\d+)|(?:won |win |with )?(?:multiple|several|more than once|repeat)", lambda m: q.update(most=1, min=int(m[1] or m[2] or 0) or int(m[3] or 1) + 1))
        self.take(r"(?:the )?(?:most|leaders?|led|record for)(?: ever)?", lambda m: q.update(most=1))
        self.take(r"(?:top|first) (\d+)", lambda m: q.update(most=1, limit=int(m[1])))
        self.take(r"(?:every|all|each|list(?: of)?|history(?: of)?|winners?(?: list)?|by (?:year|season))(?= )", lambda m: q.update(list=1))
        mates = self.take(r"team ?mates?")
        self.when()
        team_words = self.take(r"(?:which|what|any|every|by a|all) (?:nba )?(?:teams?|franchises?)|franchises?|(?:won|win) by teams?")
        if team_words and what != "ring":
            raise Unsure(f"I can count {HONORS[what][2]} by player, but not by team.", ["which team"])
        extra = r"won|win|wins|winner|winners|was|were|when|where|years?|seasons?|times?|made|make|makes|earned|earn|received|named|selected|never|much|player|players|take|took|home|ever|consecutive"
        if re.search(r"\b(?:consecutive|in a row|straight|back to back|without|against|before he|never)\b", self.s):
            raise Unsure(f"I can count or list {HONORS[what][2]}, but not with that condition.", [re.search(r"\b(?:consecutive|in a row|straight|back to back|without|against|before he|never)\b", self.s)[0]])
        left = [w for w in re.sub(r"[|]", " ", self.s).split() if w not in STOP and not w.startswith("§") and not re.fullmatch(extra, w)]
        if left or any(k in q for k in ("dates", "nth", "age", "months", "asof")):
            words = left or ["that time"]
            if again:
                back()
                return None
            raise Unsure("I didn’t understand " + " or ".join(f"“{self.said(w, s0)}”" for w in dict.fromkeys(words)) + f" with {HONORS[what][2]}.", words)
        career, seasons = q.pop("career", None), q.get("seasons")
        q.pop("bare", None)
        if again:
            if re.search(r"\b(?:records?|standings?|scor\w+|play\w*|next|games?)\b", s0):
                back()
                return None
            for k in ("team", "seasons", "most", "min", "mates"):
                if prev.get(k) and k not in q and not (k == "seasons" and career) and not (self.pl and (k == "team" or k == "seasons" and prev["kind"] != "about")):
                    q[k] = prev[k]
            if prev["kind"] == "about" and not self.pl:
                self.pl = list(prev["players"])
        if self.tm:
            q["team"] = self.tm[0]
        if len(self.tm) > 1 or len(self.pl) > 1:
            raise Unsure("One player or team at a time for awards and titles.", ["two names"])
        if self.pl and mates:
            q |= {"kind": "honor", "what": what, "mates": self.pl[0]}
        elif self.pl:
            if q.get("min") or q.get("pos"):
                raise Unsure("For one player I can say how many he has won and when.", ["that count"])
            q |= {"kind": "about", "what": what, "players": self.pl}
        elif what == "ring" and team_words or what == "ring" and not (re.search(r"\b(?:players?|who (?:has|have|had))\b|\brings?\b", s0) and (q.get("most") or q.get("min"))):
            q["kind"] = "titles"
            if q.pop("min", None):
                raise Unsure("I can show which teams have the most championships, or the titles in a span of seasons.", ["that count"])
        elif what == "awards":
            raise Unsure("Whose awards? Name a player, or an award such as MVP.", ["awards"])
        else:
            q |= {"kind": "honor", "what": what}
        if q["kind"] != "honor":
            q.pop("list", None)
        if q["kind"] == "about":
            q.pop("most", None)
        self.followed = bool(again)
        return {k: v for k, v in q.items() if v is not None}

    def about(self, prev=None):
        """Awards, height, weight, age or draft of one player, when that is all the question is about."""
        def named(m):  # "Brandon Roy" is a person, not Rookie of the Year
            a, b = self.s[:m.start()].split()[-1:], self.s[m.end():].split()[:1]
            return any(" ".join(z) in self.N.full for z in ([*a, m[0]], [m[0], *b]))
        k = next((k for k, rx in ABOUT.items() if any(not named(m) for m in re.finditer(rf"\b(?:{rx})\b", self.s))), None)
        if not k:
            return None
        save = self.q, self.s, self.fixed
        self.q, self.fixed = {"players": []}, []
        self.s = re.sub(rf"\b(?:{ABOUT[k]})\b", " ", self.s)
        try:
            self.spell()
            self.people()
            if not self.pl and len((prev or {}).get("players", [])) == 1:
                self.pl = list(prev["players"])
            limit = re.search(r"\b(?:this|last|next|every|each|per) (?:season|year)|\b(?:since|before|after|until|between|consecutive|straight|playoffs?|finals)\b|§T\d§|\by?\d\d", self.s)
            if len(self.pl) == 1 and limit and k not in ("height", "weight", "dob"):
                raise Unsure("I can’t limit that to a team or a time.", ["the team" if "§T" in limit[0] else limit[0].strip()])
            rest = [w for w in re.sub(r"[|]", " ", self.s).split() if w not in STOP and not w.startswith("§") and w not in ("won", "win", "wins", "was", "were", "get", "got", "when", "where", "year", "team", "teams", "times", "selections", "selection", "much", "list", "born", "whats")]
            if len(self.pl) == 1 and not rest:
                return {"kind": "about", "players": self.pl, "metrics": [], "conds": [], "what": k}
        except Unsure as e:
            if e.options and "do you mean" in str(e) or "limit that" in str(e):
                raise
        self.q, self.s, self.fixed = save
        return None

    def said(self, w, raw):
        return next((a for a, b in self.fixed if b == w), w)

    def merge(self, prev, new):
        """A follow-up keeps everything from the last question that it doesn't replace."""
        if prev["kind"] in ("honor", "titles", "live", "tally"):
            if prev.get("team") and new["metrics"] == ["rec"] and not new["players"] and not new.get("team"):  # "their record"
                return {**new, "kind": "team", "team": prev["team"]}
            if prev["kind"] == "tally" and new["players"] and new["kind"] in ("stat", "compare") and not new["metrics"] and not new["conds"]:  # "what about kobe" after a count of awards
                return {**prev, "players": new["players"], **({"seasons": new["seasons"]} if new.get("seasons") else {})}
            return new
        if prev["kind"] == "about":  # "how tall is luka", then "what about his assists": a new question about the same player
            return {**new, "players": new["players"] or prev["players"], **({"kind": "stat"} if new["kind"] in ("leaders", "find") and not new.get("order") else {})}
        q = {**prev, "conds": list(prev.get("conds", [])), "metrics": list(prev.get("metrics", []))}
        guessed = set(prev.get("assumed", []))
        said = re.sub(r"^(?:(?:and|or|but|ok|okay|now|so|what about|how about|what|by|the|most|with) )+", "", self.raw_)
        if re.fullmatch(r"(?:right )?now|currently|at the moment|today|these days|this year", said) and not new["players"] and prev["kind"] != "streak":
            new = {**{k: v for k, v in new.items() if k != "asof"}, "seasons": [self.cur, self.cur]}
        if new.get("team") and prev.get("opp") and not prev.get("team") and not new["players"] and not re.search(r"\b(?:for|on|with|as)\b", self.raw_):  # "what about the knicks" after "vs. the Celtics"
            new = {**{k: v for k, v in new.items() if k != "team"}, "opp": [new["team"]]}
        one = (q.get("seasons") or [0, 1])[0] == (q.get("seasons") or [0, 1])[1]
        if new.get("by") == "season" and not any(k in new for k in ("seasons", "dates", "career", "first", "last", "nth")) and (one or "seasons" in guessed or q.get("nth")):  # one season has nothing to break down; a range someone gave stays
            for k in ("seasons", "nth"):
                q.pop(k, None)
            new = {**new, "career": 1}
        elif q.get("by") == "season" and any(k in new for k in ("seasons", "last", "first", "nth")) and (new.get("seasons") or [0, 0])[0] == (new.get("seasons") or [0, 0])[1]:
            q.pop("by")
        given = {k: v for k, v in new.items() if k not in ("players", "metrics", "conds", "kind") and v not in (None, [])}
        count = {k for k in ("first", "last") if k in given}
        if any(k in given for k in ("seasons", "nth", "career", "dates", "each", "age")) or count and "seasons" in guessed:
            for k in ("each", "seasons", "nth", "career", "dates", "bare", "age", "asof"):
                q.pop(k, None)
            guessed -= {"seasons"}
        elif count:
            q.pop("career", None)
        if "ty" in given:
            guessed -= {"ty"}
            if given["ty"] != 3:
                q.pop("rnd", None), q.pop("gn", None)
        q["assumed"] = sorted(guessed)
        if "career" in given or "seasons" in given:
            for k in ("first", "last"):
                q.pop(k, None)
        for a, b in (("first", "last"), ("last", "first"), ("clutch", "qs"), ("qs", "clutch")):
            if a in given:
                q.pop(b, None)
        q.update(given)
        if q.get("dates") and q["dates"][0] == q["dates"][1] and "dates" in given and (q.get("rank") or q["kind"] == "team" and q["metrics"] == ["rec"]):  # standings "on January 1" are as of that day
            d = datetime.date.fromisoformat(q["dates"][0])
            q |= {"asof": q.pop("dates")[0], "seasons": [d.year + (d.month >= 9)] * 2}
        if new["players"]:
            q["players"] = new["players"] if len(new["players"]) >= len(q["players"]) or len(q["players"]) == 1 else q["players"][:1] + new["players"]
            if "rankof" in q:
                q["rankof"] = new["players"][0]
        if new["metrics"]:
            q["metrics"] = new["metrics"]
            if q["kind"] in ("count", "find") and not new["conds"]:
                q["kind"] = "stat"
                q["conds"] = []
                q.pop("show", None)
        if new["conds"]:
            q["conds"] = new["conds"]
            if new["kind"] == "find" and "limit" in given and q["kind"] in ("stat", "count"):  # "40 point games" after a question about one player
                q["kind"], q["metrics"] = "count", []
                q.pop("limit"), q.pop("order", None)
        if len(q["players"]) > 1 and q["kind"] in ("stat", "count"):
            q["kind"] = "compare"
        return q


def fold_num(s):
    """fold(), but keeps decimals such as 27.5."""
    s = re.sub(r"(\d)\.(\d)", r"\1zdotz\2", s)
    return fold(re.sub(r"[-,;:?!()\"“”.]", " ", s)).replace("zdotz", ".")
