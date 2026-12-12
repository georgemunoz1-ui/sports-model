"""CBB-Direction-01. Isolated ATS research, no live use."""
import hashlib,json,os
from pathlib import Path
import numpy as np
import pandas as pd

SLOPES=np.array([0.,.01,.025,.05,.075,.10,.15,.20])
WEIGHTS=[0.,.5,1.]
ARMS=['A','R','calA','unweighted','neutral','price','D']
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def require(ok,why):
    if not ok:raise ValueError(why)
def validate(d):
    require(d.id.is_unique and d.day.between('2025-12-01','2026-04-06').all(),'day or duplicate')
    require(np.isfinite(d.drop(columns='day')).all().all(),'nonfinite')
    require((d.spread%1==.5).all() and (d[['home_price','away_price']].abs()>=100).all().all(),'contract')
    require((d.tip>d.feature_cutoff).all() and (d.latest_box_tip+172800<d.feature_cutoff).all(),'chronology')
    day=pd.to_datetime(d.tip,unit='s',utc=True).dt.tz_convert('America/Los_Angeles').dt.strftime('%Y-%m-%d')
    require(day.eq(d.day).all(),'wrong Pacific date')
def read():
    for line in Path('SHA256SUMS').read_text().splitlines():
        h,k=line.split('  ',1);require(sha(k)==h,k)
    info=json.loads(Path('lineage.json').read_text())
    require(sha('README.md')==info['protocol'][0].split()[0],'protocol')
    require(sha('bank.npy')==info['bank.npy'],'bank')
    d=pd.read_csv('panel.csv',float_precision='round_trip')
    validate(d)
    sampled=pd.read_csv('coverage.csv')
    require(sampled.id.is_unique and len(sampled)==2048 and set(d.id)==set(sampled[sampled.status=='included'].id),'coverage')
    require(not set(info['reviewed_ids_sha256'])&{hashlib.sha256(str(i).encode()).hexdigest() for i in sampled.id},'audit overlap')
    lines=d.merge(sampled,on=['id','day','spread','home_price','away_price'],validate='1:1')
    require(len(lines)==len(d),'matched lines')
    return d
def raw(m,t,line,bank):
    h=np.floor((t+m)/2+bank[:,0]+.5);a=np.floor((t-m)/2+bank[:,1]+.5)
    ok=(h>=0)&(a>=0)&(h!=a)
    return np.mean((h-a+line)[ok]>0)
def prob(x,b):return 1/(1+np.exp(-np.asarray(x)*b))
def loss(p,y):
    p=np.asarray(p);y=np.asarray(y)
    return 2*(p-y)**2,-np.log(np.where(y==1,p,1-p))
def score(x):
    return np.sign(x-.5)
def quality(p,y):
    b,l=loss(p,y)
    return np.array([b.mean(),l.mean(),-np.mean(score(p)*(2*y-1))])
def earlier(train,val):
    cutoff=val.feature_cutoff.min()
    sub=train[(train.day<val.day.min())&(train.tip+172800<cutoff)]
    require(not set(sub.id)&set(val.id),'overlap')
    return sub
def fit(tr):
    params=[]
    for k in ['ga','gr']:
        p=prob(tr[k].to_numpy()[:,None],SLOPES)
        params.append(float(SLOPES[loss(p,tr.y.to_numpy()[:,None])[1].mean(axis=0).argmin()]))
    return params+[float(max(1e-9,tr.gr.abs().median()))]
def apply(z,params):
    a,r,med=params
    c=z.copy()
    c['calA']=prob(c.ga,a)
    c['calR']=prob(c.gr,r)
    c['proximity']=1-np.exp(-((c.gr.abs()/med)**2))
    c['unweighted']=np.where(c['switch'],c.calR,c.calA)
    for i,w in enumerate(WEIGHTS):
        weight=c['switch']*c.proximity*w
        c['p'+str(i)]=(1-weight)*c.calA+weight*c.calR
    return c
def choose(inner):
    z=inner[inner['switch']]
    if len(z)<20 or z.day.nunique()<5:return 0,0.,0.
    base=quality(z.p0,z.y);idx=0;best=base[1]
    for k in (1,2):
        metrics=quality(z['p'+str(k)],z.y)
        if (metrics<base).all() and metrics[1]<best:
            idx=k;best=metrics[1]
    p=z['p'+str(idx)]
    take=p.ne(.5)
    if take.sum()<20:return idx,0.,0.
    base=quality(p[take],z.y[take]);best=base[1];q=threshold=0.
    for frac in [.25,.50]:
        t=(p-.5).abs().quantile(frac)
        use=take&((p-.5).abs()>=t)
        if use.sum()<max(20,len(z)/2) or z.day[use].nunique()<5:continue
        m=quality(p[use],z.y[use])
        if (m<base).all() and m[1]<best:best=m[1];q=frac;threshold=float(t)
    return idx,q,threshold
def fold(d,month,log):
    val=d[d.day.str[:7]==month].copy()
    if val.empty:return None
    tr=earlier(d,val)
    if len(tr)<100 or tr.day.nunique()<10:return None
    records=[]
    def record(a,b,kind):
        require(a.day.max()<b.day.min() and a.tip.max()+172800<b.feature_cutoff.min(),'training embargo')
        log.append(dict(fold=month,kind=kind,train_n=len(a),train_end=a.day.max(),last_eligible=a.tip.max()+172800,
                        test_start=b.day.min(),test_end=b.day.max(),first_cutoff=b.feature_cutoff.min(),test_n=len(b)))
    for t in pd.date_range('2025-12-08',tr.day.max(),freq='7D'):
        b=tr[(tr.day>=str(t.date()))&(tr.day<str((t+pd.Timedelta(days=7)).date()))]
        if b.empty:continue
        a=earlier(tr,b)
        if len(a)<40 or a.day.nunique()<4:continue
        record(a,b,'inner')
        records.append(apply(b,fit(a)))
    if not records:return None
    inner=pd.concat(records)
    if len(inner)<30 or inner.day.nunique()<4:return None
    require(inner.id.is_unique and inner.tip.max()+172800<val.feature_cutoff.min(),'inner leakage')
    ix,frac,threshold=choose(inner)
    params=fit(tr)
    out=apply(val,params)
    out['D']=out['p'+str(ix)]
    out['kept']=out.D.ne(.5)&(~out['switch']|((out.D-.5).abs()>=threshold))
    out['explicit_reject']=out.D.ne(.5)&~out.kept
    out['overrode']=out.kept&(score(out.D)*out.ga<0)
    out['qualification']='NO_PICK';out['units']=0
    record(tr,val,'outer')
    log[-1].update(inner_n=len(inner),inner_switches=int(inner['switch'].sum()),slope_A=params[0],slope_R=params[1],
                   median_R_gap=params[2],weight=WEIGHTS[ix],reject_quantile=frac,threshold=threshold)
    return out

def summarize(e):
    summary=[];interval=[]
    for name,flag in [('all',e.id.notna()),('switch',e['switch']),('agree',~e['switch']),
         ('kept',e.kept),('omitted',~e.kept),('switch_kept',e['switch']&e.kept),
         ('switch_omitted',e['switch']&~e.kept),('override',e.overrode),
         ('switch_R_near_line',e['switch']&(e.gr.abs()<2)),
         ('switch_near_line_far_A',e['switch']&(e.gr.abs()<2)&((e.ga-e.gr).abs()>=2)),
         ('switch_projections_close',e['switch']&((e.ga-e.gr).abs()<2))]+[
         (month,e.day.str[:7]==month) for month in sorted(e.day.str[:7].unique())]:
        z=e[flag]
        if z.empty:
            summary.append(dict(cohort=name,n=0,dates=0,arm='D',kept=0))
            continue
        y=z.y.to_numpy()
        days,di=np.unique(z.day,return_inverse=True)
        nd=len(days)
        w=np.random.default_rng(12122026).multinomial(nd,np.ones(nd)/nd,4000)
        den=w@np.bincount(di)
        metrics={}
        for k in ARMS:
            p=z[k].to_numpy();b,l=loss(p,y)
            side={'A':np.sign(z.ga.to_numpy()),'R':np.sign(z.gr.to_numpy())}.get(k,score(p))
            if k=='D':side=np.where(z.kept,side,0)
            signed=side*(2*y-1)
            metrics[k]=(b,l,signed)
            summary.append(dict(cohort=name,n=len(z),dates=nd,arm=k,kept=int((signed!=0).sum()),
                   wins=int((signed>0).sum()),losses=int((signed<0).sum()),abstain=int((signed==0).sum()),
                   brier=b.mean(),logloss=l.mean(),net_per_game=signed.mean()))
        for k in ARMS[:-1]:
            for j,metric in enumerate(['Brier','logloss','net_per_game']):
                delta=metrics['D'][j]-metrics[k][j]
                lo,hi=np.quantile(w@np.bincount(di,weights=delta)/den,[.025,.975])
                interval.append(dict(cohort=name,metric=metric,baseline=k,delta=delta.mean(),lo=lo,hi=hi))
    return pd.DataFrame(summary),pd.DataFrame(interval)
def tests(d):
    for attr,value in [('day','2026-12-05'),('spread',1.),('latest_box_tip',d.iloc[0].feature_cutoff-172800)]:
        bad=d.copy();bad.loc[0,attr]=value
        try:validate(bad)
        except ValueError:pass
        else:raise AssertionError(attr)
    v=d[d.day.str[:7]=='2026-01']
    sample=d.iloc[:1].copy();sample['tip']=v.feature_cutoff.min()-172800
    require(earlier(sample,v).empty,'strict 48-hour tie exclusion')
    require(np.isclose(loss(.5,1)[0],.5),'Brier convention')
def main():
    require(os.getenv('GITHUB_ACTIONS')=='true' and os.getenv('RUNNER_ENVIRONMENT')=='github-hosted'
         and os.getenv('GITHUB_REPOSITORY')=='georgemunoz1-ui/sports-model'
         and os.getenv('GITHUB_REF')=='refs/heads/research/cbb-direction-01-20261212','isolated hosted run only')
    d=read();tests(d)
    bank=np.load('bank.npy',allow_pickle=False)
    require(bank.shape==(5754,2),'paired bank')
    d['ga']=d.A_m+d.spread;d['gr']=d.R_m+d.spread;d['switch']=d.ga*d.gr<0
    d['y']=(d.margin+d.spread>0).astype(int)
    d['neutral']=.5
    def implied(x):return np.where(x<0,-x/(100-x),100/(100+x))
    h=implied(d.home_price)
    d['price']=h/(h+implied(d.away_price))
    for k in ['A','R']:
        d[k]=[raw(m,t,line,bank) for m,t,line in zip(d[k+'_m'],d[k+'_t'],d.spread)]
    log=[];outs=[]
    for month in ['2026-01','2026-02','2026-03','2026-04']:
        o=fold(d,month,log)
        if o is None:continue
        # Fixed-feature mutation test: current and future outcomes must not affect the current policy.
        ctl=d.copy();mask=ctl.day.str[:7]>=month
        ctl.loc[mask,'y']=1-ctl.loc[mask,'y']
        other=fold(ctl,month,[])
        require(o[['D','kept','overrode']].equals(other[['D','kept','overrode']]),'label leakage')
        outs.append(o)
    require(len(outs)>0,'no admissible outer fold')
    e=pd.concat(outs,ignore_index=True)
    fixed=['A_m','R_m','A_t','R_t','spread']
    require(e.id.is_unique and e.set_index('id')[fixed].equals(d.set_index('id').loc[e.id.tolist(),fixed]),'margin mutation')
    require(e[ARMS].gt(0).all().all() and e[ARMS].lt(1).all().all(),'degenerate p')
    require((~e.overrode|e['switch']).all(),'non-switch override')
    summary,interval=summarize(e)
    def wins(refs,cohort):
        z=interval[(interval.cohort==cohort)&interval.baseline.isin(refs)&(interval.metric!='net_per_game')]
        return bool(len(z)==len(refs)*2 and (z.hi<0).all())
    gates=['PASS','HOLD_UNVERIFIED_QUOTE_TIME','PASS_UNCHANGED',
           'PASS' if wins(['A','calA'],'all') else 'FAIL','PASS_UNCHANGED',
           'PASS' if wins(['price','neutral'],'all') else 'FAIL',
           'HOLD_NO_PROSPECTIVE_REPLICATION','BLOCKED']
    record=dict(run=os.environ['GITHUB_RUN_ID'],sha=os.environ['GITHUB_SHA'],experiment='CBB-Direction-01',
         prior='CBB-Rotation-01 ARCHIVE_AND_REJECT_FOR_ATS',input_rows=len(d),tested=len(e),dates=int(e.day.nunique()),
         n_switch=int(e['switch'].sum()),overrides=int(e.overrode.sum()),threshold_abstentions=int(e.explicit_reject.sum()),
         confidence_ties=int(e.D.eq(.5).sum()),tests='PASS chronology, mutation, signed contract, frozen projection, embargo and cohort checks',
         gates=gates,authenticated_quotes=0,prospective_games=0,release='RED_HOLD',qualification='NO_PICK',
         action='OFF',overlay='OFF',units=0,promotion=False,production_changes=False)
    p=Path('results');p.mkdir(exist_ok=False)
    for key,df in [('summary',summary),('paired_intervals',interval),('folds',pd.DataFrame(log)),('events',e)]:
        df.to_csv(p/(key+'.csv'),index=False)
    (p/'record.json').write_text(json.dumps(record,indent=2))
    (p/'SHA256SUMS').write_text(''.join(sha(x)+'  '+x.name+'\n' for x in sorted(p.iterdir())))
    print(record)
    print(summary[summary.cohort.isin(['all','switch','override'])].to_string(index=False))
if __name__=='__main__':main()
