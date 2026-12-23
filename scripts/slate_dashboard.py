"""Read-only sports research. Every display derives from retained paired scores."""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from .slate_sources import capture
from . import slate_panels
from .slate_draws import generate
from .cfb_event_pins import LEAGUES as COLLEGE, HOLD as CFB_HOLD
from .slate_native import native
from .slate_safety import flags
from .slate_context import reasons, context

HERE = Path(__file__).parent


def read(p, default=None):
    return json.loads(p.read_bytes()) if p.is_file() else default


def encode(x):
    return json.dumps(x, allow_nan=False, separators=(',', ':'))


def utc():
    return datetime.now(timezone.utc).isoformat()


def implied(x):
    if x is None or abs(x) < 100:
        return None
    return 100/(100+x) if x > 0 else -x/(100-x)


def contract(w, p, l, odds, other):
    a, b = implied(odds), implied(other)
    c = w/(w+l) if w+l else None
    r = dict(win=w, push=p, loss=l, odds=odds, conditional=c, offered=a,
             fair=a/(a+b) if a and b else None, edge_pp=None, roi=None, sd=None)
    if a and c is not None:
        profit = 1/a-1
        roi = profit*w-l
        r.update(edge_pp=(c-a)*100, roi=roi, sd=max(0, w*profit**2+l-roi**2)**.5)
    return r


def analytics(home, away, q, weights=None, soccer=False):
    h, a = (np.asarray(x, dtype=float) for x in (home, away))
    k = np.ones_like(h) if weights is None else np.asarray(weights, dtype=float)
    if not (h.shape == a.shape == k.shape and h.ndim == 1 and h.size and k.min()>0
            and all(np.isfinite(x).all() and x.min()>=0 and (x==np.floor(x)).all() for x in (h,a,k))):
        raise ValueError('invalid paired outcomes or counts')
    n = int(k.sum())
    t, m = h+a, h-a

    def distribution(x):
        lo = int(x.min())
        counts = np.bincount(x.astype(int)-lo, weights=k)
        return np.arange(lo, lo+len(counts)), counts

    def zone(d):
        x, c = d
        return x[np.searchsorted(c.cumsum(),n*np.array([.1,.5,.9]))].tolist()

    def settle(d, threshold):
        x,c = d
        return [float(c[op(x,threshold)].sum()/n) for op in (np.greater,np.equal,np.less)]

    dt, dm = distribution(t), distribution(m)
    tz, mz = zone(dt), zone(dm)
    total = q.get('total', tz[1]+.5)
    line = q.get('home_line', -mz[1]+.5)
    if any((x*2)%1 for x in (line,total)):
        raise ValueError('split lines unsupported')
    sweep = {key:[[v, *settle(d,sign*v)] for v in (base+i*.5 for i in range(-8,9))]
             for key,d,base,sign in [('ATS',dm,line,-1),('OU',dt,total,1)]}
    markets = {}
    for key, probs, one, two in [('ML',settle(dm,0),'home_ml','away_ml'),
                                 ('ATS',sweep['ATS'][8][1:],'home_ats','away_ats'),
                                 ('OU',sweep['OU'][8][1:],'over','under')]:
        w,p,l = probs
        if soccer and key=='ML':
            markets[key] = [contract(v,0,1-v,None,None) for v in (w,l,p)]
        else:
            markets[key] = [contract(w,p,l,q.get(one),q.get(two)),contract(l,p,w,q.get(two),q.get(one))]
    bins = [np.arange(x.min()-.5,x.max()+1.5,max(1,int(np.ceil(np.ptp(x)/36)))) for x in (m,t)]
    for i,x in enumerate((m,t)):
        if bins[i][-1] <= x.max():
            bins[i] = np.append(bins[i],bins[i][-1]+bins[i][1]-bins[i][0])
    grid,y,x = np.histogram2d(m,t,bins=bins,weights=k)
    if grid.sum()!=n:
        raise ValueError('heatmap lost mass')
    return dict(n=n,home_mean=float(np.average(h,weights=k)),away_mean=float(np.average(a,weights=k)),
                total_zone=tz,margin_zone=mz,line=line,total=total,markets=markets,sweep=sweep,
                one_goal=float(k[abs(m)==1].sum()/n),grid=grid.astype(int).tolist(),
                x=[x[0],x[-1]],y=[y[0],y[-1]])


def build(day, root, games, fallback, verified, prior=None):
    previous = read(prior/'card.json',{}) if prior else {}
    if previous and (previous.get('day')!=day or previous.get('run')!=os.getenv('GITHUB_RUN_ID','local')
                     or previous.get('revision')!=os.getenv('GITHUB_SHA','local')):
        previous = {}
    old = {g['id']:g for g in previous.get('games',[]) if 'markets' in g}
    extra = read(root/'native-ml.json',{})
    holds = read(root/'hold-reasons.json',{})
    rows = []
    visuals = {}
    for game in games:
        g = game.copy()
        rows.append(g)
        key = g['id']
        q = g['quote']
        start = datetime.fromisoformat(g['start'].replace('Z','+00:00'))
        g['pt'] = start.astimezone(ZoneInfo('America/Los_Angeles')).strftime('%I:%M %p')
        g['issues'] = []
        if g['league'] in COLLEGE:
            if key in fallback or key in verified:
                raise ValueError('CFB_PAIR_IMPORT_NOT_AUTHORIZED')
            g['issues'].append(CFB_HOLD)
            g['context'] = context(g,holds)
            g['disposition'] = 'CFB_OFFLINE_ONLY'
            continue
        for label, data in [('Native pairs',verified),('History simulation',fallback)]:
            if key not in data:
                continue
            try:
                meta = dict(data[key])
                path = root/meta['draws']
                sha = hashlib.sha256(path.read_bytes()).hexdigest()
                if sha != meta.get('sha256',sha):
                    raise ValueError('score hash mismatch')
                with np.load(path,allow_pickle=False) as z:
                    h,a = z['home'],z['away']
                calc = analytics(h,a,q,soccer=g['league']=='MLS')
                if meta.get('n',calc['n']) != calc['n']:
                    raise ValueError('wrong sample size')
                packed = slate_panels.bundle(h, a, calc['line'], calc['total'])
                if meta.get('pooled'):
                    meta['pooled'] = True
                meta.update(sha256=sha,total_mean=calc['home_mean']+calc['away_mean'],
                            margin_mean=calc['home_mean']-calc['away_mean'])
                prior_game = old.get(key)
                if prior_game and all(prior_game.get(f)==g.get(f) for f in ['league','start','hid','aid','neutral']):
                    meta['prior_total'] = prior_game['meta']['total_mean']
                    v = prior_game['total']
                    totals = h.astype(float)+a
                    g['refresh'] = [v,prior_game['markets']['OU'][0]['win'],float(np.mean(totals>v)),
                                    calc['markets']['OU'][0]['win'],'total' in prior_game['quote'],prior_game['kind']]
                if key in extra:
                    meta.update(extra[key])
                p = calc['markets']['OU'][0]['conditional']
                g.update(calc,kind=label,meta=meta,flags=flags(g,meta,None if p is None else max(p,1-p)))
                visuals[key] = packed
                break
            except Exception as e:
                g['issues'].append(label+' '+str(e))
        g['context'] = context(g,holds)
        if g['league']=='CBB' and 'REVERSED_NEUTRAL' in g['context']:
            g['issues'].append('Neutral orientation requires verification')
        if 'markets' not in g:
            g['issues'].append('No usable pair file. See paired/errors.json and native-log.json.')
    built = utc()
    for g in rows:
        g['archive'] = datetime.fromisoformat(g['start'].replace('Z','+00:00')) <= datetime.fromisoformat(built)
    card = dict(day=day,built=built,games=rows,run=os.getenv('GITHUB_RUN_ID','local'),
                run_attempt=os.getenv('GITHUB_RUN_ATTEMPT'), trigger=os.getenv('GITHUB_EVENT_NAME'),
                revision=os.getenv('GITHUB_SHA','local'),feeds=read(root/'sources.json',{}).get('complete_sources',False),
                calibration=read(HERE.parent/'reliability.json',{}),authority=False)
    removed = sorted(set(old) - {g['id'] for g in rows})
    card['prior_only'] = [dict(id=k,home=old[k]['home'],away=old[k]['away'],start=old[k]['start'])
                          for k in removed]
    views = slate_panels.bind(card, previous)
    for view in views:
        if view['id'] in visuals:
            view['visual'] = visuals[view['id']]
    payload = encode(card)
    (root/'card.json').write_text(payload)
    template = (HERE/'slate_view.html').read_text().replace('/*RELIABILITY*/',(HERE/'reliability.js').read_text())
    head, tail = template.split('<!--MATCHLAB-->')
    page = head + slate_panels.embed(views, day, linked=True) + tail.replace(
        '/*CARD*/',payload.replace('<',r'\u003c'))
    (root/'card.html').write_text(page)
    (root/'visual-manifest.json').write_text(encode(slate_panels.manifest(card, views, page)))
    records = []
    for g in rows:
        for market, sides in g.get('markets',{}).items():
            for i, side in enumerate(sides):
                name = (['Over','Under'] if market=='OU' else [g['home'],g['away'],'Draw'])[i]
                line = dict(ML='',ATS=g['line']*(-1 if i else 1),OU=g['total'])[market]
                quoted = dict(ML=side['odds'] is not None,ATS='home_line' in g['quote'],OU='total' in g['quote'])[market]
                records.append(dict(day=day,event=g['id'],league=g['league'],away=g['away'],home=g['home'],
                          start=g['start'],archive=g['archive'],model=g['meta']['model'],created=g['meta']['created'],
                          draws=g['n'],away_mean=g['away_mean'],home_mean=g['home_mean'],market=market,
                          side=name,line=line,quoted=quoted,book=g['quote'].get('book') if quoted else '',
                          capture=g['quote'].get('captured') if quoted else '',**side,
                          native_status=g['context'],flags=' | '.join(g['flags']),decision='NO_PICK'))
    with (root/'markets.csv').open('w',newline='') as f:
        if records:
            w = csv.DictWriter(f,fieldnames=records[0])
            w.writeheader()
            w.writerows(records)
    summary = dict(prior_only=len(removed),games=len(rows),paired=sum('markets' in g for g in rows),native=sum(g.get('kind')=='Native pairs' for g in rows),
                   sides=len(records),priced=sum(r['odds'] is not None for r in records),
                   sources=card['feeds'],archive=sum(g['archive'] for g in rows))
    print(summary)
    (root/'coverage.json').write_text(encode(summary))
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--day',required=True)
    for k in ('output','prior','stages'):
        parser.add_argument('--'+k,type=Path,required=k=='output')
    args = parser.parse_args()
    root = args.output
    started = utc()
    games = capture(args.day,root)
    from . import source_workflow as sw
    schedules = root/'schedule-scan'
    from concurrent.futures import ThreadPoolExecutor
    board_roots = {sample:root/('book-scan-'+sample) for sample in sw.board_dates(args.day,games)}
    # Start the independent book collector immediately. Its pages never enter the model.
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = [pool.submit(sw.acquire_boards, sample, path) for sample,path in board_roots.items()]
        sw.acquire_schedules(args.day,schedules)
        model_games, checks = sw.model_fixtures(games,args.day,schedules)
        sw.write(root/'source-fixtures.json',checks)
        for worker in pending:
            worker.result()
    fallback = generate(model_games,root)
    (root/'fallback.json').write_text(encode(fallback))
    verified = {}
    if args.stages:
        try:
            verified = native(games,root,args.stages)
        except Exception as e:
            (root/'import-failure.txt').write_text(str(e))
    if args.stages:
        (root/'hold-reasons.json').write_text(encode(reasons(args.stages,args.day)))
    sw.write(root/'source-native-pairs.json',verified)
    reports = sw.compare(args.day,root,games,fallback,verified,board_roots)
    sw.write(root/'book-comparisons.json',reports)
    if args.stages:
        sw.write(root/'native-book-comparisons.json',sw.native_comparisons(args.day,args.stages,board_roots))
    display = {k:v for r in reports.values() for k,v in r['display'].items()}
    for g in games:
        g['quote'] = display.get(g['id'],{})
    for key,rec in checks.items():
        if rec['status']=='BOUND' and key in fallback:
            rec.update(status='SIMULATED', draw_sha256=fallback[key]['sha256'],
                       model_id=fallback[key]['model'], created=fallback[key]['created'])
    sw.write(root/'source-model-use.json',checks)
    sw.write(root/'source-model-readback.json',sw.replay_models(args.day,root))
    summary = build(args.day,root,games,fallback,verified,args.prior)
    sw.write(root/'book-readback.json',sw.audit(args.day,root))
    from . import source_run_audit
    audit = source_run_audit.build(args.day,root,args.stages)
    sw.write(root/'source-run-audit.json',audit)
    if args.prior and args.stages:
        from . import source_early_markets
        sw.write(root/'early-native-comparisons.json',
                 source_early_markets.build(args.day,root,args.prior,args.stages,audit))
    from . import source_timing, source_absence_ledger, source_mls_secondary
    source_absence_ledger.write_ledger(args.day,root,audit,args.stages)
    source_timing.write_timing(args.day,root,audit,started)
    secondary = source_mls_secondary.acquire(args.day,root)
    if secondary['status'] != 'FAILED':
        if secondary != source_mls_secondary.verify(args.day,root):
            raise ValueError('MLS_SECONDARY_REPLAY')
    if args.prior:
        # Independent post-forecast export, included in the existing refresh archive.
        from . import source_keyfree_quotes
        try:
            source_keyfree_quotes.export(args.prior, root, root / 'keyfree-quotes')
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            sw.write(root / 'keyfree-hold.json', dict(status='HOLD', authority=False,
                     reason=type(exc).__name__, detail=str(exc)[:160]))
            print('::warning::Public quote replay held. See keyfree-hold.json')
    if summary['prior_only'] or not summary['sources'] or summary['games'] != summary['paired'] or summary['archive']:
        raise SystemExit('Partial coverage, retaining evidence')


if __name__ == '__main__':
    main()
