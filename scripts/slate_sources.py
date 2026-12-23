"""Capture a Pacific-date census. ESPN 'close' means displayed at capture,
never a certified closing price. Fetch time does not prove quote freshness.
"""
import concurrent.futures as cf
import datetime as dt
import gzip
import hashlib
import json
import math
from pathlib import Path
import time
from urllib.request import urlopen
from zoneinfo import ZoneInfo

SLUGS={'CBB':'basketball/mens-college-basketball','FBS':'football/college-football',
       'FCS':'football/college-football','NFL':'football/nfl','NBA':'basketball/nba',
       'NHL':'hockey/nhl','MLS':'soccer/usa.1','WNBA':'basketball/wnba','MLB':'baseball/mlb'}
GROUPS={'FBS':'80','FCS':'81','CBB':'50'}
PT=ZoneInfo('America/Los_Angeles')
UTC=dt.timezone.utc

def iso(t):
    return t.astimezone(UTC).isoformat().replace('+00:00','Z')

def instant(s):
    t=dt.datetime.fromisoformat(s.replace('Z','+00:00'))
    if t.tzinfo is None:
        raise ValueError('timestamp missing offset')
    return t

def parse_line(s):
    s=str(s).strip().lower().replace('−','-')
    if s in ('pk','pick','pickem'):
        return 0.
    v=float(s[1:] if s[:1] in ('o','u') else s)
    if not math.isfinite(v):
        raise ValueError('invalid line')
    return v

def quote(offers, stamp, league):
    for offer in offers or ():
        book=(offer.get('provider') or {}).get('name')
        if not book:
            continue
        q={}
        for market, sides, keys in (
                ('moneyline',('home','away'),('home_ml','away_ml')),
                ('pointSpread',('home','away'),('home_ats','away_ats')),
                ('total',('over','under'),('over','under'))):
            try:
                if league=='MLS' and market=='moneyline':
                    continue # three-way prices require a draw-aware contract
                pair=[offer[market][s]['close'] for s in sides]
                if market!='moneyline':
                    a,b=(parse_line(x['line']) for x in pair)
                    if market=='total' and a==b and a>0:
                        q['total']=a
                    elif market=='pointSpread' and a==-b:
                        q['home_line']=a
                    else:
                        continue
                for k,x in zip(keys,pair):
                    try:
                        p=str(x['odds']).replace('−','-').upper()
                        val=100 if p in ('EVEN','EV','EVS') else int(p)
                        if abs(val)>=100:
                            q[k]=val
                    except (TypeError,KeyError,ValueError):
                        continue
            except (TypeError,KeyError,ValueError):
                continue
        if q:
            return dict(book=book,captured=stamp,**q)
    return {}

def pull(job):
    league,date,root=job
    base=f'https://site.api.espn.com/apis/site/v2/sports/{SLUGS[league]}/scoreboard'
    url=base+'?dates='+date+'&limit=500'+('&groups='+GROUPS[league] if league in GROUPS else '')
    src=dict(league=league,date=date,url=url,errors=[])
    for attempt in range(3):
        try:
            with urlopen(url,timeout=18) as r:
                b=r.read()
                server_date=r.headers.get('Date')
            stamp=iso(dt.datetime.now(UTC))
            events=json.loads(b)['events']
            if not isinstance(events,list):
                raise ValueError('missing events array')
            name='raw/'+league+'_'+date+'.json.gz'
            with (root/name).open('xb') as f:
                f.write(gzip.compress(b,mtime=0))
            src.update(captured=stamp,server_date=server_date,file=name,
                       sha256_raw=hashlib.sha256(b).hexdigest(),n=len(events),
                       status='limit_reached' if len(events)>=500 else 'ok')
            return src,events
        except Exception as e:
            src['errors'].append(str(e))
            if attempt<2:
                time.sleep(1+attempt)
    src.update(status='failed')
    return src,[]

def extract(event,src,day):
    t=instant(event['date'])
    if t.astimezone(PT).date()!=day:
        return None
    league=src['league']
    c=event['competitions'][0]
    status=event['status']['type']
    if status['name']!='STATUS_SCHEDULED' or status['state']!='pre' or instant(src['captured'])>=t:
        return dict(id=str(event['id']),league=league,name=event.get('name'),start=iso(t),
                    excluded=status['name'] if status['name']!='STATUS_SCHEDULED' else 'START_PASSED')
    g=dict(id=str(event['id']),league=league,start=iso(t),neutral=c['neutralSite'],
           source=src['file'],captured=src['captured'])
    for x in c['competitors']:
        s=x['homeAway']
        team=x['team']
        g[s]=team['displayName']
        g[s[0]+'id']=str(team['id'])
        g[s[0]+'abbr']=team.get('abbreviation') or team['displayName']
    if g['aid']==g['hid'] or not all(g[x].isdecimal() for x in ('id','aid','hid')):
        raise ValueError('invalid identities')
    g['quote']={}  # Schedule identity only. Prices are joined after simulation.
    return g

def capture(day:str,root:Path)->list[dict]:
    d=dt.date.fromisoformat(day)
    root=Path(root)
    (root/'raw').mkdir(parents=True,exist_ok=True)
    if (root/'sources.json').exists() or (root/'slate.json').exists():
        raise FileExistsError('use a fresh capture directory')
    jobs=[(l,(d+dt.timedelta(days=i)).strftime('%Y%m%d'),root) for l in SLUGS for i in (0,1)]
    meta=dict(day=day,timezone='America/Los_Angeles',sources=[],excluded=[],errors=[])
    games={}
    with cf.ThreadPoolExecutor(9) as pool:
        for src,events in pool.map(pull,jobs):
            meta['sources'].append(src)
            for event in events:
                try:
                    g=extract(event,src,d)
                    if g is None:
                        continue
                    if 'excluded' in g:
                        meta['excluded'].append(g)
                        continue
                    if g['id'] in games:
                        previous=games[g['id']]
                        if any(g[k]!=previous[k] for k in ('aid','hid','start')):
                            raise ValueError('conflicting duplicated event')
                        continue
                    games[g['id']]=g
                except Exception as e:
                    meta['errors'].append(dict(source=src['file'],event=event.get('id') if isinstance(event,dict) else None,error=str(e)))
    slate=sorted(games.values(),key=lambda x:(x['start'],x['league'],x['id']))
    meta['complete_sources']=not meta['errors'] and all(x['status']=='ok' for x in meta['sources'])
    meta['counts']={l:sum(x['league']==l for x in slate) for l in SLUGS}
    for name,v in [('sources',meta),('slate',slate)]:
        with (root/(name+'.json')).open('x') as f:
            json.dump(v,f,indent=2,allow_nan=False)
    return slate

if __name__=='__main__':
    import sys
    games=capture(sys.argv[1],Path(sys.argv[2]))
    print('pregame',len(games),'quotes',sum(bool(g['quote']) for g in games))
