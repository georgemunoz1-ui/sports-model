"""Unpromoted bowl experiment. No card writer, credential, selection or execution path."""
import math
import numpy as np

from scripts.cfb_event_pins import admit, clock, digest, identity

MODEL = 'cfb.bowl.conditional_score.v1.offline'
N = 150000
# Experimental fit floor, never an approval threshold.
MIN_TRAIN = 30
TRACKS = ('ML', 'ATS', 'TOTAL')


def check(value, reason):
    if not value:
        raise ValueError(reason)


def number(x):
    return type(x) in (float, int) and math.isfinite(x)


def evidence(packet, receipts, limit):
    """Receipts are pre-vetted externally. A caller-provided mapping has no certification authority."""
    record = packet['record']
    key = digest(record)
    check(receipts.get(key) == packet['source'] and isinstance(packet['source'], str)
          and packet['source'].strip(), 'unbound evidence')
    check(clock(record['observed']) <= clock(record['captured']) <= limit, 'late evidence')
    return record


def features(packet, receipts):
    cutoff = clock(packet['cutoff'])
    r = evidence(packet, receipts, cutoff)
    check(set(r)=={'event','observed','captured','phase','bowl','teams'}
          and set(r['event'])=={'league','id','start','hid','aid','neutral'}, 'unexpected feature fields')
    g = identity(r['event'])
    check(g['league']=='FBS' and g['neutral'] and cutoff < clock(g['start'])
          and r['phase']=='POSTSEASON' and r['bowl'] is True, 'unsupported bowl')
    check(set(r['teams']) == {g['hid'],g['aid']}, 'wrong teams')
    home,away = (r['teams'][g[k]] for k in ('hid','aid'))
    for t in (home,away):
        check(set(t)=={'optouts_verified','portal_verified','qb_verified','points_for','points_allowed',
                       'offense_absent_share','defense_absent_share','starting_qb_absent'}, 'unknown personnel feature')
        check(t['optouts_verified'] is True and t['portal_verified'] is True
              and t['qb_verified'] is True, 'personnel evidence missing')
        for k in ('points_for','points_allowed'):
            check(number(t[k]) and 0 <= t[k] <= 100, 'bad prior')
        for k in ('offense_absent_share','defense_absent_share'):
            check(number(t[k]) and 0 <= t[k] <= 1, 'bad unavailable snap share')
        check(type(t['starting_qb_absent']) is bool, 'QB unresolved')

    def side(t, opponent):
        return [1., t['points_for']/30, opponent['points_allowed']/30,
                t['offense_absent_share'], opponent['defense_absent_share'],
                float(t['starting_qb_absent'])]
    return g, np.array([side(home,away), side(away,home)])


def final(packet, event, receipts):
    r = evidence(packet, receipts, clock(packet['record']['captured']))
    check(identity(r['event'])==event and r['status']=='FINAL_INCLUDING_OT'
          and clock(r['observed']) > clock(event['start']), 'invalid final')
    y = [r['home'],r['away']]
    check(all(type(v) is int and 0 <= v <= 999 for v in y) and y[0]!=y[1], 'invalid score')
    return np.array(y)


def simulate(registry, target, training, receipts, marker=None):
    """Fit only earlier completed bowls, with each row's own pregame feature snapshot."""
    game,x = features(target, receipts)
    cutoff = clock(target['cutoff'])
    train = {}
    for before, after in training:
        # Availability at the decision cutoff, not just the played date.
        if clock(after['record']['captured']) >= cutoff:
            continue
        other,z = features(before, receipts)
        check(other['id'] != game['id'] and other['id'] not in train, 'duplicate or self')
        y = final(after,other,receipts)
        train[other['id']] = (z,y,digest([other,z.tolist(),y.tolist()]))
    check(len(train) >= MIN_TRAIN, 'insufficient prior bowls')
    rows = [train[k] for k in sorted(train)]
    X = np.vstack([r[0] for r in rows])
    Y = np.concatenate([r[1] for r in rows])
    check(np.ptp(X[:,3:],axis=0).min()>0, 'unidentified personnel effects')
    beta = np.linalg.solve(X.T@X + np.diag([0,1,1,1,1,1]), X.T@Y)
    mu = x@beta
    check(np.isfinite(mu).all() and min(mu)>0, 'invalid scoring center')
    # Smoothed paired residuals, preserving within-game dependence. Final scores
    # condition on a decisive outcome. No regulation/OT split or key-number claim.
    residual = (Y-X@beta).reshape(-1,2)
    cov = np.cov(residual.T)
    check(np.linalg.eigvalsh(cov).min()>0, 'degenerate residuals')
    history = dict(train=[r[2] for r in rows],target=digest([game,x.tolist()]),
                   beta=beta.tolist(),cov=cov.tolist(),model=MODEL)
    seed = int(digest([game,history,N])[:16],16)
    rng = np.random.default_rng(seed)
    pairs = rng.multivariate_normal(mu,cov,size=2*N).round().astype('int64')
    pairs = pairs[(pairs.min(axis=1)>=0)&(pairs[:,0]!=pairs[:,1])][:N]
    check(len(pairs)==N, 'insufficient valid final scores')
    pin = admit(registry,game,target['cutoff'],MODEL,history,*pairs.T,marker)
    return dict(pin=pin,seed=seed,training=len(train),history=history,cutoff=target['cutoff'],
                source_sha256=digest(target['record']),
                diagnostic_only=True,action_authority=False,official_units=0),pairs


def fair(prices):
    check(isinstance(prices,list) and len(prices)==2
          and all(number(v) and v>1 for v in prices), 'two decimal prices required')
    return prices[1]/sum(prices)


def crps(values, result, ladder):
    # A single two-way price cannot identify a distribution. Require a complete
    # integer-score CDF (at k+0.5 the first price is for > k).
    if not ladder:
        return None
    low,high = ladder['support']
    check(type(low) is int and type(high) is int and 0<high-low<=2000
          and ladder['complete'] is True, 'invalid market support')
    prices = ladder['greater_first']
    check(len(prices)==high-low, 'incomplete closing ladder')
    cdf = np.array([1-fair(p) for p in prices])
    check(np.all(np.diff(cdf)>=-1e-12), 'incoherent closing CDF')
    grid = np.arange(min(low,result,int(values.min())),max(high,result,int(values.max())))
    actual = (grid>=result).astype(float)
    forecast = np.searchsorted(np.sort(values),grid,side='right') / len(values)
    market = np.interp(grid,np.arange(low,high),cdf,left=0,right=1)
    return [float(np.sum((f-actual)**2)) for f in (forecast,market)]


def walk_forward(registry, cases, receipts, markers=None):
    """Single frozen snapshot per event. No price or result inputs in the feature fit."""
    events,history,results,blocked = set(),[],[],[]
    for target,outcome,closing in sorted(cases,key=lambda c:clock(c[0]['cutoff'])):
        game,_ = features(target,receipts)
        key = game['id']
        check(key not in events,'repeated evaluation event')
        events.add(key)
        y = final(outcome,game,receipts)
        eligible = [row for row in history if clock(row[1]['record']['captured']) < clock(target['cutoff'])]
        history.append((target,outcome))
        if len(eligible)<MIN_TRAIN:
            blocked.append([key,'warmup'])
            continue
        receipt,pairs = simulate(registry,target,eligible,receipts,(markers or {}).get(key))
        if closing is None:
            blocked.append([key,'missing close'])
            continue
        q = evidence(closing,receipts,clock(game['start']))
        check(q['type']=='CLOSE' and identity(q['event'])==game and q['scope']=='FULL_GAME_INCLUDING_OT'
              and clock(target['cutoff']) <= clock(q['observed'])
              and clock(q['captured']) < clock(game['start']), 'invalid close')
        for market in TRACKS:
            if market not in q:
                blocked.append([key,market+' missing'])
                continue
            row = q[market]
            line = row['line']  # home handicap or total
            check(number(line) and line*2%1==0 and (market!='ML' or line==0)
                  and (market!='TOTAL' or line>0), 'invalid threshold')
            total = market=='TOTAL'
            check(row['side']==('over' if total else 'home'), 'wrong side')
            values = pairs.sum(axis=1) if total else pairs[:,0]-pairs[:,1]
            realized = int(y.sum() if total else y[0]-y[1])
            k = line if total else -line
            no_vig = fair(row['decimal'])
            score = None if market=='ML' else crps(values,realized,row.get('ladder'))
            check(np.any(values!=k),'all pushes')
            p = float(np.mean(values[values!=k]>k))
            brier = None if realized==k else [(v-int(realized>k))**2 for v in (p,no_vig)]
            results.append(dict(event=key,market=market,line=line,p=p,fair=no_vig,push=realized==k,
                                brier=brier,crps=score,pin=receipt['pin'],close=digest(q),
                                result=digest(outcome['record'])))
    metrics = {}
    for m in TRACKS:
        for name in (['brier'] if m=='ML' else ['brier','crps']):
            scores = [r[name] for r in results if r['market']==m and r[name] is not None]
            metrics[m+'_'+name] = dict(n=len(scores),mean_pair=np.mean(scores,axis=0).tolist() if scores else None)
    complete = bool(results) and not any(b[1]!='warmup' for b in blocked) and all(
        r['market']=='ML' or r['crps'] is not None for r in results)
    better = complete and all(v['n'] and v['mean_pair'][0]<v['mean_pair'][1] for v in metrics.values())
    return dict(metrics=metrics,rows=results,excluded=blocked,paired_screen_only=bool(better),
                approved=False,publication_eligible=False,action_authority=False,market_overlay=False,
                official_units=0,decision='RED/HOLD')


def main():
    import argparse
    import json
    from pathlib import Path
    from scripts.cfb_event_pins import initialize
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registry', type=Path, required=True)
    parser.add_argument('--initialize',action='store_true')
    parser.add_argument('--cases',type=Path)
    parser.add_argument('--receipts',type=Path)
    parser.add_argument('--cutovers',type=Path)
    parser.add_argument('--output',type=Path)
    args = parser.parse_args()
    if args.initialize:
        if args.cases or args.receipts or args.output or args.cutovers:
            parser.error('Initialize the durable registry separately')
        return initialize(args.registry)
    if not (args.cases and args.receipts and args.output and args.registry.is_file()):
        parser.error('Supply existing registry, cases, receipts and a new report path')
    if args.output.exists():
        raise FileExistsError(args.output)
    def read(path):
        return json.loads(path.read_bytes())
    report = walk_forward(args.registry,read(args.cases),read(args.receipts),
                          read(args.cutovers) if args.cutovers else {})
    payload = json.dumps(report,sort_keys=True,allow_nan=False,indent=2)
    with args.output.open('x') as f:
        f.write(payload)


if __name__ == '__main__':
    main()
