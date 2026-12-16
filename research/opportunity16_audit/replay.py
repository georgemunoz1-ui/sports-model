"""Dec 16 historical audit. Hosted only, no acquisition, no selections or registration."""
import csv
import gzip
import hashlib
import json
import math
import os
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def same(a, b, msg):
    x, y = float(a), float(b)
    require(math.isfinite(x) and math.isfinite(y) and abs(x-y) <= 1.e-10, msg)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def vector_hash(x):
    return digest(np.ascontiguousarray(x, dtype='<i4').tobytes())


def support(x, line, *, signed=False, smooth=False):
    """Count an integer half-line law. Signed histograms use index + min."""
    x = np.asarray(x)
    require(x.ndim == 1 and x.size and x.dtype.kind in 'iu', 'invalid support vector')
    require(not isinstance(line, (bool, np.bool_)) and math.isfinite(float(line))
            and float(line) % 1 == .5, 'requires half-line')
    line = float(line)
    lo, hi, n = int(x.min()), int(x.max()), int(x.size)
    require(-(2**31) <= lo <= hi < 2**31 and (signed or lo >= 0), 'support domain')
    require(hi-lo < 1000000, 'invalid histogram domain')
    h = np.bincount(x.astype(np.int64) - lo)
    over, under = int((x > line).sum()), int((x < line).sum())
    require(over+under == n == int(h.sum()), 'support mass')
    raw = over/n
    prob = (over+.5)/(n+1) if smooth else raw
    mean, sd = float(x.mean()), float(x.std(ddof=0))
    q10, q50, q90 = map(int, np.quantile(x, [.1, .5, .9], method='inverted_cdf'))
    z = NormalDist().inv_cdf(raw) if 0 < raw < 1 else None
    equiv = (mean-line)/z if z and z*(mean-line) > 0 else None
    distinct = int(np.count_nonzero(h))
    flags = []
    if distinct == 1:
        flags.append('CONSTANT')
    if not min(over, under):
        flags.append('ONE_SIDED')
    if len(h) > distinct:
        flags.append('INTERIOR_GAPS')
    return (dict(line=line, n=n, mean=mean, sd=sd, min=lo, max=hi, distinct=distinct,
                 gaps=len(h)-distinct, over_n=over, under_n=under, push_n=0, p_over=prob,
                 raw_over=raw, q10=q10, q50=q50, q90=q90, max_atom=int(h.max())/n,
                 normal_equiv=equiv, hash=vector_hash(x), flags='|'.join(flags),
                 smoothing='Jeffreys' if smooth else 'none'),
            dict(min=lo, counts=h.tolist()))


def _read(p):
    with p.open(newline='', encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def _pinned(module, root, manifest, key='code_sha256'):
    obj = json.loads((root / manifest).read_bytes())
    require(digest(Path(module.__file__).read_bytes()) == obj[key], module.__name__+' code mismatch')
    return obj


def _rows(path):
    d = {}
    for r in _read(path):
        key = (r['event'], r['player_id'], r['market'])
        require(key not in d and all(key), 'duplicate historical identity')
        d[key] = r
    return d


def _validate_draws(row, s, name, prefix=''):
    for col in ('mean', 'over', 'q10', 'q50', 'q90', 'under', 'push', 'draws'):
        if col in row:
            v = {'over':s['p_over'], 'draws':s['n'], 'under':s['under_n']/s['n'],
                 'push':0}.get(col, s.get(col))
            same(row[col], v, name+' '+prefix+col)


def _joint(matrix):
    require(matrix.ndim == 2 and matrix.shape[1] == 8 and matrix.dtype.kind in 'iu'
            and np.all(matrix >= 0), 'NBA joint support')
    p, r, a, t, pra, pr, pa, ra = matrix.T
    require(np.all((p >= 3*t) & (p+r+a == pra) & (p+r == pr)
                   & (p+a == pa) & (r+a == ra)), 'NBA composite law')


def _nba(root, emit):
    import nba_props as base
    import rotation
    _pinned(base, root, 'nba_manifest.json')
    _pinned(rotation, root, 'rotation_manifest.json', 'code')
    prior = _rows(root/'folds.csv')
    adjusted = _rows(root/'rotation_folds.csv')
    require(prior.keys() == adjusted.keys() and len(prior) == 7176, 'NBA fold census')
    boxes = defaultdict(dict)
    starts = {}
    for r in _read(root/'history.csv'):
        k = r['team_id'], r['event']
        pid = r['player_id']
        require(pid not in boxes[k] and starts.setdefault(k, r['tip']) == r['tip'], 'NBA history')
        boxes[k][pid] = (r['name'], *[int(r[j]) for j in ('min','pts','reb','ast','threes')])

    groups = defaultdict(set)
    for (event,pid,_), r in prior.items():
        groups[r['team_id'],event].add(pid)
    for (tid,event), players in groups.items():
        gid = event.split(':')[-1]
        tip = base.dt(starts[tid,gid])
        prev = [g for _,g in sorted((base.dt(stamp),g) for (t,g),stamp in starts.items()
                                    if t == tid and base.dt(stamp)<tip)[-18:]]
        require(prev and base.dt(starts[tid,prev[-1]])+timedelta(hours=6)<tip, 'NBA chronology')
        hist = defaultdict(list)
        totals = []
        for g in prev:
            for pid, data in boxes[tid,g].items():
                hist[pid].append((g,*data))
            totals.append(sum(v[1] for v in boxes[tid,g].values()))
        pool = np.sum([h[2:] for rows in hist.values() for h in rows], axis=0)
        ids,sampled,reg,reserve,_ = rotation.rotation(hist,prev,tid,gid,{},set())
        require(np.all((reg >= 0) & (reg <= 48)) and np.all(reserve >= 0) and
                np.allclose(reg.sum(0)+reserve,240,rtol=0,atol=1e-8), 'NBA minute budget')
        ot = 1+25*np.maximum(0,np.rint((np.array(totals)-240)/25)).mean()/240
        for pid in sorted(players):
            i = ids.index(pid)
            h = hist[pid]
            hsh = digest(json.dumps([h,pool.tolist()]).encode())
            seed,lines,minutes,control,control_hash = base.simulate(tid,gid,pid,h,pool)
            active = reg[i] > 0
            require(active.any(), 'NBA empty conditional fold')
            trial = rotation.transform(control, reg[i]*ot/sampled[i], f'{tid}|{gid}|{pid}')[active]
            _joint(control)
            _joint(trial)
            actual = base.markets(np.array([boxes[tid,gid][pid][2:]]))[0]
            for j,market in enumerate(base.MARKETS):
                k = event,pid,market
                r, a = prior[k], adjusted[k]
                require(r['history_sha256'] == hsh and r['draw_sha256'] == control_hash
                        and r['history_events'] == '|'.join(v[0] for v in h)
                        and int(r['seed']) == seed and int(r['n_history']) == len(h)
                        and r['team_id'] == tid and r['team'] == a['team']
                        and base.dt(r['tip_utc']) == tip == base.dt(a['tip_utc'])
                        and not a['report_et'] and a['availability']=='Unlisted', 'NBA lineage '+str(k))
                same(r['minutes_mean'],minutes,'NBA minutes')
                same(a['baseline_min'],minutes,'NBA paired minutes')
                same(a['adjusted_reg_min'],reg[i,active].mean(),'NBA regulation minutes')
                for record in (r,a):
                    same(record['line'],lines[j],'NBA threshold')
                    same(record['observed'],actual[j],'NBA actual')
                for arm,vec,record in [('baseline',control[:,j],r),('adjusted',trial[:,j],a)]:
                    s = emit('NBA',k,arm,vec,lines[j],actual[j],control_hash if arm=='baseline' else '')
                    _validate_draws(record,s,str(k),arm)
                    same(a[arm],s['mean'],'NBA paired mean')
                    same(a['baseline_over' if arm=='baseline' else 'over'],s['p_over'],'NBA probability')
                    same(a[arm+'_ae'],s['abs_error'],'NBA absolute error')
                    same(a[arm+'_brier'],s['brier'],'NBA score')


def _nhl(root, emit):
    import nhl_props as base
    import ice
    manifest = _pinned(base, root, 'nhl_manifest.json')
    _pinned(ice, root, 'ice_receipt.json')
    parent = _rows(root/'backtest_details.csv')
    trial = _rows(root/'paired_details.csv')
    require(parent.keys()==trial.keys() and len(parent)==1032, 'NHL fold census')
    for team, games in manifest['windows'].items():
        history, workload, prev = [], [], None
        for gid in games:
            data = json.loads((root/'sources'/f'gamecenter_{gid}_boxscore.json').read_bytes())
            tip = base.start(data)
            require(data['id']==gid and (prev is None or prev < tip), 'NHL history')
            prev = tip
            actual = base.appearances(data,team)
            if len(history)>=12:
                for pred,control,_ in base.estimates(history,gid,team):
                    pid = pred['player_id']
                    k = pred['event'],str(pid),pred['market']
                    r, a = parent.pop(k), trial.pop(k)
                    require(team == r['team'] == a['team'] and pred['role']==r['role']
                            and int(r['n_history'])==pred['n_history'] and int(r['seed'])==pred['seed']
                            and datetime.fromisoformat(r['start_utc'])==tip==datetime.fromisoformat(a['start_utc']),
                            'NHL fold metadata')
                    line = pred['line']
                    y = actual[pid][1] if pid in actual and actual[pid][0]==pred['role'] else None
                    status = 'scored' if y is not None else 'no matching role'
                    for row in (r,a):
                        require(row['status']==status and row['actual']==('' if y is None else str(y)), 'NHL status')
                        same(row['line'],line,'NHL line')
                    adjusted, meta = ice.simulate(r,workload,{})
                    for name in ('seed','draws','context_games'):
                        require(int(a[name]) == meta[name], 'NHL '+name)
                    for name in ('mean_toi','opportunity','rate'):
                        same(a[name],meta[name],'NHL '+name)
                    for name in ('known_out_ids','proxy_missing_ids'):
                        require(json.loads(a[name]) == meta[name], 'NHL '+name)
                    for arm,vec,record in [('baseline',control,r),('adjusted',adjusted,a)]:
                        s = emit('NHL',k,arm,vec,line,y,'')
                        _validate_draws(record,s,str(k),arm)
                        same(a[arm],s['mean'],'NHL paired mean')
                        same(a['baseline_over' if arm=='baseline' else 'over'],s['p_over'],'NHL probability')
                        if y is not None:
                            for metric,v in base.score(vec,y,line).items():
                                same(a[arm+'_'+metric],v,'NHL '+metric)
                        else:
                            require(not a[arm+'_brier'], 'NHL void has score')
            history.append(actual)
            workload.append(ice.club(data,team))
    require(not parent and not trial, 'unmatched NHL folds')


def _nfl(root, emit):
    import nfl_props as base
    import gridiron
    _pinned(base, root, 'manifest.json')
    _pinned(gridiron, root, 'availability_manifest.json')
    scores = pd.read_parquet(root/'availability_scores.parquet', engine='pyarrow')
    receipts = pd.read_parquet(root/'draw_receipts.parquet', engine='pyarrow').set_index(
        base.KEY,verify_integrity=True)
    groups = scores.groupby(base.KEY,sort=False)
    require(groups.ngroups==526 and len(scores)==1768, 'NFL paired census')
    for (game,pid),group in groups:
        rec = receipts.loc[(game,pid)]
        first = group.iloc[0]
        expected = base.STATS if first.prior_position=='RB' else base.STATS[2:]
        require(len(group)==len(expected) and set(group.market)==set(expected)
                and all(group[c].nunique()==1 for c in ('adjusted_digest','prior_position','carry_share',
                                                        'target_share','last_input','date')), 'NFL identity')
        require(rec.seed_hex==digest(f'{base.SEED}/{game}/{pid}'.encode())[:16]
                and max(rec.prior_ids)==first.last_input.date().isoformat()
                and first.last_input<first.date, 'NFL seed/chronology')
        # Zero tilt reproduces the frozen recent-role arm and the paired common uniforms.
        control = gridiron.simulate(rec, np.zeros(2))
        adjusted = gridiron.simulate(rec, np.array([first.carry_share,first.target_share]))
        require(vector_hash(control)==rec.recent_role and vector_hash(adjusted)==first.adjusted_digest,
                'NFL joint digest '+str((game,pid)))
        actual = group.set_index('market').actual.reindex(base.STATS).to_numpy(float)
        for arm,draws in [('baseline',control),('adjusted',adjusted)]:
            require(draws.shape==(base.N,len(base.STATS)), 'NFL vector shape')
            stats = dict(zip(['p',*base.SCORES],base.score(draws,actual),strict=True))
            hsh = vector_hash(draws)
            for row in group.itertuples(index=False):
                j = base.STATS.index(row.market)
                same(row.threshold, base.CUTS[j], 'NFL threshold')
                s = emit('NFL',(game,pid,row.market),arm,draws[:,j],row.threshold,row.actual,hsh)
                same(s['p_over'],getattr(row,arm+'_p'),'NFL smoothing')
                for metric,v in stats.items():
                    same(getattr(row,arm+'_'+metric),v[j],'NFL '+metric)


def run(stage: Path, out: Path):
    require(os.getenv('GITHUB_ACTIONS')=='true', 'historical support replay is hosted only')
    require(np.__version__=='2.3.5' and pd.__version__=='2.2.3', 'unexpected replay runtime')
    scored, excluded, histograms = [], [], {}
    def emit(league,key,arm,x,line,y,joint_hash):
        event,pid,market = key
        ident = '/'.join([league,event,pid,market,arm])
        require(ident not in histograms,'duplicate support '+ident)
        s,h = support(x,line,signed=league=='NFL' and market.endswith('_yards'),smooth=league=='NFL')
        histograms[ident] = h
        s.update(actual=None,abs_error=None,brier=None)
        if y is not None:
            require(math.isfinite(float(y)) and float(y).is_integer() and y!=line, 'invalid outcome')
            s.update(actual=int(y),abs_error=abs(s['mean']-y),brier=(s['p_over']-int(y>line))**2)
        row = dict(league=league,event=event,player_id=pid,market=market,arm=arm,**s,
                   reference_joint_hash=joint_hash,verified_by='joint_digest_and_outputs' if joint_hash
                   else 'archived_outputs_only',status='HOLD',disposition='scored' if y is not None
                   else 'no matching role')
        (scored if y is not None else excluded).append(row)
        return s
    for league,func in [('nba',_nba),('nhl',_nhl),('nfl',_nfl)]:
        func(stage/('player-'+league),emit)
    cnt = Counter((r['league'],r['arm']) for r in scored)
    require(cnt=={(lg,arm):n for lg,n in [('NBA',7176),('NHL',845),('NFL',1768)]
                  for arm in ('baseline','adjusted')} and len(excluded)==374,'historical support coverage')
    for name,rows in [('historical_support.csv',scored),('historical_unscored.csv',excluded)]:
        with (out/name).open('x',newline='',encoding='utf-8') as f:
            writer = csv.DictWriter(f,fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    raw = json.dumps(histograms,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    with (out/'historical_histograms.json.gz').open('xb') as f:
        f.write(gzip.compress(raw,compresslevel=6,mtime=0))
    return dict(pairs=len(scored)//2,rows=len(scored),unscored_pairs=len(excluded)//2,
                scored_draw_values=sum(r['n'] for r in scored),histograms=len(histograms),
                histograms_sha256=digest(raw),digest_bound_rows=sum(bool(r['reference_joint_hash']) for r in scored),
                flag_counts=dict(Counter(v for r in scored for v in r['flags'].split('|') if v)),
                by_arm={lg+'_'+arm:v for (lg,arm),v in cnt.items()},status='HOLD')
