"""Isolated retrospective repairs, with the earlier paired audit bound byte-for-byte."""
import json
import os
from pathlib import Path
import sys
import tempfile
from datetime import datetime, timezone
import zipfile

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
OLD = HERE.parent/'opportunity16_audit'
PROD = HERE.parent/'opportunity16'
sys.path[:0] = [str(OLD), str(PROD)]
import paired
from gates import check, equal, sha, inspect_zip, KEY
import football
import goalie
import followup

BRANCH='lab/dec16-opportunity-20261216'
PREV=dict(id=17011829504, size_in_bytes=23355775, name='previous', run=49825372170,
          sha='055d54ae1448429c14be3746f46af60b52806b93',
          digest='sha256:5558b683753e8bd5ec25e3ef45eb6a7c2ac7c1cdae696c3ded5cd96adee6dfee')
ARM=('before','after')
METRICS=('brier','log','mae','crps')


def read(p):
    return pd.read_csv(p,dtype={'player_id':str,'block':str},keep_default_na=False,float_precision='round_trip')


def write(p,x):
    p.write_text(json.dumps(x,allow_nan=False,indent=2,default=lambda v:v.item())+'\n')


def now():
    return datetime.now(timezone.utc).isoformat()


def intake(root,tmp,out):
    pins=[r for r in json.loads((OLD/'sources.json').read_text()) if r['name'] in ('player-nfl','player-nhl')]+[PREV.copy()]
    check(len(pins)==3,'archive scope')
    for m in pins:
        z=root/'archives'/(str(m['id'])+'.zip')
        m['verified_files']=inspect_zip(z,m)
        with zipfile.ZipFile(z) as arc:
            arc.extractall(tmp/m['name'])
    pr=tmp/'previous'
    receipt=json.loads((pr/'receipt.json').read_text())
    check(receipt['commit']==PREV['sha'] and int(receipt['run'])==PREV['run'] and
          receipt['release']=='RED_HOLD' and not receipt['action'],'parent provenance')
    for name in ['gates.py','replay.py','paired.py','sources.json']:
        check(sha((OLD/name).read_bytes())==receipt['code'][name],'parent code '+name)
    for name,source in [('nfl_props.py','player-nfl/manifest.json'),('gridiron.py','player-nfl/availability_manifest.json'),
                        ('nhl_props.py','player-nhl/nhl_manifest.json'),('ice.py','player-nhl/ice_receipt.json')]:
        spec=json.loads((tmp/source).read_text())
        check(sha((PROD/name).read_bytes()) in [spec.get(k) for k in ('code_sha256','code_hash','script_sha256')],'source '+name)
    write(out/'inputs.json',pins)
    return pr


def link(d,ref,sport):
    subset=ref[(ref.league==sport)&((ref.market=='goalie_saves')|(sport=='NFL'))]
    b=subset[subset.arm=='adjusted']
    c=subset[subset.arm=='baseline']
    check(len(d)==len(b)==len(c)==dict(NFL=1768,NHL=44)[sport],'score scope')
    check(not d.duplicated(KEY).any(),'duplicate score')
    for z in (b,c):
        check(not z.duplicated(KEY).any(),'duplicate original')
        f=z.set_index(KEY).loc[pd.MultiIndex.from_frame(d[KEY])]
        for col in ('actual','line'):
            equal(d[col],f[col].values,'changed contract')
        if z is b:
            for col,key in [('p','p_over'),('mae','abs_error'),('brier','brier')]:
                equal(d['before_'+col],f[key].values,'changed '+key)
        else:
            d['control_brier']=f.brier.values
    y=d.actual.gt(d.line).astype(float)
    for a in ARM:
        p=d[a+'_p']
        check(p.between(0.,1.,inclusive='neither').all(),'endpoint probability')
        equal((y-p)**2,d[a+'_brier'],'brier')
        equal(-np.log(np.where(y,p,1-p)),d[a+'_log'],'log')
        check((d[a+'_q90']>=d[a+'_q10']).all(),'quantiles')
        for metric in METRICS:
            check(np.isfinite(d[a+'_'+metric]).all() and d[a+'_'+metric].ge(0).all(),'invalid '+metric)
    if sport=='NFL':
        check(d.block.eq(d.event.str[:7]).all(),'week alignment')
        for a in ARM:
            equal((d[a+'_over_n']+.5)/(d[a+'_n']+1),d[a+'_p'],'smoothing')
    return d


def old_tail(d,arm='before'):
    return d[arm+'_over_n'].eq(0)|d[arm+'_over_n'].eq(d[arm+'_n'])


def diagnostics(d,ng,out):
    orig=old_tail(d)
    new=old_tail(d,'after')
    plus=d.before_over_n.eq(0)
    y=d.actual.gt(d.line)
    opposite=(y==plus)
    check(orig.sum()==609 and (orig&opposite).sum()==50,'tail drift')
    check(not d.player_id.isna().any(),'player')
    flagged=pd.DataFrame({k:d[k] for k in KEY+['block','line','actual','before_p','after_p']})
    flagged['original_tail']=orig
    flagged['opposite_observed']=np.where(orig,opposite.astype(int),-1)
    flagged['after_one_sided']=new
    flagged['after_tail_risk']=np.where(orig,np.where(plus,d.after_p,1-d.after_p),np.nan)
    flagged['gate']=np.select([new,d.after_p.le(.01)|d.after_p.ge(.99),orig],
                              ['WITHHOLD_ONE_SIDED','WITHHOLD_EXTREME','HOLD_PREVIOUSLY_ONE_SIDED'],'HOLD_RESEARCH')
    flagged['action']=False
    flagged.to_csv(out/'nfl_gate.csv',index=False)
    rows=[]
    for unit,g in [('all',d),*list(d.groupby('market')),*list(d.groupby(d.block.str[:4]))]:
        z=g.loc[orig[g.index]]
        hits=opposite.loc[z.index]
        q=np.where(plus.loc[z.index],z.after_p,1-z.after_p)
        q0=np.where(plus.loc[z.index],z.before_p,1-z.before_p)
        rows.append(dict(unit=unit,n=len(g),original_one_sided=len(z),remaining=int(new.loc[z.index].sum()),
                     after_one_sided=int(new.loc[g.index].sum()),opposite=int(hits.sum()),observed_rate=hits.mean(),
                     before_rate=q0.mean(),after_rate=q.mean(),before_expected=q0.sum(),after_expected=q.sum(),
                     after_bias=q.mean()-hits.mean(),before_brier=z.before_brier.mean(),after_brier=z.after_brier.mean(),
                     before_log=z.before_log.mean(),after_log=z.after_log.mean()))
    pd.DataFrame(rows).to_csv(out/'nfl_tails.csv',index=False)
    metrics=[]; rel=[]; risks=[]
    for unit,g in [('NFL',d),('NFL_original_tail',d[orig]),('NFL_other',d[~orig]),
                   *list(d.groupby('market')),*list(d.groupby(d.block.str[:4])),('NHL',ng)]:
        for arm in ARM:
            p=g[arm+'_p']
            y=g.actual.gt(g.line)
            risk=abs(p-.5)+.5
            for threshold in (.9,.95,.99,.999):
                ix=risk>=threshold
                risks.append(dict(unit=unit,arm=arm,threshold=threshold,n=int(ix.sum()),
                                  misses=int(((p.ge(.5)!=y)&ix).sum()),expected_misses=(1-risk[ix]).sum()))
            ece=0
            for k,ix in p.groupby(np.floor(10*p).astype(int)).groups.items():
                gap=p.loc[ix].mean()-y.loc[ix].mean()
                ece+=len(ix)*abs(gap)/len(g)
                rel.append(dict(unit=unit,arm=arm,decile=int(k),n=len(ix),mean_p=p.loc[ix].mean(),observed=y.loc[ix].mean(),gap=gap))
            metrics.append(dict(unit=unit,arm=arm,n=len(g),games=g.event.nunique(),observed=y.mean(),mean_p=p.mean(),
                                sharpness=abs(p-.5).mean(),ece10=ece,
                                **{m:g[arm+'_'+m].mean() for m in METRICS},
                                coverage80=g.actual.between(g[arm+'_q10'],g[arm+'_q90']).mean(),
                                width80=(g[arm+'_q90']-g[arm+'_q10']).mean()))
    for name,records in [('metrics',metrics),('reliability',rel),('extremes',risks)]:
        pd.DataFrame(records).to_csv(out/(name+'.csv'),index=False)
    return dict(one_sided_before=int(orig.sum()),one_sided_after=int(new.sum()),opposite=int(rows[0]['opposite']),
                before_expected=rows[0]['before_expected'],after_expected=rows[0]['after_expected'],
                gates=flagged.gate.value_counts().to_dict())


def tail_calibration(d,out):
    """Secondary marginal calibration experiment. No replacement of the joint law."""
    z=d[old_tail(d)].copy()
    z['up']=z.before_over_n.eq(0)
    z['obs']=z.actual.gt(z.line).eq(z.up).astype(float)
    z['risk']=np.where(z.up,z.after_p,1-z.after_p)
    fit=z[z.block.str.startswith('2023_')]
    test=z[z.block.str.startswith('2024_')].copy()
    check(len(fit)>0 and len(test)>0 and len(fit)+len(test)==609 and
          fit.date.max()<test.date.min(),'date split')
    # Logistic intercept only. A standard normal prior regularizes the offset.
    def move(p,b):
        return p/(p+(1-p)*np.exp(-b))
    low,high=-20.,20.
    for _ in range(70):
        mid=(low+high)/2
        if move(fit.risk,mid).sum()+mid < fit.obs.sum():
            low=mid
        else:
            high=mid
    shift=(low+high)/2
    test['calibrated_risk']=move(test.risk,shift)
    test['marginal_over_p']=np.where(test.up,test.calibrated_risk,1-test.calibrated_risk)
    test[KEY+['block','actual','line','up','obs','before_p','after_p','risk',
              'calibrated_risk','marginal_over_p']].to_csv(out/'tail_forward.csv',index=False)
    result=dict(fit_n=len(fit),fit_last=fit.date.max(),offset=shift,test_n=len(test),
                test_first=test.date.min(),observed=test.obs.mean(),use='Separate 2024 marginal diagnostic only',
                rate_before=.5/1025,rate_pooled=test.risk.mean(),rate_calibrated=test.calibrated_risk.mean())
    for a,q in [('before',.5/1025),('pooled',test.risk),('calibrated',test.calibrated_risk)]:
        result[a+'_brier']=float(((q-test.obs)**2).mean())
        result[a+'_log']=float(-np.log(np.where(test.obs,q,1-q)).mean())
    return result


def inference(d,ng,prev,out):
    check(os.environ.get('GITHUB_ACTIONS')=='true','hosted only')
    idx=dict(np.load(prev/'paired_indices.npz',allow_pickle=False))
    old=read(prev/'paired_candidates.csv')
    summ=json.loads((prev/'paired_summary.json').read_text())
    for k,v in idx.items():
        check(sha(v.tobytes())==summ['schemes'][k]['index_sha256'] and len(v)==paired.B,'bootstrap identity')
    arrays={}; direct=[]; bridge=[]; blocks=[]
    def analyse(sport,g,unit,metric,bcol,acol,comparison):
        grid=sum(paired.calendar(sport),[])
        base=g[bcol].to_numpy()
        after=g[acol].to_numpy()
        grouped=(g[acol]-g[bcol]).groupby(g.block).agg(['sum','size']).reindex(grid,fill_value=0)
        sums=grouped['sum'].to_numpy(float); counts=grouped['size'].to_numpy(int)
        check(counts.sum()==len(g)>0,'invalid period')
        prefix=f'{comparison}_{unit}_{metric}'
        blocks.extend(dict(series=prefix,block=k,delta_sum=x,n=n) for k,x,n in zip(grid,sums,counts))
        ds=float(sums.sum()/len(g))
        for length in paired.LENGTHS:
            key=f'{sport}_L{length}'
            array_key=prefix+'_'+str(length)
            check(array_key not in arrays,'duplicate series')
            values=paired.paired_delta(sums,counts,idx[key])
            arrays[array_key]=values
            yield dict(sport=sport,unit=unit,metric=metric,n=len(g),games=g.event.nunique(),
                       periods=int(sum(counts>0)),before=base.mean(),after=after.mean(),delta=ds,
                       length=length,primary=length==2,index_key=key,replicate_key=array_key,
                       replicate_sha256=sha(values.tobytes()),**paired.infer(ds,values))
    for sport,unit,g in [('NFL','NFL_all',d),('NFL','original_tail',d[old_tail(d)]),
                        ('NFL','other',d[~old_tail(d)]),('NHL','goalie_saves',ng),
                        *(('NFL',m,g) for m,g in d.groupby('market'))]:
        for metric in (('brier','log') if unit in ('NFL_all','original_tail','other') else METRICS):
            direct.extend(analyse(sport,g,unit,metric,'before_'+metric,'after_'+metric,'repair'))
    for length in paired.LENGTHS:
        block=[r for r in direct if r['length']==length and r['metric']=='brier']
        correction=paired.holm({r['unit']:r['p'] for r in block if r['unit'] in football.MARKETS})
        primary=sorted([r for r in block if r['unit'] in ('NFL_all','goalie_saves')],key=lambda r:r['p'])
        check(len(primary)==2,'two repairs')
        p0=min(1,2*primary[0]['p'])
        for i,r in enumerate(primary):
            r['repair_holm_p']=max(p0,r['p'])
        for r in block:
            if r['unit'] in correction:
                r['nfl_market_holm_p']=correction[r['unit']]['holm_p']
    for sport,data in [('NFL',d),('NHL',ng)]:
        for unit,keys in paired.FAMILY[sport].items():
            if unit=='NHL_skater':
                continue
            g=data[data.market.isin(keys)]
            grouped=g.groupby(paired.PKEY,sort=True)
            check(grouped.size().eq(len(keys)).all(),'incomplete composites')
            composite=grouped[['control_brier','before_brier','after_brier']].mean().reset_index()
            results=analyse(sport,composite,unit,'brier','control_brier','after_brier','family')
            for r in results:
                prevrow=old[(old.unit==unit)&(old.length==r['length'])].iloc[0]
                equal([prevrow.baseline,prevrow.adjusted,prevrow.n,prevrow.games],
                      [r['before'],composite.before_brier.mean(),r['n'],r['games']],'old group identity')
                r.update(old_score=prevrow.adjusted,old_holm_p=prevrow.holm_p,changed=True)
                bridge.append(r)
    for r in old[old.unit.isin(['NHL_skater','NBA_rotation'])].itertuples():
        bridge.append(dict(sport=r.league,unit=r.unit,metric='brier',n=r.n,games=r.games,
                           before=r.baseline,after=r.adjusted,delta=r.delta,lo=r.lo,hi=r.hi,p=r.p,
                           length=r.length,primary=r.primary,old_score=r.adjusted,old_holm_p=r.holm_p,changed=False))
    for l in paired.LENGTHS:
        subset=[r for r in bridge if r['length']==l]
        corr=paired.holm({r['unit']:r['p'] for r in subset})
        for r in subset:
            r.update(corr[r['unit']],promotion='HOLD')
    check(len(direct)==90 and len(bridge)==15 and len(arrays)==99,'comparison scope')
    for name,x in [('paired_changes',direct),('five_groups',bridge),('block_sums',blocks)]:
        pd.DataFrame(x).to_csv(out/(name+'.csv'),index=False)
    np.savez_compressed(out/'replicates.npz',**arrays)
    np.savez_compressed(out/'indices.npz',**{k:v for k,v in idx.items() if not k.startswith('NBA')})
    return dict(n_series=len(arrays),replicates=paired.B,primary_length=2,lengths=paired.LENGTHS,
                alpha=.05,method=summ['design'],test=summ['inference'].split('Holm')[0],
                comparisons='Two primary Brier repairs (all NFL market rows, NHL saves) use Holm across two. Five secondary NFL markets use Holm across five. The exploratory five-group comparison uses original controls and unchanged groups from the pinned prior audit. Separate families at each length. No seat evidence.')


def main():
    check(os.getenv('GITHUB_ACTIONS')=='true' and os.getenv('GITHUB_REPOSITORY')=='georgemunoz1-ui/sports-model'
          and os.getenv('GITHUB_REF')=='refs/heads/'+BRANCH and os.getenv('GITHUB_EVENT_NAME')=='push','isolated hosted execution only')
    root=Path(os.environ['RUNNER_TEMP'])
    out=root/'report'
    out.mkdir()
    start=now()
    with tempfile.TemporaryDirectory() as tmp:
        tmp=Path(tmp)
        pr=intake(root,tmp,out)
        ref=read(pr/'historical_support.csv')
        print('Archive pins, SHA manifests and original code passed.',flush=True)
        nfl=football.run(tmp/'player-nfl',out)
        d=link(read(out/'nfl_pairs.csv'),ref,'NFL')
        print('NFL',nfl,flush=True)
        nhl=goalie.run(tmp/'player-nhl',out)
        ng=link(read(out/'nhl_pairs.csv'),ref,'NHL')
        print('NHL',nhl,flush=True)
        quality=diagnostics(d,ng,out)
        forward=tail_calibration(d,out)
        paired_info=inference(d,ng,pr,out)
        secondary=followup.run(tmp/"player-nfl",d,pr,out)
        print('Support',quality,'Paired',paired_info,flush=True)
    workflow=HERE.parents[1]/'.github/workflows/opportunity16-tails.yml'
    code={p.name:sha(p.read_bytes()) for p in [workflow,*sorted(HERE.glob('*.py')),HERE/'README.md']}
    write(out/'receipt.json',dict(start=start,completed=now(),run=os.environ['GITHUB_RUN_ID'],
        attempt=os.environ['GITHUB_RUN_ATTEMPT'],commit=os.environ['GITHUB_SHA'],branch=BRANCH,
        versions=dict(python=sys.version,numpy=np.__version__,pandas=pd.__version__),code=code,
        nfl=nfl,nhl=nhl,secondary=secondary,tail=quality,calibration=forward,paired=paired_info,registration=False,action=False,
        promotion=False,overlay=False,units=0,release='RED_HOLD',pick='NO_PICK',validation='HOLD',
        publication='INELIGIBLE',authority='OFF',health_exit=int((root/'checks/health_exit.txt').read_text())))
    sums=''.join(sha(f.read_bytes())+'  '+f.name+'\n' for f in sorted(out.iterdir()))
    (out/'SHA256SUMS').write_text(sums)


if __name__=='__main__':
    main()
