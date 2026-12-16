"""Held historical NFL challenger. Freeze donors before any evaluation fixture.

Only the availability tilt and a player's 6–12 previous appearances defined the
old support. Even infinitely many resamples could not reach an unseen outcome.
Add two effective observations of role-matched peer history on every forecast.
Keep the original joint vectors, thresholds, draw count and half-count scoring.
"""
from hashlib import sha256
from pathlib import Path
import json
import os

import numpy as np
import pandas as pd

PRIOR_STRENGTH = 2.
BANK_VINTAGE = '2023_01_'
MARKETS = ['carries', 'rushing_yards', 'targets', 'receptions', 'receiving_yards']
POSITIONS = {'RB', 'WR', 'TE'}


def require(value, msg):
    if not value:
        raise ValueError('NFL ' + msg)


def digest(raw):
    return sha256(raw).hexdigest()


def same(x, y, msg):
    require(np.isfinite(x) and np.isfinite(y) and abs(float(x)-float(y)) < 1e-10, msg)


def joint(x):
    v = np.asarray(x)
    require(v.ndim == 2 and v.shape[1] == 5 and len(v) > 0 and v.dtype.kind in 'iu'
            and v.min() >= -(2**31) and v.max() < 2**31
            and np.all(v[:, [0,2,3]] >= 0) and np.all(v[:, 3] <= v[:, 2]), 'invalid joint vector')
    # Signed yards and recorded lateral plays are kept exactly as archived.
    return np.ascontiguousarray(v, dtype='<i4')


def history(rec, cutoff):
    v = joint(np.stack(rec.vectors))
    days = list(rec.prior_ids)
    snaps = np.asarray(rec.shares, dtype=float)
    require(6 <= len(v) <= 12 and len(days) == len(v) == len(snaps)
            and days == sorted(set(days)) and days[-1] < cutoff
            and np.all((0 <= snaps) & (snaps <= 1)), 'prior history')
    return v, snaps, days


def make_bank(root, receipts):
    # Only metadata from Week 1 receipts. No target-game outcomes supply donors.
    cols = ['game_id','player_id','date','prior_position','last_input']
    meta = pd.read_parquet(root/'scores.parquet', columns=cols, engine='pyarrow')
    meta = meta.loc[meta.game_id.str.startswith(BANK_VINTAGE)].drop_duplicates()
    require(len(meta) == 252 and meta.player_id.is_unique, 'donor census')
    rows = []
    for r in meta.sort_values('player_id').itertuples(index=False):
        rec = receipts.loc[(r.game_id,r.player_id)]
        cutoff = r.date.date().isoformat()
        v,s,days = history(rec,cutoff)
        require(r.prior_position in POSITIONS and days[-1] == r.last_input.date().isoformat()
                and '2023-09-07' <= cutoff <= '2023-09-11'
                and '2022-09-08' <= days[0] <= days[-1] <= '2023-01-08', 'donor vintage')
        for day,snap,vector in zip(days,s,v,strict=True):
            rows.append([len(rows),r.game_id,cutoff,r.player_id,r.prior_position,day,snap,*vector])
    frame = pd.DataFrame(rows,columns=['bank_id','receipt_game','receipt_date','player_id',
                        'position','day','snap',*MARKETS])
    require(len(frame) == 2900 and not frame.duplicated(['player_id','day']).any(), 'nonunique donor')
    return frame


def prior_mass(w):
    require(np.all(np.isfinite(w)) and np.all(w > 0) and len(w), 'weights')
    ess = float(w.sum()**2 / (w @ w))
    return ess, PRIOR_STRENGTH/(PRIOR_STRENGTH + ess)


def donor_weights(bank, pid, pos, cutoff, role):
    require(pos in POSITIONS and 0 <= role <= 1, 'donor role')
    require(bank.receipt_date.max() < cutoff and bank.day.max() < cutoff, 'donor clock')
    ids = np.flatnonzero((bank.position == pos) & (bank.player_id != pid))
    require(len(ids) > 0, 'missing donor pool')
    # No hard bin boundaries. Relative weight halves with a 25 pp snap difference.
    weights = np.exp2(-4 * np.abs(bank.snap.to_numpy()[ids] - role))
    return ids, weights / weights.sum()


def generate(bank, peers, rec, game, pid, pos, cutoff, shift, base, gridiron):
    require(os.environ.get('GITHUB_ACTIONS') == 'true', 'hosted draws only')
    x, snaps, days = history(rec, cutoff)
    require(rec.seed_hex == digest(f'{base.SEED}/{game}/{pid}'.encode())[:16], 'seed')
    require(np.all(np.isfinite(shift)) and np.all(shift >= 0), 'vacancy inputs')
    # Mirror the archived weighting only to recover effective mass and attribution.
    role = float(snaps[-3:].mean())
    counts = x[:, [0,2]]
    z = (counts-counts.mean(axis=0))/np.maximum(counts.std(axis=0),1.)
    w = np.exp2(-np.arange(len(snaps))[::-1]/4 - 2*np.abs(snaps-role))
    w *= np.exp2(np.clip(np.clip(z,-2.,2.) @ shift,-1.,1.))
    ess, alpha = prior_mass(w)
    before = joint(gridiron.simulate(rec, shift))
    rng = np.random.Generator(np.random.PCG64(int(rec.seed_hex,16)))
    cdf = w.cumsum()
    own_ix = np.searchsorted(cdf/cdf[-1],rng.random(base.N),side='right')
    require(np.array_equal(x[own_ix],before), 'tilt reconstruction')
    ids, dw = donor_weights(bank,pid,pos,cutoff,role)
    seed = digest(f'opportunity16-pool-v1/{game}/{pid}'.encode())[:16]
    rng = np.random.Generator(np.random.PCG64(int(seed,16)))
    use = rng.random(base.N) < alpha
    donor_ix = np.full(base.N,-1,dtype='<i4')
    donor_ix[use] = rng.choice(ids,size=int(use.sum()),p=dw)
    after = before.copy()
    after[use] = peers[donor_ix[use]]
    # A replacement changes the entire appearance, never an isolated statistic.
    require(np.array_equal(after[~use],x[own_ix[~use]])
            and np.array_equal(after[use],peers[donor_ix[use]]), 'draw ownership')
    before_mass = (w / w.sum()) @ (x > base.CUTS)
    donor_mass = dw @ (peers[ids] > base.CUTS)
    after_mass = (1-alpha)*before_mass + alpha*donor_mass
    tested = after_mass if pos == 'RB' else after_mass[2:]
    require(np.all((tested > 0) & (tested < 1)), 'unresolved structural endpoint')
    trace = dict(event=game,player_id=pid,position=pos,cutoff=cutoff,
                 prior_first=days[0],prior_last=days[-1],prior_n=len(x),role_snap=role,
                 carry_share=shift[0],target_share=shift[1],ess=ess,prior_weight=alpha,
                 donor_n=len(ids),donor_draws=int(use.sum()),before_seed=rec.seed_hex,after_seed=seed,
                 own_weights=json.dumps((w/w.sum()).tolist()),
                 prior_days=json.dumps(days),donor_ids_sha256=digest(ids.astype('<i4').tobytes()),
                 donor_weights_sha256=digest(dw.astype('<f8').tobytes()),
                 before_digest=digest(before.tobytes()),after_digest=digest(after.tobytes()))
    return (before,joint(after),own_ix.astype('<i4'),donor_ix), trace, before_mass, after_mass


def run(folder: Path, out: Path):
    require(os.environ.get('GITHUB_ACTIONS') == 'true', 'hosted only')
    import nfl_props as base
    import gridiron
    from replay import support
    require(base.STATS == MARKETS and base.N == 1024, 'schema')
    for module,name in [(base,'manifest.json'),(gridiron,'availability_manifest.json')]:
        require(digest(Path(module.__file__).read_bytes()) ==
                json.loads((folder/name).read_text())['code_sha256'], 'producer digest')
    inputs = {f:digest((folder/f).read_bytes()) for f in (
        'draw_receipts.parquet','scores.parquet','availability_scores.parquet')}
    receipts = pd.read_parquet(folder/'draw_receipts.parquet',engine='pyarrow').set_index(
        base.KEY,verify_integrity=True)
    bank = make_bank(folder, receipts)
    peers = joint(bank[MARKETS].to_numpy())
    scores = pd.read_parquet(folder/'availability_scores.parquet',engine='pyarrow')
    groups = scores.groupby(base.KEY,sort=True)
    require(groups.ngroups == 526 and len(scores) == 1768 and scores.game_id.nunique() == 170,
            'scored census')
    rows, traces, data = [], [], []
    for (game,pid), group in groups:
        f = group.iloc[0]
        rec = receipts.loc[(game,pid)]
        markets = MARKETS if f.prior_position == 'RB' else MARKETS[2:]
        require(len(group) == len(markets) and set(group.market)==set(markets)
                and all(group[col].nunique()==1 for col in ['prior_position','adjusted_digest',
                        'last_input','last_out_stamp','date','team','target_share','carry_share','season']),
                'pair identity')
        cutoff = f.date.date().isoformat()
        clock = f.date.tz_localize('UTC')
        require(str(f.season)==game[:4] and f.season in (2023,2024)
                and f.last_input.date().isoformat()==rec.prior_ids[-1]
                and clock-pd.Timedelta(days=7) <= f.last_out_stamp < clock, 'chronology')
        idx = len(data)
        draws,tr,old_p,new_p = generate(bank,peers,rec,game,pid,f.prior_position,cutoff,
                                        np.array([f.carry_share,f.target_share]),base,gridiron)
        require(tr['before_digest']==f.adjusted_digest,'changed original')
        data.append(draws)
        traces.append(dict(draw_index=idx,last_out_stamp=f.last_out_stamp,**tr))
        actual = group.set_index('market').actual.reindex(MARKETS).to_numpy(float)
        stats = [base.score(x,actual) for x in draws[:2]]
        for r in group.itertuples(index=False):
            j = MARKETS.index(r.market)
            same(r.threshold,base.CUTS[j],'line')
            pair = dict(event=game,player_id=pid,block=game[:7],market=r.market,
                        actual=r.actual,line=r.threshold,draw_index=idx,position=f.prior_position,
                        date=cutoff,ess=tr['ess'],prior_weight=tr['prior_weight'],
                        before_analytic_p=old_p[j],after_analytic_p=new_p[j],status='HOLD')
            for name,draw,metrics in zip(('before','after'),draws[:2],stats,strict=True):
                vec = draw[:,j]
                s,_ = support(vec,r.threshold,signed=r.market.endswith('_yards'),smooth=True)
                p,b,l,c = [m[j] for m in metrics]
                same(p,s['p_over'],'smoothed probability')
                same(b,(p-int(r.actual>r.threshold))**2,'binary loss')
                same(l,-np.log(p if r.actual>r.threshold else 1-p),'log loss')
                require(np.isfinite(c) and c >= 0,'CRPS')
                if name=='before':
                    for k,m in zip(['p',*base.SCORES],metrics,strict=True):
                        same(m[j],getattr(r,'adjusted_'+k),'archived '+k)
                s.update(p=p,brier=b,log=l,crps=c,mae=abs(r.actual-s['mean']),
                         one_sided=int(s['over_n'] in (0,s['n'])))
                pair.update({name+'_'+k:v for k,v in s.items()})
            rows.append(pair)
    d = pd.DataFrame(rows)
    legacy = d[d.before_one_sided==1]
    require(len(legacy)==609 and int(((legacy.before_over_n>0)!=(legacy.actual>legacy.line)).sum())==50,
            'legacy tail identity')
    require(not d.duplicated(['event','player_id','market']).any(), 'duplicate comparisons')
    bank.to_csv(out/'nfl_donors.csv', index=False)
    pd.DataFrame(traces).to_csv(out/'nfl_trace.csv',index=False)
    d.to_csv(out/'nfl_pairs.csv',index=False)
    arrays = {key:np.stack(vals) for key,vals in zip(
        ['before','after','own_index','donor_index'],zip(*data),strict=True)}
    np.savez_compressed(out/'nfl_draws.npz',**arrays)
    return dict(status='HOLD',observations=len(d),player_games=len(data),draws=base.N,
                source_hashes=inputs,bank_rows=len(bank),donor_players=int(bank.player_id.nunique()),
                donor_first=bank.day.min(),donor_last=bank.day.max(),vintage=bank.receipt_date.max(),
                prior_strength=PRIOR_STRENGTH,columns=MARKETS,
                before_one_sided=len(legacy),after_one_sided=int(d.after_one_sided.sum()),
                analytical_one_sided=int(d.after_analytic_p.isin([0,1]).sum()),
                method='NFL availability arm + two peer pseudo-appearances divided by Kish effective history plus two. Peers from 2023 week 1 receipt prehistories only, same prior position, exclude self, weight 2^(-4*absolute snap share difference from own last-three mean). Abort on missing pool. No fitting.',
                encoding='C little-endian int32 [draw_index, draw, market]. Own indices map to prior_days in trace. Donor -1 keeps the original own draw. Other donor indices map to bank_id. PCG64 after_seed draws 1024 replacement uniforms then choice over sorted eligible indices. Probabilities use (over+0.5)/1025. Analytic columns are exact unsmoothed masses.',
                caveat='Revised history, conditional positive snaps. Donors are the eligible subset with Week 1 records. Position is the last historical position. The prior is static across both seasons. No prospective or causal claim.')
