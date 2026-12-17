"""Hosted read-only acquisition. Each run writes an immutable, independent observation.
No roster proxy for EPM, no DNP inference from hindsight participation.
"""
import concurrent.futures
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

DAY = date.fromisoformat(os.getenv("AVAILABILITY_DAY", "2026-12-17"))
ET = ZoneInfo("America/New_York")
NBA = 'https://site.api.espn.com/apis/site/v2/sports/basketball/nba/'
INDEX = 'https://official.nba.com/nba-injury-report-2026-27-season/'
OUT = Path('out/availability')
TEAMS = set('ATL BOS BKN CHA CHI CLE DAL DEN DET GS HOU IND LAC LAL MEM MIA MIL MIN NO NY OKC ORL PHI PHX POR SA SAC TOR UTAH WSH'.split())
ALIASES = dict(WSH='WAS', GS='GSW', SA='SAS', NY='NYK', NO='NOP', UTAH='UTA')
receipts = {}


def now():
    return datetime.now(timezone.utc)


def stamp(s):
    t = datetime.fromisoformat(s.replace('Z', '+00:00'))
    check(t.tzinfo is not None, 'timezone absent')
    return t


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def put(file, data):
    with file.open('x') as f:
        json.dump(data, f, sort_keys=True, allow_nan=False, indent=2)


def acquire(k, url, raw=False):
    receipts[k] = dict(url=url)
    try:
        with urlopen(Request(url, headers={'User-Agent':'Mozilla/5.0','Cache-Control':'no-cache'}), timeout=12) as resp:
            b = resp.read()
            t = now()
            receipts[k].update(retrieved_utc=t.isoformat(), sha256=hashlib.sha256(b).hexdigest(),
                               source_date=resp.headers.get('Date'), final_url=resp.url)
            with (archive/(k+'.raw')).open('xb') as f:
                f.write(b)
            check(resp.status == 200 and resp.url.startswith('https://'), 'source transport')
            return b if raw else json.loads(b)
    except Exception as e:
        receipts[k]['error'] = str(e)
        return None


def normalize(n):
    return re.sub('[^a-z0-9]', '', unicodedata.normalize('NFKD', n.casefold()).encode('ascii','ignore').decode())


def reconcile(rosters, rotations, reports):
    """One unambiguous provider ID per player. Block all missing Out matches,
    including unknown starter status. Last five completed games define rotation.
    """
    blockers, table = [], {}
    owners = {}
    for team in sorted(TEAMS):
        names, ids = defaultdict(list), {}
        players = rosters.get(team, [])
        for x in players:
            pid = x.get('id')
            if not pid or pid in owners or not x.get('displayName'):
                blockers.append([team, 'duplicate or missing roster identity',pid])
                continue
            owners[pid] = team
            names[normalize(x['displayName'])].append(pid)
            ids[pid] = dict(name=x['displayName'],matched_games=rotations.get(team,{}).get(pid,0))
        if sum(x['matched_games'] > 0 for x in ids.values()) < 5:
            blockers.append([team, 'incomplete rotation'])
        for x in reports:
            if x['team'] != team:
                continue
            if x['status'] == PENDING:
                blockers.append([team, PENDING])
                continue
            possible = names[normalize(x['player'])]
            if len(possible)!=1 or 'status' in ids[possible[0]]:
                blockers.append([team,'UNMATCHED_OR_AMBIGUOUS',x['status'],x['player']])
                continue
            p = ids[possible[0]]
            p.update(status=x['status'], event=x['event'])
            if p['matched_games']==0 and x['status']=='Out':
                blockers.append([team,'OUT_ZERO_ROTATION',x['player']])
        table[team] = ids
    return table, blockers


def net_epm(rotation, rows):
    """Authorized EPM per 100 × change in on-court fraction. Includes replacements."""
    check(set(rotation)==set(rows) and len(rotation)>=5,'player EPM/rotation coverage')
    for pid,x in rows.items():
        for field in ('pre','post','epm'):
            v=x[field]
            check(type(v) in (float,int) and math.isfinite(v),'invalid EPM input')
            if field!='epm':
                check(0<=v<=48,'invalid minutes')
        check(rotation[pid].get('status')!='Out' or x['post']==0, 'Out still active')
    for field in ('pre','post'):
        check(abs(sum(x[field] for x in rows.values())-240)<1e-6,'minute budget')
    return sum((x['post']-x['pre'])*x['epm']/48 for x in rows.values())


def bridge(bundle, event, snapshot, config, epm, pin):
    """Held v1.1 research interface. Never patch or synthesize fitted state."""
    check(os.getenv('GITHUB_ACTIONS')=='true','hosted only')
    check(not bundle['blockers'] and set(bundle['table'])==TEAMS,'ID gate')
    g=bundle['schedule'][event]
    check(snapshot['event_id']==event and event==epm['event_id'],'event mismatch')
    check(stamp(epm['asof'])<=stamp(epm['retrieved'])<=now()<stamp(g['start']),'chronology')
    check(epm['provider'] and hashlib.sha256(json.dumps(epm,sort_keys=True,allow_nan=False).encode()).hexdigest()==pin,'EPM identity')
    bound=dict(snapshot)
    for side in ['home','away']:
        team=g[side][0]
        check(snapshot[side+'_team'] == team,'team mismatch')
        key=side+'_availability_epm_per100'
        check(bound.get(key) in (None,0), 'prior adjustment')
        bound[key]=net_epm(bundle['table'][team],epm[team])
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
    from models.nba.efficiency_monte_carlo_shadow_v1_1 import run
    return dict(shadow_only=True,action_authority=False,official_units=0,
                source_pin=pin,inputs=bound,result=run(bound,config))


PENDING = 'NOT YET SUBMITTED'
def parse(raw, stamp, url, GAMES):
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
            if not line.startswith(DAY.strftime('%m/%d/%Y ')):
                if not active:
                    continue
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
    check(games==set(GAMES) and not remaining and len({r['team'] for r in rows})==2*len(GAMES), 'incomplete report')
    return rows


def nba():
    board=acquire('nba', NBA+'scoreboard?dates='+DAY.strftime('%Y%m%d'))
    schedule, games, holds, reports = {}, {}, [], []
    for e in board['events']:
        c=e['competitions'][0]
        teams={v['homeAway']:(v['team']['abbreviation'],v['team']['displayName']) for v in c['competitors']}
        if stamp(e['date']).astimezone(ET).date()!=DAY:
            continue
        key='@'.join(ALIASES.get(teams[s][0],teams[s][0]) for s in ('away','home'))
        games[key]=(e['id'],teams['away'],teams['home'])
        schedule['NBA:'+e['id']]=dict(start=e['date'],**teams)
    try:
        page=acquire('nba_index',INDEX,True).decode()
        urls=re.findall(r'https://ak-static.cms.nba.com/referee/injury/Injury-Report_\d{4}-\d\d-\d\d_\d\d_\d\d[AP]M.pdf',page)
        times=[(datetime.strptime(u.split('Report_')[1],'%Y-%m-%d_%I_%M%p.pdf').replace(tzinfo=ET),u) for u in urls]
        dt,url=max((t,u) for t,u in times if t<=now() and t.date() in (DAY,DAY-timedelta(days=1)))
        check(acquire('report',url,True),'PDF missing')
        txt=subprocess.check_output(['pdftotext','-raw',archive/'report.raw','-'],encoding='utf8',timeout=20)
        reports=parse(txt,dt,url,games)
        if dt.date()!=DAY or dt.hour<17 or (dt.hour==17 and dt.minute==0):
            holds.append('post-17:00 ET update pending')
    except Exception as e:
        holds.append('NBA report unavailable or incomplete: '+str(e))
    roster, rotation = {}, defaultdict(lambda:defaultdict(int))
    def team_roster(n):
        v=acquire('roster'+str(n), NBA+f'teams/{n}/roster')
        if v and str(v['team']['id'])==str(n):
            roster[v['team']['abbreviation']]=v['athletes']
    def history(t):
        v=acquire('schedule'+str(t), NBA+'scoreboard?dates='+(DAY-timedelta(days=t)).strftime('%Y%m%d'))
        return (v or {}).get('events',[])
    def box(eid):
        d=acquire('box'+eid,NBA+'summary?event='+eid)
        if not d or d['header']['id']!=eid:
            return []
        c=d['header']['competitions'][0]
        if not c['status']['type']['completed'] or stamp(c['date']).astimezone(ET).date()>=DAY:
            return []
        rows=[]
        for v in d['boxscore']['players']:
            team=v['team']['abbreviation']
            for x in v['statistics'][0]['athletes']:
                if x['stats'] and float(x['stats'][0])>0:
                    rows.append((team,x['athlete']['id']))
        return rows
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        list(pool.map(team_roster,range(1,31)))
        past=defaultdict(list)
        for day in pool.map(history,range(1,15)):
            for e in day:
                if e['status']['type']['completed']:
                    for v in e['competitions'][0]['competitors']:
                        past[v['team']['abbreviation']].append(e['id'])
        ids=sorted({eid for lst in past.values() for eid in lst[:5]})
        for eid,rows in zip(ids,pool.map(box,ids)):
            if not rows:
                holds.append('missing rotation history '+eid)
            for team,pid in rows:
                if eid in past[team][:5]:
                    rotation[team][pid]+=1
    table, issues=reconcile(roster,rotation,reports)
    for team in TEAMS:
        if len(set(past[team][:5]))<5:
            holds.append('insufficient history '+team)
    for i,g in schedule.items():
        if stamp(g['start'])<=now():
            holds.append('post-start '+i)
    return dict(table=table,blockers=holds+issues,schedule=schedule,report=reports,
                rotation_events={k:v[:5] for k,v in past.items()},
                status='HOLD',missing=['authorized pregame EPM','fitted NBA efficiency parameters'])


def nhl():
    day=str(DAY)
    sched=acquire('nhl','https://api-web.nhle.com/v1/schedule/'+day)
    if sched:
        games=[g for d in sched['gameWeek'] if d['date']==day for g in d['games']]
        schedule=[(str(g['id']), g['startTimeUTC'],g['awayTeam']['abbrev'],g['homeTeam']['abbrev']) for g in games]
    else:
        board=acquire('nhl_espn','https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/scoreboard?dates='+day.replace('-',''))
        schedule=[]
        for e in board['events']:
            t={v['homeAway']:v['team']['abbreviation'] for v in e['competitions'][0]['competitors']}
            schedule.append(('ESPN:'+e['id'],e['date'],*['SJS' if t[k]=='SJ' else t[k] for k in ('away','home')]))
    roto=acquire('roto','https://www.rotowire.com/hockey/tables/projected-goalies.php?date='+day)
    page=acquire('dfo','https://www.dailyfaceoff.com/starting-goalies/'+day,True)
    dfo=[]
    if page:
        m=re.search(r'id="__NEXT_DATA__".*?>(.*?)</script>',page.decode(),re.S)
        if m:
            props=json.loads(m[1])['props']['pageProps']
            if props.get('date')==day and props.get('specificDate') is True:
                dfo=props['data']
    rows=[]
    for eid,t,a,h in schedule:
        start=stamp(t)
        for team,side,other in [(a,'away','visit'),(h,'home','home')]:
            claims=[]
            for v in dfo:
                if (v['awayTeamAbbreviation'],v['homeTeamAbbreviation'])==(a,h) and v['date']==day and stamp(v['dateGmt'])==start:
                    created=v.get(side+'NewsCreatedAt')
                    if created and stamp(created)<=now():
                        claims.append(dict(source='dfo',id=v.get(side+'GoalieId'),name=v.get(side+'GoalieName'),
                                           status=v.get(side+'NewsStrengthName'),published=created))
            for v in roto or []:
                if (v['visitteam'],v['hometeam'])==(a,h) and v['gamedate']==start.astimezone(ET).strftime('%I:%M %p').lstrip('0'):
                    claims.append(dict(source='roto',id=v.get(other+'PlayerID'),name=v.get(other+'Player'),status=v.get(other+'Status')))
            names={normalize(x['name']) for x in claims if x['name']}
            certified=start>now() and start.astimezone(ET).date()==DAY and len(names)==1 and any(
                x['status']=='Confirmed' and x['name'] and x['id'] for x in claims)
            rows.append(dict(event=eid,team=team,away=a,home=h,start=t,claims=claims,
                             status='CONFIRMED' if certified else 'UNRESOLVED',backup=None,gsax=None))
    return dict(status='HOLD',rows=rows,missing=['confirmed backup evidence','verified GSAx'])


if __name__=='__main__':
    check(os.getenv('GITHUB_ACTIONS')=='true','hosted only')
    archive=OUT/str(DAY)/now().strftime('%Y%m%dT%H%M%S%fZ')
    archive.mkdir(parents=True,exist_ok=False)
    for f in (nhl,nba):
        try:
            result=f()
        except Exception as exc:
            result=dict(status='HOLD',error=repr(exc))
        put(archive/(f.__name__+'.json'),result)
    put(archive/'sources.json',receipts)
    put(OUT/'status.json',dict(scope='receipt diagnostics',archive=str(archive),shadow_only=True,
                              action_authority=False,official_units=0,status='HOLD'))
