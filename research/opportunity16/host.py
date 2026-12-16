"""Research only, no price input. Fixed 10% shrink toward even odds as an ablation."""
from pathlib import Path
import csv, os, json, hashlib, importlib, math, platform
from datetime import datetime, timezone
from collections import defaultdict
import numpy as np
def now():
    stamp=datetime.now(timezone.utc)
    if not ('2026-12-16T08' <= stamp.isoformat() < '2026-12-16T17'):
        raise ValueError("Outside held pregame research period")
    return stamp.isoformat()

def grade(out,lg):
    import pandas as pd
    if lg=='nfl':
        df=pd.read_parquet(out/'scores.parquet')
        if not np.isfinite(df[["actual","threshold"]].to_numpy()).all() or (df.actual==df.threshold).any():
            raise ValueError("Invalid outcome or push")
        records=((r.game_id,r.player_id,r.stat,r.recent_role_p,int(r.actual>r.threshold)) for r in df.itertuples())
    else:
        with (out/('folds.csv' if lg=='nba' else 'backtest_details.csv')).open() as f:
            data=list(csv.DictReader(f))
        for r in data:
            if lg=='nhl' and r['status']!='scored':
                continue
            val=float(r['actual' if lg=='nhl' else 'observed'])
            line=float(r['line'])
            if not math.isfinite(val) or not math.isfinite(line) or val==line or (lg=='nba' and int(r['outcome_over'])!=int(val>line)):
                raise ValueError("Unresolved or invalid outcome")
        records=((r['event'],r['player_id'],r['market'],float(r['over']),int(r['outcome_over']) if lg=='nba' else int(float(r['actual'])>float(r['line']))) for r in data if lg=='nba' or r['status']=='scored')
    seen=set()
    buckets=defaultdict(list)
    for e,p,m,q,y in records:
        if (e,p,m) in seen or not 0<=q<=1: raise ValueError('duplicate or invalid')
        seen.add((e,p,m))
        band=next(i for i in (.70,.65,.60,.55,.50) if max(q,1-q)>=i)
        for b in ('all',str(band)):
            buckets[m,b].append((e,q,y))
    summaries=[]
    for (m,b),cases in buckets.items():
        groups=defaultdict(list)
        for e,q,y in cases:
            a=.9*q+.05
            def log(p):
                return -math.log(max(p if y else 1-p,1e-12))
            groups[e].append([max(q,1-q),float((q>.5)==bool(y)) if q!=.5 else .5,(q-y)**2,(a-y)**2,log(q),log(a),float(q==.5)])
        scores=np.array([np.mean(v,axis=0) for v in groups.values()])
        delta=scores[:,3]-scores[:,2]
        values=scores.mean(axis=0)
        summaries.append(dict(market=m,lower_bound=b,n=len(cases),games=len(groups),confidence=values[0],accuracy_tie_half=values[1],brier=values[2],shrink_brier=values[3],log=values[4],shrink_log=values[5],tie_share=values[6],delta_se=delta.std(ddof=1)/len(groups)**.5 if len(groups)>1 else None))
    if summaries:
        with (out/'calibration.csv').open('x') as f:
            w=csv.DictWriter(f,fieldnames=summaries[0]); w.writeheader();w.writerows(summaries)
    if lg!='nfl':
        with (out/'rows.csv').open() as f:
            live=list(csv.DictReader(f))
        if live:
            for r in live:
                if float(r['push'])!=0: raise ValueError('half lines required')
                r.update(shadow_over=.9*float(r['over'])+.05,shadow_under=.9*float(r['under'])+.05)
            with (out/'sensitivity.csv').open('x') as f:
                w=csv.DictWriter(f,fieldnames=live[0]);w.writeheader();w.writerows(live)
if __name__=='__main__':
    lg=os.environ['TRACK']
    if os.getenv('GITHUB_ACTIONS')!='true' or lg not in ('nba','nhl','nfl'):raise RuntimeError('hosted only')
    start=now()
    out=Path(os.environ['RUNNER_TEMP'])/'report'
    importlib.import_module(lg+'_props').run(out)
    grade(out,lg)
    for module in {"nba":["injuries","rotation"],"nhl":["nhl_feed","ice"],"nfl":["gridiron"]}[lg]:
        importlib.import_module(module).run(out)
    if lg=="nba":
        import rotation
        for state in ("in","out"):
            rotation.run(out,state)
    receipt=dict(start=start,end=now(),scope=lg,code=os.environ['GITHUB_SHA'],run=os.environ['GITHUB_RUN_ID'],python=platform.python_version(),numpy=np.__version__,status='RED_HOLD',action=False,registration=False,prices=False,units=0)
    (out/'receipt.json').write_text(json.dumps(receipt,indent=2))
    with (out/'SHA256SUMS').open('x') as f:
        for p in sorted(out.rglob('*')):
            if p.is_file() and p.name!='SHA256SUMS': print(hashlib.sha256(p.read_bytes()).hexdigest(),str(p.relative_to(out)),sep='  ',file=f)

