"""Rebuild the P0 evidence from the project root, or from portable p0-inputs.json."""
import csv, hashlib, glob, json, math, statistics as st, sys, zipfile
from pathlib import Path
from slate_safety import report_delta, CONTROL_VERSION
root=Path(__file__).resolve().parent.parent
def rows(p):
    with open(p) as f: return list(csv.DictReader(f))
def sources():
    old='/tmp/hosted/branch-evidence-nfl.zip'
    tracefiles=sorted(glob.glob('refresh/hosted128/2026_15_*-result.json'))
    ea,ab,tr='eon/Dec20-Settlements.csv','visual/Attribution.csv','review/side_scores.csv'
    z=zipfile.ZipFile(old)
    x={r['event_id']:r['diagnostics'] for r in json.loads(z.read('card/diagnostic_card.json'))['forecasts']}
    def trim(t):
        head=t['arms']['combined']['contribution_trace']['total_points']
        return dict(event={k:t['event'][k] for k in ('event_id','start_time_utc')},cutoff_utc=t['cutoff_utc'],model_artifact_sha256=t['model_artifact_sha256'],report_missing_count=t['features']['report_missing_count'],arms=dict(combined=dict(contribution_trace=dict(total_points=head))))
    pairs=[]
    for f in tracefiles:
        b=json.loads(Path(f).read_text())['trace']
        pairs.append([trim(x[b['event']['event_id']]),trim(b)])
    def keep(r,keys): return {k:r[k] for k in keys.split()}
    test=[keep(r,'id league method side line result conditional_p market_brier brier fair') for r in rows(ea) if r['market']=='OU' and r['early']=='True' and r['market_brier']]
    train=[keep(r,'day event_id p y') for r in rows(tr) if r['league']=='CBB' and r['market']=='Total' and int(r['day']) in (16,17,18)]
    return dict(pairs=pairs,train=train,test=test,paired=rows(ab),sha256={Path(f).name:hashlib.sha256(Path(f).read_bytes()).hexdigest() for f in [old,*tracefiles,ea,ab,tr]})
def build(src):
    test,train,pairs,paired=map(src.get,('test','train','pairs','paired'))
    assert len({r['id'] for r in test})==len(test)==54 and len(pairs)==4 and len(paired)==34
    assert len({r['event_id'] for r in train})==len(train)==85
    assert all(a['report_missing_count']==2 and b['report_missing_count']==0 for a,b in pairs)
    for r in test:
        assert r['result'] in ('W','L')
        for k,m in [('conditional_p','brier'),('fair','market_brier')]:
            assert abs((float(r[k])-(r['result']=='W'))**2-float(r[m]))<1e-9
    for r in paired:
        for name,a,b in [('model_first','updated_fixed','first'),('line_second','last','updated_fixed'),('line_first','old_new_line','first'),('model_second','last','old_new_line')]:
            assert abs(float(r[a])-float(r[b])-float(r[name]))<1e-8
        for name,k,l in [('first','old_over','first_line'),('updated_fixed','fixed_over','first_line'),('last','latest_over','last_line')]:
            assert float(r['actual'])!=float(r[l])
            assert abs(float(r[name])-(float(r[k])-(float(r['actual'])>float(r[l])))**2)<1e-8
    xy=[(float(r['p'])-.5,float(r['y'])-.5) for r in train]
    raw=sum(x*y for x,y in xy)/sum(x*x for x,y in xy)
    w=max(0,min(1,raw))
    def stats(rr):
        return dict(n=len(rr),won=sum(r['result']=='W' for r in rr),expected=sum(float(r['conditional_p']) for r in rr),brier=st.mean(float(r['brier']) for r in rr),market=st.mean(float(r['market_brier']) for r in rr),sum_delta=sum(float(r['brier'])-float(r['market_brier']) for r in rr))
    cbb=[r for r in test if r['league']=='CBB']
    hosted=[r for r in cbb if r['method'].startswith('Hosted')]
    high=[r for r in test if float(r['conditional_p'])>=.60]
    def score(p): return dict(brier=st.mean((i-(r['result']=='W'))**2 for i,r in zip(p,hosted)),logloss=st.mean(-math.log(i if r['result']=='W' else 1-i) for i,r in zip(p,hosted)))
    base=[float(r['conditional_p']) for r in hosted]
    def sums(group):
        return {k:sum(float(r[k]) for r in group) for k in 'model_first line_second line_first model_second'.split()}
    return dict(version=CONTROL_VERSION,authority=False,nfl=[report_delta(a,b) for a,b in pairs],paired34={lg:sums([r for r in paired if lg in ('ALL',r['league'])]) for lg in ['ALL','NBA','NHL','NFL','CBB']},all54=stats(test),high_ids=[r['id'] for r in high],high={lg:stats([r for r in high if lg in ('ALL',r['league'])]) for lg in ('ALL','CBB','NBA','NFL')},hosted_high=stats([r for r in high if r in hosted]),cbb33=stats(cbb),hosted31=stats(hosted),retrospective=dict(train=len(train),raw_weight=raw,weight=w,test=len(base),original=score(base),shadow=score([.5+w*(p-.5) for p in base]),market=score([float(r['fair']) for r in hosted])))
if __name__=='__main__':
    path=root/'p0-inputs.json'
    if '--extract' in sys.argv: path.write_text(json.dumps(sources(),indent=2))
    data=build(json.loads(path.read_text()))
    (root/'controls.json').write_text(json.dumps(data,indent=2))
