"""Chronological regular-season reconstruction. No archived quote or live grades."""
from law import *
from pathlib import Path
from datetime import datetime,timezone
import os,json,hashlib,time,urllib.request as u
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo
from itertools import groupby
import host_nba as host
from fractions import Fraction
import nba
PT=ZoneInfo('America/Los_Angeles')
out=Path(os.environ['RUNNER_TEMP'])/'result'
def tests():
    h=[('h'+str(i),100+i,96) for i in range(15)]
    a=[('a'+str(i),105,108+i) for i in range(15)]
    w=mixture(h,a);p,q,j=law(w,True,True)
    check(abs(w['h14',114,96]-11/180)<1e-12,'windows')
    check(p[120]==0 and j[120].sum()==0 and np.all(j[(T-M[:,None])%2==1]==0),'settlements')
    r,s=law(mixture(a,h),True)
    check(np.allclose(p,r[::-1]) and np.allclose(q,s),'orientation')
    check(np.isclose(p[M>0].sum()-p[M>1].sum(),p[M==1].sum()),'one')
    centers=[(101,100),(96,111),(121,112)]
    ref=nba._Law(centers,Fraction(1,10),Fraction(1,10))
    p,q=law({(str(i),x,y):1/3 for i,(x,y) in enumerate(centers)},False)
    check(abs(float(ref.home_win)-sum(p[M>0]))<1e-10,'legacy')
    print('Kernel checks passed')
def fetch(team,year):
    url=host.BASE+'/teams/'+str(team)+f'/schedule?season={year}&seasontype=2'
    for n in range(3):
        try:
            with u.urlopen(u.Request(url,headers={'Accept':'application/json'}),timeout=20) as r:
                raw=r.read()
                receipt=dict(url=url,sha256=hashlib.sha256(raw).hexdigest(),captured=datetime.now(timezone.utc).isoformat())
                data=json.loads(raw)
                check(int(data['team']['id'])==team and data['requestedSeason']['year']==year,'wrong scope')
                return data['events'],receipt
        except Exception:
            if n==2:raise
            time.sleep(1+n)
def metrics(p,q,m,t):
    home=p[M>0].sum();one=p[abs(M)==1].sum()
    def ll(x):return -np.log(max(float(x),1e-15))
    def crps(grid,mass,y):return ((mass.cumsum()-(grid>=y))**2).sum()
    def cover(z,f,y,cuts):return np.mean([(f[z>k].sum()-int(y>k))**2 for k in cuts])
    return dict(win_bs=(home-int(m>0))**2,win_ll=ll(home if m>0 else 1-home),
        margin_crps=crps(M,p,m),total_crps=crps(T,q,t),margin_log=ll(p[M==m].sum()),
        p_one=one,one_bs=(one-int(abs(m)==1))**2,
        spread_bs=cover(M,p,m,[-10.5,-6.5,-3.5,-1.5,1.5,3.5,6.5,10.5]),
        total_bs=cover(T,q,t,[210.5,215.5,220.5,225.5,230.5,235.5,240.5]))
def cohort(year):
    check(os.environ.get('GITHUB_ACTIONS')=='true','hosted')
    tests()
    seen=defaultdict(dict);sources={}
    with ThreadPoolExecutor(4) as pool:
        for team,(events,rec) in enumerate(pool.map(lambda team:fetch(team,year),range(1,31)),1):
            sources[team]=rec
            for e in events:
                c,=e['competitions']
                if e['season']['year']!=year or e.get('seasonType',e['season'])['type']!=2 or not c['status']['type']['completed']:continue
                s={x['homeAway']:x for x in c['competitors']}
                at=datetime.fromisoformat(e['date']).astimezone(PT)
                h,a=[int(s[k]['team']['id']) for k in ['home','away']]
                x,y=[int(s[k]['score']['value']) for k in ['home','away']]
                check(team in (h,a) and str(c['id'])==str(e['id']) and team not in seen[e['id']] and x!=y,'bad event')
                seen[e['id']][team]=(at.date().isoformat(),str(e['id']),h,a,x,y)
    games=[]
    for g in seen.values():
        check(len(g)==2 and len(set(g.values()))==1,'source mismatch')
        games.append(next(iter(g.values())))
    check(len(games)>=1200 and max(games)[0]<f'{year}-05-01' and min(games)[0]>=f'{year-1}-10-01','regular season')
    return sorted(games),sources

def evaluate(games,factor):
    history=defaultdict(list);rows=[]
    for day,block in groupby(sorted(games),key=lambda x:x[0]):
        block=list(block)
        for _,event,h,a,x,y in block:
            if min(len(history[h]),len(history[a]))<15:continue
            w=mixture(history[h],history[a])
            row=dict(day=day,event=event,margin=x-y,total=x+y)
            for label,repair in [('legacy',False),('smooth',True)]:
                row[label]=metrics(*law(w,repair),x-y,x+y)
            if factor is not None:
                row['corrected']=metrics(*law(w,True,one_factor=factor),x-y,x+y)
                check(abs(row['corrected']['win_bs']-row['smooth']['win_bs'])<1e-10,'winner shift')
            rows.append(row)
        for _,event,h,a,x,y in block:
            history[h].append((event,x,y));history[a].append((event,y,x))
    return rows

def fit(year):
    games,sources=cohort(year)
    rows=evaluate(games,None)
    count=sum(abs(r['margin'])==1 for r in rows)
    forecast=sum(r['smooth']['p_one'] for r in rows)
    # Aggregate odds correction from the previous season only.
    factor=(count/(len(rows)-count))/(forecast/(len(rows)-forecast))
    return dict(factor=factor,year=year,n=len(rows),one=count,expected=forecast,sources=sources)

def main():
    training=fit(2024)
    games,sources=cohort(2025)
    rows=evaluate(games,training['factor'])
    days=sorted(set(r['day'] for r in rows))
    rng=np.random.default_rng(16122026)
    weights=rng.multinomial(len(days),np.ones(len(days))/len(days),size=5000)
    counts=np.array([sum(r['day']==d for r in rows) for d in days])
    summary={}
    for left,right in [('legacy','smooth'),('legacy','corrected'),('smooth','corrected')]:
        summary[left+'_'+right]={}
        for k in rows[0]['legacy']:
            v=np.array([[r[l][k] for l in [left,right]] for r in rows])
            delta=v[:,1]-v[:,0]
            daily=np.array([sum(d for d,r in zip(delta,rows) if r['day']==day) for day in days])
            summary[left+'_'+right][k]=[*v.mean(axis=0),delta.mean(),*np.quantile((weights@daily)/(weights@counts),[.025,.975])]
    result=dict(training=training,games=len(games),n=len(rows),start=days[0],end=days[-1],days=len(days),observed_one=sum(abs(r['margin'])==1 for r in rows),summary=summary,sources=sources,rows=rows)
    (out/'history.json').write_text(json.dumps(result))
if __name__=='__main__':main()
