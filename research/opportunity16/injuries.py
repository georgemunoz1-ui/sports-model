"""Read the latest indexed NBA report for the Dec 16 slate. No inferred availability."""
import csv
import hashlib
import json
import re
import subprocess
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
INDEX = 'https://official.nba.com/nba-injury-report-2026-27-season/'
BASE = 'https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-12-16_'
PENDING = 'NOT YET SUBMITTED'
# Dec 16 ESPN scoreboard, in away/home order
GAMES = {
    'WAS@BOS': ('401910117', ('WSH', 'Washington Wizards'), ('BOS', 'Boston Celtics')),
    'LAC@CHA': ('401910118', ('LAC', 'LA Clippers'), ('CHA', 'Charlotte Hornets')),
    'PHX@DET': ('401910119', ('PHX', 'Phoenix Suns'), ('DET', 'Detroit Pistons')),
    'GSW@IND': ('401910120', ('GS', 'Golden State Warriors'), ('IND', 'Indiana Pacers')),
    'CLE@ORL': ('401910121', ('CLE', 'Cleveland Cavaliers'), ('ORL', 'Orlando Magic')),
    'DAL@BKN': ('401910122', ('DAL', 'Dallas Mavericks'), ('BKN', 'Brooklyn Nets')),
    'SAS@TOR': ('401910123', ('SA', 'San Antonio Spurs'), ('TOR', 'Toronto Raptors')),
    'UTA@CHI': ('401910124', ('UTAH', 'Utah Jazz'), ('CHI', 'Chicago Bulls')),
    'MIA@MEM': ('401910125', ('MIA', 'Miami Heat'), ('MEM', 'Memphis Grizzlies')),
    'NYK@NOP': ('401910126', ('NY', 'New York Knicks'), ('NO', 'New Orleans Pelicans')),
    'SAC@OKC': ('401910127', ('SAC', 'Sacramento Kings'), ('OKC', 'Oklahoma City Thunder')),
    'MIL@HOU': ('401910128', ('MIL', 'Milwaukee Bucks'), ('HOU', 'Houston Rockets')),
    'LAL@MIN': ('401910129', ('LAL', 'Los Angeles Lakers'), ('MIN', 'Minnesota Timberwolves')),
}


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def fetch(url, dest):
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Cache-Control':'no-cache'}), timeout=25) as response:
                data = response.read()
                check(data and response.status == 200, 'empty NBA response')
                dest.write_bytes(data)
                return dict(url=url, fetched_utc=datetime.now(timezone.utc).isoformat(),
                            sha256=hashlib.sha256(data).hexdigest(), file=dest.name,
                            last_modified=response.headers.get('Last-Modified'))
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2)


def parse(raw, stamp, url):
    header = 'Injury Report: ' + stamp.strftime('%m/%d/%y %I:%M %p')
    check(raw.strip().startswith(header), 'wrong PDF timestamp')
    rows, seen, games = [], set(), set()
    team = matchup = ''
    remaining = []
    active = False
    for line in raw.splitlines():
        line = ' '.join(line.split())
        if not line or line == header or re.fullmatch(r'Page \d+ of \d+', line):
            continue
        if re.match(r'\d\d/\d\d/\d{4} ', line):
            if not line.startswith('12/16/2026 '):
                break
            active = True
            line = line[11:]
        if not active:
            continue
        line = re.sub(r'^\d\d:\d\d \(ET\) ', '', line)
        if re.match(r'[A-Z]{3}@[A-Z]{3} ', line):
            matchup, line = line.split(' ', 1)
            check(not remaining and matchup in GAMES and matchup not in games, 'invalid matchup '+matchup)
            games.add(matchup)
            event, *remaining = GAMES[matchup]
            team = ''
        if remaining and line.startswith(remaining[0][1]+' '):
            team, full = remaining.pop(0)
            line = line[len(full)+1:]
        check(team, 'unidentified team '+line)
        match = re.fullmatch(r'([^,]+), (.+?) (Out|Doubtful|Questionable|Probable|Available)(?: (.*))?', line)
        if line == PENDING:
            player, status, reason = '', PENDING, ''
        elif match:
            last, first, status, reason = match.groups()
            player = first+' '+last
        else:
            check(rows and rows[-1]['team']==team and rows[-1]['player'],
                  'unexpected PDF line '+line)
            rows[-1]['reason'] = (rows[-1]['reason']+' '+line).strip()
            continue
        check((team, player) not in seen, 'duplicate NBA record')
        seen.add((team, player))
        rows.append(dict(team=team, player=player, status=status, reason=reason or '',
                         matchup=matchup, event='NBA:'+event, report_et=stamp.strftime('%Y-%m-%d %H:%M'), url=url))
    check(games==set(GAMES) and not remaining and len({r['team'] for r in rows})==26, 'incomplete report')
    return rows


def run(out: Path):
    index = fetch(INDEX, out/'injury_index.html')
    stamps = set(re.findall(re.escape(BASE)+r'(\d{2}_\d{2}[AP]M)\.pdf', (out/index['file']).read_text()))
    check(stamps, 'missing Dec 16 index')
    stamp = max(datetime.strptime('20261216'+s,'%Y%m%d%I_%M%p').replace(tzinfo=ET) for s in stamps)
    check(stamp <= datetime.now(ET), 'future NBA timestamp')
    url = BASE+stamp.strftime('%I_%M%p.pdf')
    pdf = fetch(url, out/'injury_report.pdf')
    raw = subprocess.check_output(['pdftotext', '-raw', out/pdf['file'], '-'], encoding='utf8',timeout=25)
    rows = parse(raw, stamp, url)
    with (out/'rows.csv').open() as source:
        pairs = {(r['event'],r['team']) for r in csv.DictReader(source)}
    check(pairs == {(r['event'],r['team']) for r in rows}, 'forecast/report matchup mismatch')
    dest = out/'injuries.csv'
    with dest.open('w',newline='') as f:
        writer = csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    receipt = dict(index=index, pdf=pdf, report_et=stamp.isoformat(), events=len(GAMES),
                   counts=Counter(r['status'] for r in rows),
                   pending=[r['team'] for r in rows if r['status']==PENDING],
                   injuries_sha256=hashlib.sha256(dest.read_bytes()).hexdigest())
    (out/'injury_receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')
    return receipt
