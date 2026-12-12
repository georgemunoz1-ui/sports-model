import json,os,hashlib
from pathlib import Path
import pandas as pd
from admission import require
from direction02 import evaluate,compare
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def audit():
    c=pd.read_csv('clock_audit.csv')
    p=c[c.parent=='included']
    require(c.id.is_unique and len(c)==2048 and len(p)==1599,'source census')
    require(p.published.isna().all() and p.disposition.eq('NO_PUBLICATION_CLOCK_AND_POSTGAME_CAPTURE').all(),'clock status')
    require((pd.to_datetime(p.capture,utc=True,format='mixed')>pd.to_datetime(p.tip,unit='s',utc=True)).all(),'late classification')
    return dict(sources=len(c),parent_lines=len(p),no_publication=len(p),postgame_capture=len(p),authenticated=0)
def legacy_only():
    d=pd.read_csv('legacy.csv',float_precision='round_trip')
    require(d.id.is_unique and len(d)==1221 and d.day.nunique()==91 and d['switch'].sum()==560,'legacy cohort')
    return pd.DataFrame([r for name,z in [('all',d),('switch',d[d['switch']])] for r in
        compare(z,'unweighted',['price','neutral'],'LEGACY_ONLY_'+name)])
def main():
    require(os.getenv('GITHUB_ACTIONS')=='true' and os.getenv('RUNNER_ENVIRONMENT')=='github-hosted'
        and os.getenv('GITHUB_REPOSITORY')=='georgemunoz1-ui/sports-model'
        and os.getenv('GITHUB_REF')=='refs/heads/research/cbb-direction-02-20261212','hosted branch required')
    for line in Path('SHA256SUMS').read_text().splitlines():
        h,name=line.split('  ',1);require(sha(name)==h,'drift '+name)
    census=audit()
    trust=json.loads(Path('trusted.json').read_text())
    result,folds,events=evaluate(**trust)
    record=dict(experiment='CBB-Direction-02',sha=os.environ['GITHUB_SHA'],run=os.environ['GITHUB_RUN_ID'],
        prior_audit=census,primary=result,fold_count=len(folds),event_count=len(events),
        release='RED_HOLD',overlay='OFF',production_change=False,promotion=False,prospective_status='NOT_ENROLLED')
    dest=Path('results');dest.mkdir(exist_ok=False)
    (dest/'record.json').write_text(json.dumps(record,indent=2,allow_nan=False))
    if len(folds):pd.DataFrame(folds).to_csv(dest/'folds.csv',index=False)
    if len(events):events.to_csv(dest/'events.csv',index=False)
    legacy_only().to_csv(dest/'legacy_only.csv',index=False)
    (dest/'SHA256SUMS').write_text(''.join(sha(p)+'  '+p.name+'\n' for p in sorted(dest.iterdir())))
    print(json.dumps(record,indent=2))
if __name__=='__main__':main()
