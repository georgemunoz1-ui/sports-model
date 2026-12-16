"""Prequential, separate binary reliability estimates and analytic support audit."""
import os
import numpy as np
import pandas as pd
from gates import check, equal, KEY, sha
import paired
import goalie

WEIGHT=17.0
LEVELS=['direction','market','position','role']


def read(path):
    return pd.read_csv(path,keep_default_na=False,dtype={'player_id':str},float_precision='round_trip')


def role(half,n):
    check(((half>=0)&(half<=n)&(n>=6)&(n<=12)).all(),'role contract')
    return (4*half//n).clip(upper=3).astype(int)


def earlier(pool,block,first):
    out=pool[(pool.block<block)&(pool.date+pd.Timedelta(days=2)<first)]
    check(len(out)>0 and out.block.max()<block and out.date.max()<first,'missing prior tail rows')
    return out


def rates(src):
    check(len(src)>0 and src.miss.isin([0,1]).all(),'empty training set')
    tables=[]
    for i in range(1,len(LEVELS)+1):
        tab=src.groupby(LEVELS[:i],sort=True).miss.agg(['size','sum'])
        tables.append({tuple(k) if isinstance(k,tuple) else (k,):(int(n),int(m))
                       for k,(n,m) in tab.iterrows()})
    return tables


def posterior(tables,keys,base):
    p=base
    fields={}
    for i,(level,table) in enumerate(zip(LEVELS,tables,strict=True)):
        n,k=table.get(tuple(keys[:i+1]),(0,0))
        p=(k+WEIGHT*p)/(n+WEIGHT)
        fields.update({level+'_n':n,level+'_miss':k})
    check(0<p<1,'invalid estimate')
    return p, fields


def fit(folder,d,out):
    src=pd.read_parquet(folder/'scores.parquet')
    src=src[src.season.isin([2023,2024])].rename(columns=dict(game_id='event',stat='market',
                 threshold='line',prior_position='position'))
    check(len(src)==35728 and not src.duplicated(KEY).any() and (src.last_input<src.date).all(),'source contract')
    src['block']=src.event.str[:7]
    src['role']=role(src.prior_half_snap_games,src.prior_appearances)
    exposures=d[KEY[:2]].drop_duplicates()
    marked=src.merge(exposures,on=KEY[:2],how='left',indicator=True,validate='m:1')
    control=marked[marked._merge=='both']
    pool=marked[marked._merge=='left_only'].copy()
    check(len(control)==len(d)==1768 and len(pool)==33960,'overlap')
    check(not len(pool.merge(exposures,on=KEY[:2])),'training leakage')
    equal((pool.recent_role_p-(pool.actual>pool.line).astype(int))**2,pool.recent_role_brier,'parent loss')
    for m,frame in src.groupby('market'):
        check(frame.line.nunique()==1 and d[d.market==m].line.eq(frame.line.iloc[0]).all(),'changed contract')
    counts=pool.recent_role_p*1025-.5
    equal(counts,counts.round(),'raw count')
    pool=pool[counts.round().isin([0,1024])].copy()
    pool['direction']=(pool.recent_role_p>.5).astype(int)
    pool['miss']=((pool.actual>pool.line)!=pool.direction).astype(int)
    pool=pool.sort_values(KEY)
    prior=control[KEY+['role','position','line','date']].copy()
    prior['date']=prior.date.dt.strftime('%Y-%m-%d')
    frame=d.merge(prior,on=KEY+['position','line','date'],validate='1:1')
    check(len(frame)==len(d),'prior linkage')
    frame['direction']=(frame.before_p>.5).astype(int)
    records=[];fits=[]
    for week,g in frame.groupby('block',sort=True):
        first=pd.Timestamp(g.date.min())
        train=earlier(pool,week,first)
        table=rates(train)
        num=int(train.miss.sum())
        base=(num+.5)/(len(train)+1)
        fits.append(dict(block=week,first_target=g.date.min(),training_rows=len(train),
                         misses=num,train_last=train.date.max().date().isoformat(),
                         training_sha256=sha(train[KEY+['date']+LEVELS+['miss']].to_csv(index=False).encode())))
        # Current outcomes never enter the estimate.
        for r in g[KEY+LEVELS+['after_p','before_one_sided']].itertuples(index=False):
            if r.before_one_sided:
                risk,trace=posterior(table,[getattr(r,c) for c in LEVELS],base)
                p=1-risk if r.direction else risk
            else:
                p=r.after_p
                trace={}
            records.append(dict(event=r.event,player_id=r.player_id,market=r.market,calibrated_p=p,**trace))
    f=frame.merge(pd.DataFrame(records),on=KEY,validate='1:1')
    equal(f.loc[f.before_one_sided==0,'calibrated_p'],f.loc[f.before_one_sided==0,'after_p'],'non-tail change')
    y=f.actual.gt(f.line)
    p=f.calibrated_p
    f['calibrated_brier']=(p-y.astype(float))**2
    f['calibrated_log']=-np.log(np.where(y,p,1-p))
    f['publication']='WITHHOLD'
    check(len(f)==1768 and f.before_one_sided.sum()==609,'missing test records')
    pd.DataFrame(fits).to_csv(out/'calibration_folds.csv',index=False)
    f[KEY+['line','actual','date','block','position','direction','role','before_one_sided','publication']+
      [a+'_'+met for a in ('before','after','calibrated') for met in ('p','brier','log')]+
      [c+'_'+k for c in LEVELS for k in ('n','miss')]].to_csv(out/'calibrated.csv',index=False)
    return f


def evaluate(f,pr,out):
    mask=f.before_one_sided==1
    tail=f[mask]
    stats=[]; tests=[]; arrays={}
    index=dict(np.load(pr/'paired_indices.npz',allow_pickle=False))
    for group,g in [('all',f),('tail',tail),*list(tail.groupby('market')),*list(tail.groupby(tail.block.str[:4]))]:
        y=g.actual.gt(g.line)
        for arm in ['before','after','calibrated']:
            p=g[arm+'_p']
            diff=p-y.astype(float)
            ece=diff.groupby(np.floor(p*10)).sum().abs().sum()/len(g)
            miss=g.direction!=y
            pred=np.where(g.direction,1-p,p)
            ext=(p<=.01)|(p>=.99)
            stats.append(dict(group=group,arm=arm,n=len(g),misses=int(miss.sum()),expected=pred.sum(),
                          miss_rate=miss.mean(),pred_rate=pred.mean(),brier=g[arm+'_brier'].mean(),
                          log=g[arm+'_log'].mean(),ece10=ece,n99=ext.sum(),miss99=(ext&(p.gt(.5)!=y)).sum()))
        if group not in ('all','tail'):
            continue
        for arm in ['before','after']:
            for met in ['brier','log']:
                x=g[arm+'_'+met]
                z=g['calibrated_'+met]
                grid=sum(paired.calendar('NFL'),[])
                tab=(z-x).groupby(g.block).agg(['sum','size']).reindex(grid,fill_value=0)
                delta=float(tab['sum'].sum()/len(g))
                for l in paired.LENGTHS:
                    key=f'{group}_{arm}_{met}_{l}'
                    v=paired.paired_delta(tab['sum'].to_numpy(),tab['size'].to_numpy(),index['NFL_L'+str(l)])
                    arrays[key]=v
                    tests.append(dict(group=group,reference=arm,metric=met,length=l,n=len(g),base=x.mean(),
                                      calibrated=z.mean(),delta=delta,replicate_key=key,
                                      sha256=sha(v.tobytes()),**paired.infer(delta,v)))
    pd.DataFrame(stats).to_csv(out/'calibration_summary.csv',index=False)
    pd.DataFrame(tests).to_csv(out/'calibration_paired.csv',index=False)
    np.savez_compressed(out/'calibration_replicates.npz',**arrays)


def gapcheck(out):
    w=read(out/'nhl_workloads.csv')
    rows=[]
    for label in ['pairs','live','unmatched','other']:
        df=read(out/('nhl_'+label+'.csv'))
        for r in df.itertuples():
            h=w[w.sample_key==r.sample_key]
            check(len(h)>=12 and h.source_start.max()<r.start_utc,'workload source')
            for name,lam,poisson in [('before',h.shots,False),('after',h.after_expected_shots,True)]:
                for gap in str(getattr(r,name+'_gaps')).split('|'):
                    if not gap:continue
                    k=int(gap)
                    prob=goalie.pmf(k,lam,h.weight,r.rate,poisson)
                    check(0<prob<=1,'missing positive support')
                    rows.append(dict(scope=label,sample_key=r.sample_key,player=r.player,arm=name,saves=k,
                                     exact_mass=prob,expected=r.n*prob,probability_of_zero=(1-prob)**r.n,
                                     in_central80=getattr(r,name+'_q10')<=k<=getattr(r,name+'_q90'),
                                     distance_to_line=abs(k-r.line)))
    pd.DataFrame(rows).to_csv(out/'nhl_gap_audit.csv',index=False)


def run(folder,d,pr,out):
    check(os.getenv('GITHUB_ACTIONS')=='true','hosted only')
    f=fit(folder,d,out)
    evaluate(f,pr,out)
    gapcheck(out)
    return dict(scope='Exploratory additional marginal NFL tail diagnostic after evaluation of pool-v1. Never replaces joint draws. Retrospective, hold.',
                population='Prior two seasons through 2024, earlier weeks only, event end proxy date plus two days strictly before first target. Exclude all 526 target player-games entirely. Train on one-sided recent-role controls.',
                prior='Jeffreys overall, recursive parent weight 17 at each level. Original dominant side, market, position, prior half-snap game fraction quartile. Replace only original one-sided estimates. No threshold search.',
                inference='Marginal, paired common saved indices conditional on realized fits. No post-selection or retention claim.',
                gap='Exact probability per observed empty bin, fixed bin zero probability before looking elsewhere. Descriptive only.')

