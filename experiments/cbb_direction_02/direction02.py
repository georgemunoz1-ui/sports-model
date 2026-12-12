"""Stable directional calibration. Only admitted examples are passed to walk-forward fitting."""
import numpy as np
import pandas as pd
from admission import require,admit

GRID=np.array([0.,.01,.025,.05,.075,.1,.15,.2])
def logistic(v):
    return 1/(1+np.exp(-np.clip(v,-32,32)))
def loss(p,y):
    return 2*(p-y)**2,-np.log(np.where(y==1,p,1-p))
def gap(d):
    a=(d.a+d.line).to_numpy()
    r=(d.r+d.line).to_numpy()
    return a,r,a*r<0
def stable_beta(g,y,seasons):
    # Solve the convex scalar objective with a monotone derivative, projecting to b >= 0.
    x=g/10
    _,ids,n=np.unique(seasons,return_inverse=True,return_counts=True)
    w=1/(len(n)*n[ids])
    def grad(b):return np.sum(w*x*(logistic(b*x)-y))+.1*b
    if grad(0)>=0:return 0.
    lo,hi=0.,1.
    while grad(hi)<0:hi*=2
    for _ in range(55):
        mid=(lo+hi)/2
        if grad(mid)>0:hi=mid
        else:lo=mid
    return (lo+hi)/2
def fit(tr):
    a,r,sw=gap(tr);y=tr.y.to_numpy()
    def parent(g):
        p=logistic(g[:,None]*GRID)
        return GRID[loss(p,y[:,None])[1].mean(axis=0).argmin()]
    return parent(a),parent(r),stable_beta(np.where(sw,r,a),y,tr.season.to_numpy())
def earlier(d,target):
    cut=target.cut.min()
    return d[(d.day<target.day.min())&(d.available<cut)&(d.tip+172800<cut)]
def walk(rows):
    d=pd.DataFrame(rows);outs=[];folds=[]
    if not len(d):return d,folds
    for month,z in d.groupby(d.day.str[:7],sort=True):
        tr=earlier(d,z)
        fold=dict(month=month,n=len(z),fit_n=len(tr),fit_dates=tr.day.nunique(),cut=z.cut.min())
        folds.append(fold)
        if len(tr)<100 or tr.day.nunique()<10:
            fold['status']='WARMUP';continue
        require(not set(tr.id)&set(z.id) and tr.day.max()<z.day.min(),'temporal overlap')
        ba,br,b=fit(tr)
        fold.update(status='EVALUATED',slope_a=ba,slope_r=br,stable_per_10=b,fit_through=tr.day.max(),
            latest_admitted=max(tr.available.max(),tr.tip.max()+172800))
        z=z.copy();a,r,sw=gap(z)
        z['switch']=sw
        z['unweighted']=logistic(np.where(sw,r*br,a*ba))
        z['stable']=logistic(np.where(sw,r,a)*b/10)
        def price(v):return np.where(v<0,-v/(100-v),100/(100+v))
        h=price(z.hp);z['price']=h/(h+price(z.ap));z['neutral']=.5
        z['tie']=z.stable==.5
        z['retained']=(z.stable>=.52)|(z.stable<=.48)
        z['qualification']='NO_PICK';z['units']=0
        outs.append(z)
    return pd.concat(outs,ignore_index=True) if outs else pd.DataFrame(),folds
def interval(delta,days):
    keys,ids=np.unique(days,return_inverse=True);k=len(keys)
    if k<2:return None,None
    rng=np.random.default_rng(12122026)
    # Chunk resampling to keep memory bounded for multiseason panels.
    sums=np.bincount(ids,weights=delta);n=np.bincount(ids)
    draws=[]
    for _ in range(40):
        w=rng.multinomial(k,np.full(k,1/k),100)
        draws.extend((w@sums)/(w@n))
    return [float(x) for x in np.quantile(draws,[.025,.975])]
def compare(d,arm,baselines,group):
    if not len(d):return []
    y=d.y.to_numpy();rows=[]
    for base in baselines:
        for key,x,z in zip(('class_sum_brier','log_loss'),loss(d[arm].to_numpy(),y),loss(d[base].to_numpy(),y)):
            lo,hi=interval(x-z,d.day)
            rows.append(dict(group=group,n=len(d),dates=d.day.nunique(),arm=arm,benchmark=base,metric=key,
                        value=x.mean(),reference=z.mean(),delta=(x-z).mean(),lo95=lo,hi95=hi))
    return rows
def evaluate(packs,keys,expected):
    rows=admit(packs,keys,expected)
    e,folds=walk(rows)
    result=dict(admitted=len(rows),tested=len(e),status='BLOCKED_NO_AUTHENTICATED_PAIRS' if not rows else 'INSUFFICIENT_HISTORY',
         scores=None,retention=None,switch_gain=None,policy_pass=False,authorization='OFF',qualification='NO_PICK',units=0)
    if not len(e):return result,folds,e
    sw=e[e['switch']];keep=e[e.retained]
    groups={'all':e,'switch':sw,'retained':keep,'omitted':e[~e.retained],
            'switch_retained':sw[sw.retained],'switch_omitted':sw[~sw.retained]}
    groups.update({str(k):z for k,z in e.groupby('season')})
    scores=[v for k,z in groups.items() for v in compare(z,'stable',['neutral','price','unweighted'],k)]
    for k,z in groups.items():scores.extend(compare(z,'unweighted',['price','neutral'],k))
    if len(sw):
        gain=(np.sign(sw.stable-.5)-np.sign(sw.a+sw.line))*(2*sw.y-1)
        lo,hi=interval(gain.to_numpy(),sw.day)
        result['switch_gain']=dict(n=len(sw),net_correct_per_row=float(gain.mean()),lo95=lo,hi95=hi)
    result.update(status='RESEARCH_ONLY',scores=scores,
        retention=dict(total=len(e),retained=len(keep),ties=int(e.tie.sum()),threshold_only=int((~e.retained&~e.tie).sum()),
            switches=len(sw),switches_retained=int(sw.retained.sum()),seasons=e.season.nunique(),dates=e.day.nunique(),
            minimum_met=bool(len(keep)*2>=len(e) and len(sw)>0 and sw.retained.sum()*2>=len(sw)
              and len(e)>=500 and e.day.nunique()>=28 and e.season.nunique()>=2)))
    return result,folds,e
