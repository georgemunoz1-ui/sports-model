"""Public pregame availability receipts for Dec 16. No model calls."""
import csv, hashlib, json, re
from datetime import datetime, timezone, date
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

DAY = '2026-12-16'
ET = ZoneInfo('America/New_York')
TEAMS = dict(NYR=('13','New York Rangers'), PHI=('15','Philadelphia Flyers'),
             NYI=('12','New York Islanders'), COL=('17','Colorado Avalanche'),
             VAN=('22','Vancouver Canucks'), ANA=('25','Anaheim Ducks'),
             SJS=('18','San Jose Sharks'), VGK=('37','Vegas Golden Knights'))
PAIRS = [('NYR','PHI'), ('NYI','COL'), ('VAN','ANA'), ('SJS','VGK')]


def stamp(s):
    t = datetime.fromisoformat(s.replace('Z','+00:00'))
    if not t.tzinfo:
        raise ValueError('undated timezone')
    return t


def run(out: Path):
    out = Path(out)
    raw = out/'nhl_raw'
    raw.mkdir(parents=True, exist_ok=True)
    links = dict(schedule='https://api-web.nhle.com/v1/schedule/'+DAY,
                 dfo='https://www.dailyfaceoff.com/starting-goalies/'+DAY,
                 nhl='https://www.nhl.com/news/nhl-lineup-projections-2026-27-season',
                 roto='https://www.rotowire.com/hockey/tables/projected-goalies.php?date='+DAY)
    links.update({t:'https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/injuries?team='+v[0]
                  for t,v in TEAMS.items()})
    sources, data, games, rows, blocked = {}, {}, {}, [], []

    def fetch(k):
        info = sources[k] = {'url':links[k]}
        try:
            try:
                res = urlopen(Request(links[k],headers={'User-Agent':'Mozilla/5.0'}),timeout=15)
            except HTTPError as e:
                res = e
            with res:
                body = res.read()
                now = datetime.now(timezone.utc)
                digest = hashlib.sha256(body).hexdigest()
                path = raw/(k+'-'+digest+'.raw')
                path.write_bytes(body)
                info.update(http=res.code, final_url=res.url, received=now.isoformat(),
                            server_date=res.headers.get('Date'), sha256=digest, file=str(path.relative_to(out)))
                if res.code != 200 or res.url != links[k]:
                    raise ValueError('HTTP %s or redirect'%res.code)
                served = parsedate_to_datetime(info['server_date'])
                if now.astimezone(ET).date().isoformat()!=DAY or abs((now-served).total_seconds())>1800:
                    raise ValueError('outside game day or stale HTTP response')
                if k=='dfo':
                    page = json.loads(re.search(r'id="__NEXT_DATA__".*?>(.*?)</script>',body.decode(),re.S)[1])['props']['pageProps']
                    if page['date']!=DAY or page['specificDate'] is not True:
                        raise ValueError('wrong DFO date')
                    data[k]=page['data']
                    return
                if k=='nhl':
                    article=json.loads(re.search(r'(<script[^>]*>)(\{"@type":"NewsArticle".*?\})</script>',body.decode(),re.S)[2])
                    info['published']=article['datePublished']
                    if stamp(article['datePublished']).astimezone(ET).date().isoformat()!=DAY:
                        raise ValueError('article published for another day')
                    raise ValueError('projected lineup prose for review only, no confirmed roles inferred')
                data[k] = json.loads(body)
        except Exception as e:
            info['blocked'] = str(e)
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(fetch,links))

    now = datetime.now(timezone.utc)
    for pair in PAIRS:
        try:
            g, = [g for d in data['schedule']['gameWeek'] if d['date']==DAY for g in d['games']
                  if (g['awayTeam']['abbrev'],g['homeTeam']['abbrev'])==pair]
            start = stamp(g['startTimeUTC']).astimezone(ET)
            if (start.date().isoformat()!=DAY or start<=now or g['gameScheduleState']!='OK'
                    or g['gameState'] not in ('FUT','PRE')):
                raise ValueError('not scheduled pregame')
            for team in pair:
                games[team]=dict(game_id=g['id'],pair=pair,start=g['startTimeUTC'])
        except Exception as e:
            blocked.append([pair,'missing/ambiguous or ineligible NHL schedule: '+str(e)])
            continue
        try:
            r, = [r for r in data['roto'] if (r['visitteam'],r['hometeam'])==pair]
            if r['gamedate'] != start.strftime('%I:%M %p').lstrip('0'):
                raise ValueError('RotoWire ET start time mismatch')
            for team,side in zip(pair,['visit','home']):
                name = r.get(side+'Player','')
                label = r.get(side+'Status')
                status = {'Expected':'PROJECTED','Confirmed':'STARTER'}.get(label)
                if not status or not name or name != f"{r.get(side+'PlayerFN')} {r.get(side+'PlayerLN')}" or not r.get(side+'PlayerID'):
                    blocked.append([team,'missing goalie identity or unsupported status',label])
                    continue
                rows.append(dict(team=team,player=name,status=status,source='roto',
                                 source_status=label,source_id=r[side+'PlayerID']))
        except Exception as e:
            blocked.append([pair,'goalie source missing/ambiguous: '+str(e)])

        try:
            d, = [d for d in data['dfo'] if d['date']==DAY and stamp(d['dateGmt'])==start and
                  (d['awayTeamAbbreviation'],d['homeTeamAbbreviation'])==pair]
            for team,side in zip(pair,['away','home']):
                label=d[side+'NewsStrengthName']
                name=d[side+'GoalieName']
                detail=dict(team=team,player=name,source='dfo',source_status=label,
                            source_id=d[side+'GoalieId'],news=d[side+'NewsSourceUrl'],created=d[side+'NewsCreatedAt'])
                if not name or not detail['source_id'] or label not in ('Confirmed','Likely','Probable'):
                    blocked.append([team,'DFO no explicit eligible assignment',detail])
                    continue
                if stamp(detail['created'])>now:
                    raise ValueError('future DFO news')
                current=next((v for v in rows if v['team']==team),None)
                detail['status']='STARTER' if label=='Confirmed' else 'PROJECTED'
                if current and current['player']!=name:
                    rows.remove(current)
                    blocked.append([team,'conflicting goalie names',current,detail])
                elif not current:
                    rows.append(detail)
                elif detail['status']=='STARTER':
                    rows.remove(current)
                    rows.append(dict(detail,other=current))
                else:
                    current['other']=detail
        except Exception as e:
            blocked.append([pair,'DFO missing or invalid: '+str(e)])

    for team,(tid,club) in TEAMS.items():
        if team not in games:
            continue
        try:
            feed=data[team]
            reported=stamp(feed['timestamp'])
            sources[team]['timestamp']=feed['timestamp']
            if (feed['status']!='success' or feed['season']['year']!=2027 or
                reported.astimezone(ET).date().isoformat()!=DAY or not -60<=(now-reported).total_seconds()<=1800):
                raise ValueError('stale, future or wrong-season ESPN snapshot')
            for item in feed['injuries']:
                try:
                    a=item['athlete']
                    if str(a['team']['id'])!=tid or a['team']['displayName']!=club:
                        raise ValueError('wrong ESPN team')
                    name=a['firstName']+' '+a['lastName']
                    if a['position']['abbreviation'] not in ('C','D','LW','RW','F'):
                        raise ValueError('not a skater')
                    if item['status'] not in ('Out','Injured Reserve'):
                        raise ValueError('not OUT/IR')
                    ret=item['details']['returnDate']
                    if stamp(item['date'])>reported or date.fromisoformat(ret)<=date.fromisoformat(DAY):
                        raise ValueError('future injury or return date not after game day')
                    rows.append(dict(team=team,player=name,status='OUT',source=team,source_id=item['id'],
                                     source_status=item['status'],injury_date=item['date'],return_date=ret))
                except Exception as e:
                    blocked.append([team,item.get('athlete',{}).get('displayName'),item.get('status'),str(e)])
        except Exception as e:
            blocked.append([team,'ESPN team feed missing/ambiguous: '+str(e)])
    unique=[]
    for row in rows:
        identity=(row['team'],row['player'].casefold())
        if sum((r['team'],r['player'].casefold())==identity for r in rows)!=1:
            blocked.append([identity,'duplicate or conflicting player'])
        else:
            unique.append(row)
    report=dict(day=DAY,as_of=now.isoformat(),sources=sources,games=games,rows=unique,blocked=blocked,
                notes=['No backup inferred from a starter or projected lineup. Missing records are unknown.',
                       'RotoWire date query plus exact NHL matchup and ET time. Expected is projected only.'])
    (out/'nhl_sources.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n',encoding='utf8')
    with (out/'nhl_status.csv').open('w',newline='',encoding='utf8') as f:
        writer=csv.DictWriter(f,fieldnames=['team','player','status'],extrasaction='ignore')
        writer.writeheader()
        writer.writerows(unique)
    return report
