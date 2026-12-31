"""Why a game was short. Replay first; look up corroborating reports only after first paint."""
import datetime as dt
import gzip
import html
import time
import json
import re
import statistics
import subprocess
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from typing import Literal

from fastapi import APIRouter, HTTPException

import espn

router = APIRouter()
ESPN = 'https://www.espn.com/nba/'
DAY = dt.timedelta(days=1)
CACHE = 'reasons/v1'
Check = Literal['exit', 'bench', 'return', 'second', 'blow', 'foul', 'recap']
# NBA.com team news sections, in ESPN team ID order (1–30).
TEAMS = ('- hawks celtics pelicans bulls cavaliers mavs nuggets pistons warriors rockets pacers '
         'clippers lakers heat bucks timberwolves nets knicks magic sixers suns blazers kings spurs '
         'thunder jazz wizards raptors grizzlies hornets').split()


def label(tag, why, source, confirmed=False):
    return dict(tag=tag, why=why, source=source, confirmed=confirmed)


def report(x):
    """Keep just the game-specific evidence discarded by compact(). Injury lists are LIVE, even for old games."""
    a = x.get('article') or {}
    story = ''
    if a.get('type') == 'Recap' and str(a.get('gameId')) == str(x['header']['id']):
        story = (a.get('headline') or '') + '. ' + (a.get('story') or '')
    ejected = [str(p['participants'][0]['athlete']['id']) for p in x.get('plays') or []
               if p.get('participants') and re.search(r'\bejected\b|\bejection\b', p.get('text') or '', re.I)]
    notes = {str(note['athlete']['id']): (note.get('date'), note.get('status'))
             for team in x.get('injuries') or [] for note in team.get('injuries') or []
             if (note.get('athlete') or {}).get('id')}
    return {'text': html.unescape(re.sub('<[^>]*>', '', story)), 'ej': ejected, 'notes': notes}


def foul_sit(g, pid, spans):
    """An immediate substitution after foul 4 or 5, not just a high foul count."""
    tid, count, when = g['players'][pid]['t'], 0, -100
    for kind, t, q, _, a, b, *_ in g['ev']:
        if kind == 'pf' and a == pid:
            count, when = count + 1, t
        elif kind == 'sub' and b == pid and 0 <= t - when <= 3:
            if count == 5 or (count == 4 and q <= 3) or (count == 3 and q <= 2):
                # Use the replayed lineups: a player who starts the next quarter has no substitution back in.
                back = next((s[0] for s in spans if s[0] >= t and pid in s[5][tid]), None)
                if back is not None and back - t >= (180 if count == 5 else 360):
                    return round((back - t) / 60)


def piece(g, pid, spans):
    """Save only replay-dependent signals, not full reports, in the per-game cache."""
    me = g['players'][pid]
    return {'st': me['st'], 'ej': me.get('ej') or pid in g.get('report', {}).get('ej', []),
            'foul_sit': foul_sit(g, pid, spans) if me['b'][12] >= 4 else None}


def pattern(pid, g, row, norm, gaps):
    """Return an optional immediate label and a wider set of *candidates* to check, not drop."""
    me = g['players'][pid]
    left, margin, sit = row['x']
    final = abs(row['sc'][0] - row['sc'][1])
    mins, pf = me['min'], me['b'][12]
    cut = norm - mins
    prev, before, after = gaps
    pbp = ESPN + 'playbyplay/_/gameId/' + row['id']
    if me['ej']:
        return label('inj', 'Ejected', pbp, True), None
    if not row['pbp'] or abs(sum(s['sec'] for s in row['seg']) / 60 - mins) > 2:
        # Don't infer substitution times if the lineup replay disagrees with official minutes.
        return None, 'recap' if cut >= 6 else None
    if pf >= 6 and left >= 1.5:
        return label('pull', f'Fouled out with {left:g} min left', pbp, True), 'recap'
    regular = me['st'] and norm >= 25
    if pf >= 4 and cut >= 4 and norm >= 20:
        minutes = me['foul_sit']
        if minutes:
            return label('pull', f'Foul trouble · sat {minutes} min after a foul', pbp), 'foul'
        if sit >= 7 and pf == 4 and cut >= 5:
            return None, 'foul'  # some offensive fouls are absent from ESPN's event list
    # The second unit often sits out the end even in tight games. Don't call those injuries.
    if (regular or norm >= 18 and mins <= norm * .3) and mins <= norm * .55 and left >= 18:
        return label('inj', f'Left early · {mins} min, usually {norm:.0f}', pbp), 'exit'
    if me['st'] and norm >= 22 and 3.5 <= left < 21 and ((abs(margin) >= 15 and final >= 10) or (abs(margin) >= 7 and final >= 16)):
        return label('blow', f'Sat the last {left:g} min · {abs(margin)}-point gap at exit', pbp), 'exit' if left >= 14 and final < 16 else 'blow'
    if regular and cut >= 5 and sit >= 10.5 and mins >= norm * .6:
        return label('pull', f'Sat {sit:g} straight minutes in the second half', pbp), 'bench'
    if regular and norm >= 30 and left >= 4 and abs(margin) <= 9 and final <= 9 and cut >= 2:
        return label('pull', f'Sat the last {left:g} min of a close game', pbp), 'exit'
    if norm >= 20 and cut >= 5 and max(prev, before) >= 4:
        return None, 'return' if prev >= 4 else 'second'
    if (left >= 6 and (regular or cut >= 8)) or (cut >= 6 and left >= 1 and after >= 4) or (me['st'] and mins <= 15):
        return None, 'exit'
    if regular and prev == 1 and sit >= 6 and final <= 9 and me['b'][13] <= 5:
        return None, 'bench'  # back-to-back, check for a late benching
    if (cut >= 7 and norm >= 18) or (pf >= 5 and cut >= 4):
        return None, 'recap'
    return None, None


def plain(text):
    return unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode().lower()


HURT = r'\b(?:injur\w*|hurt|sprain\w*|strain\w*|tightness|stiffen\w*|pain|sore\w*|concussion|fracture\w*|bruis\w*|illness|fever|torn|cramp\w*)\b'
EXIT = r'\b(?:left (?!knee|ankle|foot|leg|arm|hip|wrist|hand|shoulder|calf|elbow|hamstring|thigh)|exited|exits|leaves|departed|went down|did not (?:return|play in the second)|didnt return|ruled out|before exiting|on the bench with|missed the (?:second half|rest))'
LIMIT = r'\bminutes?[ -](?:limit|cap|restriction)|\blimited to \d+ minutes'
BENCH = r'\b(?:was |is |got |being )?benched\b|kept on (?:the )?bench late'
BODY = r'\b(?:ankle|knee|back|foot|leg|arm|hip|wrist|hand|shoulder|calf|elbow|hamstring|thigh|groin|head|finger|achilles|rib|toe|quad)\b'


def hurt_reason(text):
    if re.search(r'fever|illness', text):
        return 'Left with an illness'
    part = re.search(BODY, text)
    return 'Left hurt' + (f' ({part[0]})' if part else '')


def recap(g, pid, r, check):
    if pid in r['ej']:
        return label('inj', 'Ejected', ESPN + 'playbyplay/_/gameId/' + g['id'], True)
    url = ESPN + 'recap/_/gameId/' + g['id']
    me = g['players'][pid]
    name = plain(me['n'])
    last = re.sub(r' (jr\.?|sr\.?|ii|iii|iv)$', '', name).split()[-1]
    unique = sum(last in plain(p['n']).split() for p in g['players'].values()) == 1
    # Require the subject and the action together, not just two words anywhere in the story.
    subject = last if unique else name
    for m in re.finditer(r'\b' + re.escape(subject) + r'\b([^.!?;\n]{0,120})', plain(r['text'])):
        clause = m[1].strip()
        if re.search(r'last (?:week|game|season)|previous|ago|returned from|came back|after missing|but returned', clause):
            continue
        if re.match(r'(?:was |got )?ejected\b', clause):
            return label('inj', 'Ejected', url, True)
        if check != 'blow' and re.match(r'(?:was |is |playing |on (?:a )?|had (?:a )?){0,3}(?:' + LIMIT + '|' + BENCH + ')', clause):
            return label('pull', 'Minutes limit' if re.search(LIMIT, clause) else 'Benched', url, True)
        if check == 'foul' and re.search(r'foul trouble|(?:fourth|fifth) foul.{0,45}sat', clause):
            return label('pull', 'Foul trouble', url, True)
        if check in ('exit', 'blow', 'recap') and re.search(HURT, clause) and re.match(r'(?:, |then |before |was |(?:had|scored) \d+ points(?: in \d+ minutes)? before ){0,3}(?:' + EXIT + ')', clause):
            return label('inj', hurt_reason(clause), url, True)
        if check == 'exit' and re.match(r'(?:played|scored).{0,45}(?:got some rest|rested|rest for the playoffs)', clause):
            return label('pull', 'Rested for the playoffs', url, True)
    text = plain(r['text'])
    if check == 'exit' and me['st'] and re.search(r'coach [^.]{1,50}used his reserves|benched (?:all (?:five )?|his )starters', text):
        starters = {p for p, v in g['players'].items() if v['t'] == me['t'] and v['st']}
        if not any(e[2] >= 4 and e[4] in starters for e in g['ev']):
            return label('pull', 'Starters sat the entire fourth quarter', url, True)
    if check == 'blow' and re.search(r'(?:sat|sit|rested) (?:all |the rest of )?their starters (?:in|for most of) the (?:fourth|final)', text):
        # A recap can refer to the other team. Only credit this to a starter on the winning side.
        if me['st'] and g['teams'][me['t']]['pts'] == max(t['pts'] for t in g['teams'].values()):
            return label('blow', 'Starters rested in the fourth quarter', url, True)


def result_key(pid, eid, s, ty, check):
    return f'{CACHE}/results/{pid}/{eid}-{s}-{ty}-{check}.gz'


def fingerprint(pid):
    # espn.save atomically replaces each result, changing the directory mtime.
    # One stat per player instead of opening thousands of files on a career hit.
    path = espn.CACHE / CACHE / 'results' / pid
    return int(time.time() // 86400), path.stat().st_mtime_ns if path.is_dir() else 0


def attach(pid, rows, got, tags):
    """No network on the comparison path, not even for a cache miss."""
    dates = [dt.date.fromisoformat(x['d']) for x in rows]
    for i, row in enumerate(rows):
        game = got[pid, row['id']]['g']
        recent = [r['min'] for r in rows[max(0, i-10):i] if r['s'] == row['s'] and r['tm'] == row['tm']]
        if len(recent) < 4:
            recent += [r['min'] for r in rows[i+1:i+11] if r['s'] == row['s'] and r['tm'] == row['tm']]
        def gap(j):
            if 0 < j < len(rows) and rows[j-1]['s'] == rows[j]['s'] and rows[j-1]['tm'] == rows[j]['tm']:
                return (dates[j] - dates[j-1]).days
            return 0
        result, check = pattern(pid, game, row, statistics.median(recent) if len(recent) >= 4 else 0, (gap(i), gap(i-1), gap(i+1)))
        if check:
            path = espn.CACHE / result_key(pid, row['id'], row['s'], row['ty'], check)
            found = None
            try:
                if path.stat().st_mtime // 86400 == time.time() // 86400:
                    found = json.loads(gzip.decompress(path.read_bytes()))
            except (OSError, ValueError, EOFError):
                pass
            if found is None:
                row['review'] = check
            if found and (not result or not result['confirmed'] or found['confirmed']):
                result = found
        if row['d'] in tags:
            tag, why = tags[row['d']]
            source = result['source'] if result and result['tag'] == tag else None
            row['supporting'] = bool(source and not result['confirmed'])
            result = label(tag, why, source, True)
            row['hand'] = True
        if result:
            row.update(result)


def fetch(url):
    body = espn.fetch(url, tries=2)
    return gzip.decompress(body) if body.startswith(b'\x1f\x8b') else body


def optional(key, ttl, make):
    try:
        return espn.cached(f'{CACHE}/{key}.gz', ttl, make, stale=86400 if ttl else 0)
    except (espn.Refused, OSError, ValueError, KeyError, TypeError, IndexError, ET.ParseError, subprocess.SubprocessError):
        return None  # a missing archive, temporary error or missing pdftotext isn't evidence


def injury_pdf(name, day):
    if day.year < 2022:
        return None
    hour = '05_00PM' if day >= dt.date(2025, 10, 1) else '05PM'
    url = f'https://ak-static.cms.nba.com/referee/injury/Injury-Report_{day}_{hour}.pdf'
    def read():
        pdf = fetch(url)
        return subprocess.run(['pdftotext', '-layout', '-', '-'], input=pdf, timeout=4,
                              capture_output=True, check=True).stdout.decode()
    text = optional(f'nba/{day}', None, read)
    first, _, last = plain(name).partition(' ')
    for line in plain(text or '').splitlines():
        if last and re.search(r'\b' + re.escape(last + ', ' + first) + r'\s+out\s+injury/illness', line):
            return url


def transactions(name, pid, season, day):
    import bs4
    params = dict(Player=name, Team='', BeginDate=f'{season-1}-09-01', EndDate=f'{season}-08-31',
                  ILChkBx='yes', InjuriesChkBx='yes', Submit='Search')
    url = 'https://www.prosportstransactions.com/basketball/Search/SearchResults209.php?' + urllib.parse.urlencode(params)
    def read():
        soup = bs4.BeautifulSoup(fetch(url), 'lxml')
        return [[c.get_text(strip=True) for c in tr.select('td')] for tr in soup.select('tr')]
    rows = optional(f'log/{pid}-{season}', 86400 if season >= espn.current_season() else None, read)
    for r in rows or []:
        if len(r) == 5 and str(day - 3*DAY) <= r[0] <= str(day) and plain(name) in plain(r[3]) and re.search(HURT, plain(r[4])):
            return url


def missed_game(g, pid, season, ty, check):
    """Confirm absence against the actual team schedule; a long break alone doesn't count."""
    tid = g['players'][pid]['t']
    def schedule():
        data = espn.get(f'{espn.SITE}/teams/{tid}/schedule?season={season}&seasontype={ty}', tries=2)
        return [(e['id'], str((dt.datetime.fromisoformat(e['date']) - dt.timedelta(hours=6)).date()))
                for e in data['events'] if e['competitions'][0]['status']['type']['completed']]
    games = optional(f'team/{tid}-{season}-{ty}', 3600 if season >= espn.current_season() else None, schedule)
    if not games:
        return None
    ids = [e for e, _ in games]
    if g['id'] not in ids:
        return None
    j = ids.index(g['id']) + {'exit': 1, 'return': -1, 'second': -2}[check]
    if not 0 <= j < len(ids):
        return None
    played = {e for e, t in espn.season_games(pid, season)['games'] if t == ty}
    if g['id'] in played and ids[j] not in played and (check != 'second' or ids[j+1] in played):
        return dt.date.fromisoformat(games[j][1])


def news_search(q, day):
    q += f' after:{day-DAY} before:{day+2*DAY}'
    url = 'https://news.google.com/rss/search?' + urllib.parse.urlencode(dict(q=q, hl='en-US', gl='US', ceid='US:en'))
    hits = []
    for item in ET.fromstring(fetch(url)).findall('./channel/item'):
        link, title = item.findtext('link', ''), plain(item.findtext('title', ''))
        if not link.startswith('https://news.google.com/') or not item.findtext('pubDate'):
            continue
        published = parsedate_to_datetime(item.findtext('pubDate')).date()
        if day <= published <= day + DAY and '?' not in title:
            hits.append((title, link))
    return hits


def team_story(g, pid, day):
    """Try an official team recap when wire copy misses an exit. Verify the final score."""
    import bs4
    me = g['players'][pid]
    section = TEAMS[int(me['t'])]
    root = f'nba.com/{section}/news'
    score = '-'.join(map(str, sorted((t['pts'] for t in g['teams'].values()), reverse=True)))
    for title, _ in news_search(f'site:{root} "{me["n"]}"', day):
        if score not in title or not title.endswith(' - nba.com'):
            continue
        slug = re.sub('[^a-z0-9]+', '-', title.split(' | ')[0].removesuffix(' - nba.com')).strip('-')
        url = f'https://www.{root}/{slug}'
        article = bs4.BeautifulSoup(fetch(url), 'lxml').article
        if article and score in article.text:
            return {'text': article.get_text(' ', strip=True), 'ej': [], 'source': url}
    return {}


def investigate(pid, g, season, ty, check):
    eid, name, day = g['id'], g['players'][pid]['n'], dt.date.fromisoformat(g['date'])
    r = g.get('report') or optional('espn/' + eid, None, lambda: report(espn.get(espn.SITE + '/summary?event=' + eid, tries=2)))
    if r:
        found = recap(g, pid, r, check)
        if found:
            return found
    if check not in ('exit', 'bench', 'return', 'second'):
        return None
    if season >= 2010:
        term = {'exit': 'injury', 'return': '"minutes restriction"', 'second': '"minutes restriction"', 'bench': 'bench'}[check]
        hits = optional(f'rss/{pid}-{eid}-{check}', 86400 if dt.date.today()-day < 4*DAY else None,
                        lambda: news_search(f'"{name}" {term}', day))
        for title, link in hits or []:
            if plain(name) not in title:
                continue
            text = title.split(plain(name), 1)[1].strip()
            if check == 'bench' and re.match(r'.{0,40}' + BENCH, text) and 'not benched' not in text:
                return label('pull', 'Benched late', link, True)
            if check in ('return', 'second') and re.match(r'(?:\(\w+\) set to return \w+ |will have |on |has |under |a |an |s |with ){0,4}' + LIMIT, text):
                return label('pull', 'Minutes limit', link, True)
            if check == 'exit' and re.match(r'(?:s |was )?(?:' + EXIT + '|.{0,18}injury suffered vs)', text) and re.search(HURT, text):
                return label('inj', hurt_reason(text), link, 'suffered vs' not in text)
    if check == 'exit' and season >= 2021:
        story = optional(f'club/{pid}-{eid}', 86400, lambda: team_story(g, pid, day))
        if story:
            result = recap(g, pid, story, check)
            if result and result['confirmed']:
                return dict(result, source=story['source'])
    if check == 'bench':
        return None
    missed = missed_game(g, pid, season, ty, check)
    if not missed:
        return None
    source = injury_pdf(name, missed) or transactions(name, pid, season, missed)
    if not source and r:
        date, status = r['notes'].get(pid, [None, None])
        if status == 'Out' and date and date[:10] == str(missed):
            source = ESPN + 'game/_/gameId/' + eid
    # Being listed out corroborates the pattern, but never proves why minutes were cut.
    if source and check == 'exit':
        return label('inj', 'Left early · out hurt the next game', source)
    if source:
        return label('pull', 'Shorter minutes after an injury absence', source)


@router.get('/api/reasons/{pid}/{eid}')
def review(pid: int, eid: int, s: int, ty: int, check: Check):
    # Only investigate cached NBA games and real participants. No user-supplied search text or URL.
    g = espn.saved_game(str(eid))
    if not g or ty not in (2, 3):
        raise HTTPException(404, 'Game not found')
    if str(pid) not in g['players'] or s - int(g['date'][:4]) not in (0, 1) or any(int(t) > 30 for t in g['teams']):
        raise HTTPException(404, 'Player or season not found')
    return espn.cached(result_key(pid, eid, s, ty, check), time.time() % 86400,
                       lambda: investigate(str(pid), g, s, ty, check) or {})
