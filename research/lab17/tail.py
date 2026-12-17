"""Market-blind margin law. No selection, mutation or enrollment."""
import os, hashlib, json, datetime as dt, runpy, io
from pathlib import Path
from urllib.request import urlopen
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import gammaln

DAY='2026-12-17'
OUT=Path('out/tail')
IDENT='cbb.margin_student_t_heteroskedastic.v1.shadow'
POLICY=dict(model=IDENT,shadow_only=True,action_authority=False,official_units=0,
            promotion=False,untouched_n=0,status='RED_HOLD',n_sims=100000)
def check(x,msg):
    if not x: raise ValueError(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def write(name,obj):
    with (OUT/name).open('x') as f:json.dump(obj,f,allow_nan=False,indent=2,default=lambda x:x.item())

def law(theta,x,pace,pbar,epi):
    beta,m0,tau,s,g1,g2,nu=theta
    mu=x+beta*np.sign(x)*tau*np.logaddexp(0,(np.abs(x)-m0)/tau)
    v=s*s+g1*np.abs(x)+g2*(pace-pbar)+epi**2
    return mu,v,nu

def fit(train):
    x,p,y=train[['margin','pace','actual_margin']].values.T
    pbar=p.mean()
    def neg(t):
        u,v,n=law(t,x,p,pbar,0.)
        if v.min()<=0:return 1e10
        a=v*(n-2)
        return (.5*np.log(np.pi*a)+.5*(n+1)*np.log1p((y-u)**2/a)).mean()+gammaln(n/2)-gammaln((n+1)/2)
    fits=[minimize(neg,[b,m,t,11,1,0,10],method='L-BFGS-B',
                   bounds=[(0,2),(3,35),(.25,12),(3,35),(0,25),(-10,10),(2.1,150)],
                   options={'ftol':1e-10,'maxiter':400}) for b,m,t in [(0,15,3),(.25,9,5)]]
    good=[f for f in fits if f.success and np.isfinite(f.fun) and f.fun<1e9]
    check(good,'MLE_FAILED')
    best=min(good,key=lambda f:f.fun)
    return dict(theta=best.x.tolist(),pbar=pbar,n=len(x),last_day=train.day.max(),nll=best.fun)

def gate(x):
    check(x.shape==(100000,) and x.dtype.kind in 'iu' and not (x==0).any(),'PFV-04 lattice')
    u,n=np.unique(x,return_counts=True)
    check(len(u)>=40 and set([-2,-1,1,2])<=set(u) and np.ptp(n)>0,'PFV-04 support')
    q=np.quantile(x,[.05,.1,.5,.9,.95],method='inverted_cdf')
    check(np.all(q==q.astype(int)),'PFV-04 endpoints')
    return u,n/len(x),q

def simulate(f,x,p,key,epi=0.):
    check(np.isfinite([x,p,epi]).all() and epi>=0,'inputs')
    mu,v,n=law(f['theta'],x,p,f['pbar'],epi)
    check(v>0 and n>2,'variance')
    seed=int(sha((IDENT+':'+key).encode())[:16],16)
    rng=np.random.default_rng(seed)
    def sample(count,ratio):
        z=rng.standard_t(n,(count+1)//2)*np.sqrt((n-2)/n*v*ratio)
        return np.rint(mu*ratio+np.r_[z,-z][:count]).astype(np.int32)
    a=sample(100000,1)
    for _ in range(100):
        tie=a==0
        if not tie.any():break
        a[tie]=sample(int(tie.sum()),5/40)
    u,w,q=gate(a)
    return u,w,dict(seed=seed,draw_sha256=sha(a.astype('<i4').tobytes()),mu=mu,sigma=np.sqrt(v),
                    mean=float(a.mean()),pace=float(p),epistemic_sd=epi,quantiles=q.tolist(),
                    distinct=len(u),home_win=float((a>0).mean()),support=u.tolist(),mass=w.tolist())

def pace_source():
    history={};sources=[]
    for yr in (2025,2026,2027):
        url=f'https://raw.githubusercontent.com/sportsdataverse/hoopR-mbb-data/48da34803438d3f78506c77a42cc570bd70615f0/mbb/team_box/parquet/team_box_{yr}.parquet'
        data=urlopen(url,timeout=45).read()
        sources.append(dict(url=url,sha=sha(data),utc=dt.datetime.now(dt.UTC).isoformat()))
        b=pd.read_parquet(io.BytesIO(data))
        b['poss']=b.field_goals_attempted+.475*b.free_throws_attempted-b.offensive_rebounds+b.total_turnovers
        b['tip']=pd.to_datetime(b.game_date_time,utc=True).astype('datetime64[ns, UTC]').astype('int64')/1e9
        b=b[b.poss.between(35,130)&(b.tip>0)].copy()
        b=b[~b.duplicated(['game_id','team_id'],keep=False)]
        b=b[b.groupby('game_id').team_id.transform('size')==2].copy()
        b['avg']=b.groupby('game_id').poss.transform('mean')
        for team,z in b.groupby('team_id'):
            history.setdefault(str(int(team)),[]).extend(zip(z.tip,z.avg))
    write('pace_sources.json',sources)
    history={k:sorted(v) for k,v in history.items()}
    def get(g):
        cutoff=pd.Timestamp(g['utc']).timestamp()-48*3600
        samples=[[a for t,a in history.get(str(team),[]) if t<cutoff][-10:] for team in [g['h'],g['a']]]
        return float(np.mean([np.mean(s) for s in samples])) if min(map(len,samples))>=5 else np.nan
    return get

def scores(u,w,y):
    q=u[np.searchsorted(w.cumsum(),[.05,.1,.9,.95])]
    c=w.cumsum()[:-1]
    return dict(crps=float(w@np.abs(u-y)-np.sum(c*(1-c)*np.diff(u))),
                mean=float(w@u),coverage80=int(q[1]<=y<=q[2]),coverage90=int(q[0]<=y<=q[3]))

def run(wide=False):
    check(os.getenv('RUNNER_ENVIRONMENT')=='github-hosted','hosted only')
    OUT.mkdir(parents=True,exist_ok=False)
    root=Path('out/card')
    m=runpy.run_path('cbb-research/scripts/cbb_shadow.py')
    folder=root/'cbb/inputs'
    games,targets,*_=m['load'](folder if (folder/"manifest.json").exists() else root/'history',dt.date.fromisoformat(DAY),m['now']())
    _,_,cal,test,_=m['fit']([g for g in games if g['season']<=2026])
    idx={r['id']:r for r in games}
    pace=pace_source()
    data=pd.DataFrame(test)
    check(data.id.is_unique and data.day.max()<'2026-05','history boundary')
    data['pace']=[pace(idx[str(i)]) for i in data.id]
    original=len(data)
    data=data.dropna(subset=['pace'])
    fits={};rows=[];pmfs={};fail={}
    for day,batch in data[data.day>=('2025-12-01' if wide else '2026-03-03')].groupby('day'):
        # No same-day outcomes. Additional two complete calendar days embargoed.
        train=data[data.day<(pd.Timestamp(day)-pd.Timedelta(days=2)).date().isoformat()]
        f=fits[day]=fit(train)
        for r in batch.itertuples():
            key=str(r.id)
            s=m['legal_scores']((r.total+r.margin)/2,(r.total-r.margin)/2,cal)
            a,b=np.unique(s[:,0]-s[:,1],return_counts=True)
            b=b/len(s)
            check(abs(b[a>0].sum()-r.p_home)<1e-9,'control mismatch')
            try:u,w,z=simulate(f,r.margin,r.pace,key)
            except ValueError as exc:fail[key]=str(exc);continue
            pmfs[key]=(a,b,u,w)
            item=dict(id=key,day=day,native=r.margin,actual=r.actual_margin,seed=z['seed'],digest=z['draw_sha256'])
            for prefix,t,v in [('control',a,b),('shadow',u,w)]:
                item.update({prefix+'_'+k:x for k,x in scores(t,v,r.actual_margin).items()})
            rows.append(item)
    if not wide:fits[DAY]=fit(data)
    write('fits.json',fits)
    write('failures.json',fail)
    live={}
    coverage=json.loads((root/'coverage.json').read_bytes())['cbb']
    if not wide and coverage['status']!='HOLD':
        raw=(root/'cbb/native/card.json').read_bytes()
        check(sha(raw)==coverage['sha256'],'unverified control')
        for r in json.loads(raw)['forecasts']:
            key=r['event_id']
            try:
                check(r['forecast_status']=='FORECAST_GENERATED' and key in coverage['verified_event_ids'],'native hold')
                check(m['ts'](r['start_time_utc'])>m['now'](),'late')
                p=pace(r['model_input_snapshot'])
                _,_,z=simulate(fits[DAY],r['home_margin'],p,key)
                live[key]=dict(**z,control=r['home_margin'],start=r['start_time_utc'],home=r['home_team'],away=r['away_team'],**POLICY)
            except ValueError as exc:live[key]=dict(hold=str(exc))
    write('live.json',live)
    write('blind.json',rows)
    h=hashlib.sha256()
    for k,v in pmfs.items():
        h.update(k.encode())
        for t in v:h.update(t.tobytes())
    write('seal.json',dict(**POLICY,at=m['now']().isoformat(),pmf=h.hexdigest(),history=original,
        pace_exclusions=original-len(data),failed=len(fail),blind=sha((OUT/'blind.json').read_bytes()),live=sha((OUT/'live.json').read_bytes())))
    evaluate(rows,pmfs,idx)

def paired(d):
    if not len(d):return dict(n=0)
    metrics=[k[8:] for k in d.columns if k.startswith('control_') and k!='control_mean']
    dates,ix=np.unique(d.day,return_inverse=True)
    boot=np.random.default_rng(17122026).multinomial(len(dates),[1/len(dates)]*len(dates),5000)
    out=dict(n=len(d),dates=len(dates))
    for k in metrics:
        a=d['control_'+k].values;b=d['shadow_'+k].values
        ci=np.quantile((boot@np.bincount(ix,b-a))/(boot@np.bincount(ix)),[.025,.975])
        out[k]=dict(control=a.mean(),shadow=b.mean(),delta=(b-a).mean(),ci=ci.tolist() if len(dates)>1 else None)
    return out

def evaluate(rows,pmfs,idx):
    raw=Path('historical/experiments/cbb_direction_01/panel.csv').read_bytes()
    check(sha(raw)=='953dc759d246c856f81c09644f69a237413e34f7d0197e15a779def271eb6fa1','wrong panel')
    panel=pd.read_csv(io.BytesIO(raw),dtype={'id':str,'H':str,'A':str})
    check(panel.id.is_unique,'duplicate')
    frame=pd.DataFrame(rows)
    result=dict(all=paired(frame),**POLICY)
    d=frame.merge(panel[['id','day','H','A','spread','margin']],on=['id','day'],validate='1:1')
    records=[]
    for row in d.to_dict('records'):
        k=row['id'];game=idx[k];line=row['spread']
        check(str(game['h'])==row['H'] and str(game['a'])==row['A'] and row['actual']==row['margin'] and abs(line)%1==.5,'line mismatch')
        a,b,u,w=pmfs[k]
        for label,t,v in [('control_',a,b),('shadow_',u,w)]:
            p=float(v[t+line>0].sum());won=float(row['actual']+line>0)
            row[label+'bias']=-np.sign(line)*(row[label+'mean']-row['actual'])
            row[label+'brier']=2*(p-won)**2
            row[label+'logloss']=-np.log(max(1e-12,p if won else 1-p))
            row[label+'excess_pp']=100*(max(p,1-p)-((p>.5)==bool(won)))
        records.append(row)
    d=pd.DataFrame(records)
    d.to_csv(OUT/'matched.csv',index=False)
    for k,mask in [('market',d.spread.notna()),('small',abs(d.spread)<10),('15+',abs(d.spread)>=15),('20+',abs(d.spread)>=20)]:
        result[k]=paired(d[mask])
    z=result['20+'];a=result['all']['crps'];b=result['small']
    result['checks']=dict(untouched_200=False,
        relative_crps=1-a['shadow']/a['control'],crps_gain=a['shadow']<=.99*a['control'] and a['ci'][1]<0,
        bias=abs(z['bias']['shadow'])<=1.5,excess=z['excess_pp']['shadow']<=4,
        coverage=.76<=z['coverage80']['shadow']<=.84,
        small_non_degradation=all(b[k]['ci'][0]<=0 for k in ['brier','logloss']),
        matched_brier=result['market']['brier']['ci'][1]<0,
        matched_logloss=result['market']['logloss']['ci'][1]<0)
    write('summary.json',result)
if __name__=='__main__':run(os.getenv('HISTORICAL_ONLY')=='yes')
