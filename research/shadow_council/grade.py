"""Read-only scoring of a pinned hosted freeze. Never choose a new line at grading."""
from collections import defaultdict
from datetime import date
from itertools import combinations
import gzip
import json
from math import fsum, log, isclose
from pathlib import Path
import sys

from .independent import PRIOR
from .lab_bridge import LAB, POOL
from .board import export
from .freeze import (FORM, ANALOG, POLICY, MARKETS, CLOCK, compare, identity, live, soccer_quote,
                     now, read, require, source)

SEATS = (FORM, ANALOG, 'incumbent', 'market')


def events(root, day):
    meta = read(root/'sources.json')
    require(meta['day']==day, 'wrong capture date')
    for src in meta['sources']:
        if src['status']!='ok':
            continue
        lg = src['league']
        require(lg in live.SLUGS and src['date'].isdigit() and
                src['file']==f"raw/{lg}_{src['date']}.json.gz", 'invalid source')
        raw = gzip.decompress((root/src['file']).read_bytes())
        require(source.sha(raw)==src['sha256_raw'] and CLOCK(src['captured'])<=now(), 'source receipt')
        for event in json.loads(raw)['events']:
            yield src,event


def equivalent(a,b):
    """Pinned bytes are exact. Different NumPy reduction orders can differ by ULPs."""
    if type(a) is not type(b):
        return False
    if isinstance(a,dict):
        return a.keys()==b.keys() and all(equivalent(a[k],b[k]) for k in a)
    if isinstance(a,list):
        return len(a)==len(b) and all(equivalent(x,y) for x,y in zip(a,b))
    return isclose(a,b,abs_tol=1e-14,rel_tol=0) if type(a) is float else a==b


def verify(root, digest):
    raw = (root/'freeze.json').read_bytes()
    require(source.sha(raw)==digest, 'untrusted freeze')
    f = json.loads(raw)
    require(f['schema'] in ('council.shadow.v1','council.shadow.v2','council.shadow.v3') and f['run'] and f['revision'] and
            f['protocol']==source.sha(Path(__file__).with_name('protocol.md').read_bytes()), 'protocol')
    if f['schema']=='council.shadow.v3':
        require(f['lab_protocol']==source.sha(Path(__file__).with_name('lab.md').read_bytes()), 'lab protocol')
    if f['schema']!='council.shadow.v1':
        require(f['extension']==source.sha(Path(__file__).with_name('extension.md').read_bytes()), 'extension')
    raw = (root/'laws.json').read_bytes()
    require(source.sha(raw)==f['law_sha256'], 'law binding')
    laws = json.loads(raw)
    for obj in (laws,f):
        require(source.packed({k:obj[k] for k in POLICY})==source.packed(POLICY), 'policy')
    rows = {r['id']:r for r in laws['rows']}
    require(len(rows)==len(laws['rows']) and len({r['id'] for r in f['rows']})==len(f['rows'])
            and rows.keys()<={r['id'] for r in f['rows']}, 'duplicate or dropped row')
    day = date.fromisoformat(f['day'])
    frozen,issued = map(CLOCK,(f['frozen'],f['issued']))
    require(frozen<=issued<=now() and issued.astimezone(live.PT).date()==day, 'issue time')
    quotes = {}
    for src,event in events(root/'snapshot',f['day']):
        if str(event['id']) in rows:
            g = live.extract(event,src,day)
            if g and 'excluded' not in g:
                if g['league']=='MLS' and 'native.py' in laws['code']:
                    g['quote']=soccer_quote(g,event)
                quotes[(src['file'],g['id'])]=g
    for r in f['rows']:
        if 'cells' not in r:
            require(bool(r.get('hold')), 'silent hold')
            continue
        law = rows[r['id']]
        g = quotes[r['source'],r['id']]
        require(identity(law)==identity(r)==identity(g) and g['quote']==r['quote']
                and frozen<=CLOCK(g['captured'])<=issued<CLOCK(r['start']), 'identity or time')
        require(equivalent(compare(law,r['quote']),r['cells']), 'settlement drift')
    return f


def final(row, event, src):
    status = event['status']['type']
    if not status.get('completed') or status['state']!='post':
        return None
    allowed = {'STATUS_FINAL','STATUS_FULL_TIME'} if row['league']=='MLS' else {'STATUS_FINAL','STATUS_FINAL_OT'}
    if row['league']=='NHL':
        allowed.add('STATUS_FINAL_SO')
    if status['name'] not in allowed:
        return None
    c = event['competitions'][0]
    if row['league']=='MLS' and (event['status'].get('period')!=2 or
            status.get('shortDetail') not in ('FT','Full Time')):
        return None
    if len(c['competitors'])!=2 or c['neutralSite']!=row['neutral']:
        return None
    sides = {s['homeAway']:s for s in c['competitors']}
    if set(sides) != {'home','away'}:
        return None
    start = CLOCK(row['start'])
    if (str(event['id'])!=row['id'] or src['league']!=row['league'] or
            CLOCK(event['date'])!=start or CLOCK(src['captured'])<=start):
        return None
    if any(str(sides[s]['team']['id'])!=row[s[0]+'id'] for s in ('home','away')):
        return None
    scores = [str(sides[s]['score']) for s in ('home','away')]
    if not all(v.isdecimal() and int(v)<1000 for v in scores):
        return None
    h,a = map(int,scores)
    if h==a and row['league'] not in ('NFL','MLS'):
        return None
    return h,a


def outcomes(f, root):
    candidates = defaultdict(set)
    rows = {(r['league'],r['id']):r for r in f['rows'] if 'cells' in r}
    for src,event in events(root,f['day']):
        if not isinstance(event,dict) or 'id' not in event:
            continue
        key = (src['league'],str(event['id']))
        if key in rows:
            try:
                result = final(rows[key],event,src)
            except (KeyError,TypeError,ValueError,IndexError):
                result = None
            if result is not None:
                candidates[key].add(result)
    return {k:next(iter(v)) for k,v in candidates.items() if len(v)==1}


def selection(p):
    best = [i for i,x in enumerate(p) if isclose(x,max(p),abs_tol=1e-12,rel_tol=0)]
    return best[0] if len(best)==1 else None


def direction(a,b,a_population):
    pairs = [(v[a],v[b]) for v in a_population if a in v and b in v]
    decisions = [(selection(x),selection(y)) for x,y in pairs]
    clear = [x==y for x,y in decisions if x is not None and y is not None]
    rate = sum(clear)/len(clear) if clear else None
    return dict(comparable=len(pairs),ties=len(pairs)-len(clear),decisive=len(clear),
        disagreements=len(clear)-sum(clear),agreement=rate,flag_over_90=rate is not None and rate>.9,
        mean_probability_distance=fsum(fsum(abs(u-v) for u,v in zip(x,y,strict=True))/2
                                        for x,y in pairs)/len(pairs) if pairs else None)


def score(p,y):
    require(len(p) in (2,3) and 0<=y<len(p) and isclose(fsum(p),1) and
            all(0<=x<=1 for x in p), 'invalid prediction')
    return fsum((x-int(i==y))**2 for i,x in enumerate(p))/2, -log(p[y]) if p[y] else None


def paired(group,names):
    kept = [(v,y) for v,y in group if set(names)<=v.keys()]
    valid = [(v,y) for v,y in kept if type(y) is int]
    scores = {}
    for seat in names:
        vals = [score(v[seat],y) for v,y in valid]
        if vals:
            scores[seat] = dict(brier=fsum(x for x,_ in vals)/len(vals),
                log_loss='Infinity' if any(z is None for _,z in vals) else fsum(z for _,z in vals)/len(vals))
    return dict(frozen=len(kept),pending=sum(y=='pending' for _,y in kept),
                pushes=sum(y=='push' for _,y in kept),graded=len(valid),scores=scores)


def describe(group):
    seats = SEATS+tuple(a for a in (PRIOR, LAB, POOL, 'reference') if any(a in v for v,_ in group))
    pairs = list(combinations(seats,2))
    return dict(agreement={a+' vs '+b:direction(a,b,[v for v,_ in group]) for a,b in pairs},
        comparisons={'+'.join(names):paired(group,names) for names in
                     [*pairs,SEATS,SEATS+(PRIOR,),SEATS+(PRIOR,LAB),
                      (FORM,ANALOG,'market'),(LAB,'incumbent','market'),(POOL,'incumbent','market')]})


def report(f, results):
    groups = defaultdict(list)
    ledger = []
    for r in f['rows']:
        for market in MARKETS:
            c = r.get('cells',{}).get(market,{})
            v = {name:arm['p'] for name,arm in c.get('arms',{}).items() if name in SEATS+(PRIOR,LAB,POOL,'reference')}
            if c.get('market'):
                v['market']=c['market']
            final_pair=results.get((r['league'],r['id']))
            y='pending'
            if r.get('hold') or c.get('hold'):
                y='held'
            elif final_pair is not None:
                h,a = final_pair
                d = h+a-c['line'] if market=='OU' else h-a+(c['line'] or 0)
                y = 0 if d>0 else 1 if d<0 else 2 if market=='ML' and r['league']=='MLS' else 'push'
            ledger.append(dict(id=r['id'],league=r['league'],market=market,line=c.get('line'),
                outcome=y,score=final_pair,available=list(v),hold=r.get('hold',c.get('hold')),
                issues=r.get('issues',[])))
            if v:
                for lg in ('ALL',r['league']):
                    groups[lg,market].append((v,y))
    return dict(cohort=f['schema'],prior_sample=f.get('prior_sample'),revision=f.get('revision'),day=f['day'],run=f['run'],coverage=f['summary'],ledger=ledger,clv=None,
                cells={lg+'/'+m:describe(g) for (lg,m),g in groups.items()},**POLICY)


def run(root,digest,out,capture=False):
    f = verify(root,digest)
    out.mkdir(parents=True,exist_ok=False)
    receipts = None
    scores = {}
    if capture:
        live.capture(f['day'],out/'finals')
        scores = outcomes(f,out/'finals')
        receipts = source.sha((out/'finals'/'sources.json').read_bytes())
    result = report(f,scores)
    result.update(freeze_sha256=digest,results_sha256=receipts,created=now().isoformat())
    source.record(out/'report.json',result)
    from .market import market_readback
    source.record(out/'market-readback.json',market_readback(result))
    export(f,out/'comparison.csv')
    for k,v in sorted(result['cells'].items()):
        print(k, v['agreement'][FORM+' vs '+ANALOG], v['comparisons']['+'.join(SEATS)])
    print('REPORT_SHA256',source.sha((out/'report.json').read_bytes()))


if __name__=='__main__':
    _,folder,pin,dest,*flags=sys.argv
    require(flags in ([],['--capture-finals']), 'invalid option')
    run(Path(folder),pin,Path(dest),bool(flags))
