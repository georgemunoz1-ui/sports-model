"""Retrospective, conditional player Brier comparisons. No decision authority."""
from hashlib import sha256
from pathlib import Path
import json
import math
import os

import numpy as np
import pandas as pd

B = 20000
ALPHA = 0.05
LENGTHS = (2, 1, 3)
SEED = 20261216
# This post-hoc partition includes every endpoint. It is not a registered family.
FAMILY = {
    'NBA': {'NBA_rotation': ('PTS', 'REB', 'AST', '3PM', 'PRA', 'PR', 'PA', 'RA')},
    'NHL': {'NHL_goalie': ('goalie_saves',), 'NHL_skater': ('shots_on_goal',)},
    'NFL': {'NFL_rushing': ('carries', 'rushing_yards'),
            'NFL_receiving': ('targets', 'receptions', 'receiving_yards')}}
EXPECTED = {'NBA_rotation': (897, 61), 'NHL_goalie': (44, 40), 'NHL_skater': (801, 43),
            'NFL_rushing': (95, 55), 'NFL_receiving': (526, 170)}
PKEY = ['event', 'player_id', 'block']


def need(condition, message):
    if not condition:
        raise ValueError(message)


def calendar(league):
    if league == 'NFL':
        return [[f'{year}_{week:02d}' for week in range(4, 19)] for year in [2023, 2024]]
    start = {'NBA': '2026-12-02', 'NHL': '2026-11-30'}[league]
    return [list(pd.date_range(start, '2026-12-15').strftime('%Y-%m-%d'))]


def holm(ps):
    """Step-down family of exactly five named hypotheses, including ties."""
    need(len(ps) == 5 and all(isinstance(k, str) and k.strip() for k in ps), 'wrong Holm family')
    need(all(isinstance(p, (float, int, np.floating, np.integer)) and not isinstance(p, (bool, np.bool_)) and 0 <= p <= 1 and np.isfinite(float(p))
             for p in ps.values()), 'invalid p')
    result, prior = {}, 0.
    for j, name in enumerate(sorted(ps, key=lambda name: (ps[name], name))):
        prior = max(prior, min(1., (5-j)*float(ps[name])))
        result[name] = dict(rank=j+1, cutoff=ALPHA/(5-j), holm_p=prior, reject=prior <= ALPHA)
    return result


def circular(starts, size, length):
    """Convert block starts to calendar offsets, truncating the last block."""
    need(starts.ndim == 2 and starts.shape[1] == math.ceil(size/length)
         and 1 <= length <= size and starts.dtype.kind in 'iu'
         and np.all((starts >= 0) & (starts < size)), 'invalid block indices')
    return ((starts[:, :, None] + np.arange(length)) % size).reshape(len(starts), -1)[:, :size]


def scheme(league, length):
    need(os.environ.get('GITHUB_ACTIONS') == 'true', 'hosted resampling only')
    seed = int.from_bytes(sha256(f'opp16/v1/{SEED}/{league}/{length}'.encode()).digest()[:8], 'big')
    rng = np.random.Generator(np.random.PCG64(seed))
    pieces, offset = [], 0
    for span in calendar(league):
        size = len(span)
        starts = rng.integers(size, size=(B, math.ceil(size/length)))
        pieces.append(offset+circular(starts, size, length))
        offset += size
    ix = np.ascontiguousarray(np.concatenate(pieces, axis=1), dtype='<i4')
    return ix, dict(seed_decimal=str(seed), shape=list(ix.shape), length=length,
                    index_sha256=sha256(ix.tobytes()).hexdigest())


def paired_delta(sums, counts, ix):
    """Resample sums and observation counts together, keeping zero buckets."""
    denom = counts[ix].sum(axis=1)
    need(np.all(denom > 0), 'empty replicate')
    return np.ascontiguousarray(sums[ix].sum(axis=1)/denom, dtype='<f8')


def infer(delta, reps):
    need(reps.ndim == 1 and len(reps) >= 20 and np.isfinite(reps).all() and
         np.isfinite(delta) and np.ptp(reps) > 1e-15, 'degenerate bootstrap')
    dev = np.abs(reps-delta)
    # Order statistic consistent with the add-one absolute-tail test.
    k = math.ceil((1-ALPHA)*(len(reps)+1))-1
    radius = float(np.partition(dev, k)[k])
    need(radius > 0, 'degenerate confidence radius')
    extreme = int(np.count_nonzero(dev >= abs(delta)))
    return dict(lo=delta-radius, hi=delta+radius, p=(1+extreme)/(len(reps)+1),
                extreme=extreme, valid=len(reps), invalid=0)


def validate(league, source, grid):
    keys = PKEY+['market']
    cols = ['baseline_brier', 'adjusted_brier']
    for name in ['mae', 'crps']:
        pair = ['baseline_'+name, 'adjusted_'+name]
        present = [k in source and not source[k].isna().all() for k in pair]
        need(present[0] == present[1], 'unpaired secondary')
        if present[0]:
            cols.extend(pair)
    f = source[keys+cols].copy()
    need(not f[keys].isna().any().any(), 'missing key')
    for col in keys:
        f[col] = f[col].astype(str)
        need(f[col].str.strip().ne('').all(), 'blank key')
    need(not f.duplicated(['event', 'player_id', 'market']).any(), 'duplicate pair')
    need(set(f.block) <= set(grid) and f.groupby('event').block.nunique().eq(1).all(),
         'time grid mismatch')
    need(set(f.market) == {m for items in FAMILY[league].values() for m in items}, 'market set')
    for col in cols:
        need(f[col].dtype.kind in 'iuf' and np.isfinite(f[col]).all()
             and f[col].ge(0).all() and (not col.endswith('brier') or f[col].le(1).all()),
             'bad score '+col)
        f[col] = f[col].astype(float)
    return f.sort_values(keys, kind='stable').reset_index(drop=True)


def composite(frame, names):
    """Equal weight for each market within each complete player-game."""
    subset = frame[frame.market.isin(names)]
    grouped = subset.groupby(PKEY, sort=True)
    need(len(subset) and grouped.market.nunique().eq(len(names)).all()
         and grouped.size().eq(len(names)).all(), 'incomplete candidate set')
    return grouped[['baseline_brier', 'adjusted_brier']].mean().reset_index()


def run(frames: dict, out: Path):
    need(os.environ.get('GITHUB_ACTIONS') == 'true', 'hosted resampling only')
    need(set(frames) == set(FAMILY), 'league set')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    need(not list(out.glob('paired_*')), 'paired output exists')
    cand, endpoints, auxiliary, totals = [], [], [], []
    index_arrays, rep_arrays, settings, hashes = {}, {}, {}, {}
    for league, groups in FAMILY.items():
        grid = sum(calendar(league), [])
        f = validate(league, frames[league], grid)
        hashes[league] = sha256(f.to_csv(index=False, float_format='%.17g', lineterminator='\n').encode()).hexdigest()
        for length in LENGTHS:
            key = f'{league}_L{length}'
            index_arrays[key], settings[key] = scheme(league, length)
        members = {}
        units = []
        for candidate, markets in groups.items():
            c = composite(f, markets)
            need((len(c), c.event.nunique()) == EXPECTED[candidate], 'candidate census '+candidate)
            members[candidate] = set(zip(c.event, c.player_id))
            units.append((candidate, c, 'brier', cand))
            for market in markets:
                part = f[f.market == market]
                units.append((market, part, 'brier', endpoints))
                for metric in ['mae', 'crps']:
                    if 'baseline_'+metric in part:
                        units.append((market, part, metric, auxiliary))
        if league == 'NFL':
            need(members['NFL_rushing'] <= members['NFL_receiving'], 'NFL overlap')
        if league == 'NHL':
            need(members['NHL_goalie'].isdisjoint(members['NHL_skater']), 'NHL overlap')
        for unit, part, metric, target in units:
            a, z = part['baseline_'+metric], part['adjusted_'+metric]
            by = (z-a).groupby(part.block).agg(['sum', 'size']).reindex(grid, fill_value=0)
            sums = by['sum'].to_numpy(dtype=float)
            counts = by['size'].to_numpy(dtype=np.int64)
            delta = float(sums.sum()/counts.sum())
            info = dict(league=league, unit=unit, metric=metric)
            totals.extend(dict(**info, block=k, n=int(n), delta_sum=float(s))
                          for k, n, s in zip(grid, counts, sums))
            info.update(n=len(part), games=int(part.event.nunique()), players=int(part.player_id.nunique()),
                        blocks=int((counts > 0).sum()), calendar_periods=len(grid),
                        size_effective_blocks=float(len(part)**2/np.dot(counts,counts)),
                        baseline=float(a.mean()), adjusted=float(z.mean()), delta=delta)
            for length in LENGTHS:
                key = f'{league}_L{length}'
                repkey = f'{key}_{unit}_{metric}'
                reps = paired_delta(sums, counts, index_arrays[key])
                rep_arrays[repkey] = reps
                target.append(dict(**info, length=length, primary=length == 2,
                                   **infer(delta, reps), index_key=key, replicate_key=repkey,
                                   replicate_sha256=sha256(reps.tobytes()).hexdigest()))
    for length in LENGTHS:
        results = [r for r in cand if r['length'] == length]
        need(len(results) == 5, 'five primary comparisons required')
        corrections = holm({r['unit']: r['p'] for r in results})
        for r in results:
            r.update(corrections[r['unit']])
            r.update(favorable=bool(r['reject'] and r['hi'] < 0), promotion='HOLD')
    need(len(endpoints) == 45, 'incomplete endpoints')
    summary = dict(status='RETROSPECTIVE_EXPLORATORY_ONLY', action=False, units=0,
                   registered_family_verified=False, promotion=False, alpha=ALPHA,
                   replicates=B, root_seed=SEED, rng='numpy PCG64', numpy=np.__version__,
                   lengths=list(LENGTHS), primary_length=2, family=FAMILY, score_sha256=hashes,
                   calendars={lg:calendar(lg) for lg in FAMILY}, schemes=settings,
                   design='Circular consecutive Pacific dates or NFL weeks within each season, truncated to original length. Empty periods retained. One shared index per league and length.',
                   estimand='Adjusted minus baseline scalar binary Brier per player-game. Equal endpoint weight within complete player-games for each candidate. Unchanged pairs included.',
                   inference='Two-sided centered absolute deviations, plus-one p, symmetric 95% interval at order ceil(.95*(B+1)). Holm across five Brier candidates separately per length. Only length 2 primary. Endpoints and auxiliary intervals unadjusted.',
                   caveat='Post hoc candidate groups. Limited blocks and residual serial dependence. NFL candidates overlap by 95 player-games. No prospective or promotion claim.',
                   encoding='C-order little-endian int32 calendar offsets and float64 paired differences. Array hashes over bytes.',
                   primary_candidates=[r for r in cand if r['primary']],
                   primary_endpoint_below_zero=sum(r['primary'] and r['hi'] < 0 for r in endpoints),
                   candidate_rejections={str(k):sum(r['length']==k and r['reject'] for r in cand) for k in LENGTHS},
                   candidate_favorable={str(k):sum(r['length']==k and r['favorable'] for r in cand) for k in LENGTHS})
    for name, records in [('candidates', cand), ('endpoints', endpoints), ('secondary', auxiliary), ('blocks', totals)]:
        pd.DataFrame(records).to_csv(out/f'paired_{name}.csv', index=False, mode='x')
    np.savez_compressed(out/'paired_indices.npz', **index_arrays)
    np.savez_compressed(out/'paired_replicates.npz', **rep_arrays)
    (out/'paired_summary.json').write_text(json.dumps(summary, indent=2, allow_nan=False)+'\n')
    return summary
