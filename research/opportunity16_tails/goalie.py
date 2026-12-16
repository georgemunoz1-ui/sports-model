"""Reconstruct frozen NHL starter samples and compare one exposure alternative.

The original seed is reused to recover the sampled workload index for every
draw. The challenger keeps each workload's minutes, models shots per minute
from prior starter workloads and retains the original conditional save rate.
"""
import hashlib
import json
import math
import os
from datetime import datetime
from pathlib import Path

import numpy as np

N = 20_000
LINE = 24.5


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def hosted():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("GitHub Actions only")


def same(x, y):
    need(math.isclose(float(x), float(y), rel_tol=0, abs_tol=1e-10), "NHL archived value mismatch")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def exposure_means(minutes, shots, weights):
    """The weighted mean volume is unchanged in expectation."""
    need(minutes.shape == shots.shape == weights.shape and minutes.ndim == 1 and
         np.all(minutes > 0) and np.all(shots >= 0) and np.all(weights > 0),
         "invalid team workload")
    rate = np.dot(weights, shots) / np.dot(weights, minutes)
    lam = rate * minutes
    same(np.dot(weights, shots), np.dot(weights, lam))
    return lam


def support(saves, shots):
    need(saves.shape == shots.shape == (N,) and saves.dtype.kind in 'iu'
         and shots.dtype.kind in 'iu' and np.all((saves >= 0) & (saves <= shots)),
         "invalid save exposure")
    h = np.bincount(saves.astype('int64'))
    values = np.flatnonzero(h)
    lo, hi = int(values[0]), int(values[-1])
    gaps = np.flatnonzero(h[lo:hi+1] == 0) + lo
    over = int(h[25:].sum())
    need(int(h.sum()) == N and over == (saves > LINE).sum(), "save histogram mass")
    same(np.dot(h, np.arange(len(h)))/N, saves.mean())
    q = np.quantile(saves, [.1, .5, .9], method="inverted_cdf")
    return dict(mean=float(saves.mean()), sd=float(saves.std()), over_n=over, under_n=N-over,
                p=over/N, min=lo, max=hi, distinct=len(values), gaps='|'.join(map(str, gaps)),
                gap_count=len(gaps), max_atom=float(h.max())/N, shots_mean=float(shots.mean()),
                q10=int(q[0]), q50=int(q[1]), q90=int(q[2]),
                flag="ONE_SIDED" if over in (0, N) else ("GAPS" if len(gaps) else "HOLD")), h.tolist()


def component(k, volume, rate, poisson):
    """Single save probability using Poisson thinning or fixed-shot binomial."""
    if poisson:
        mu = volume * rate
        return math.exp(-mu) * mu**k / math.factorial(k)
    n = int(volume)
    return math.comb(n, k)*rate**k*(1-rate)**(n-k) if k <= n else 0.


def pmf(k, volumes, weights, rate, poisson):
    return sum(float(w)*component(k, float(x), rate, poisson)
               for w, x in zip(weights, volumes))


def trace(row, prior, reports, ice):
    hosted()
    history = [h['club'] for h in prior]
    before, meta = ice.simulate(row, history, reports)
    absent = set(meta['known_out_ids']) | set(meta['proxy_missing_ids'])
    overlap = [sum(pid in absent and v[0]=='defensemen' for pid,v in g.items())
               for g in history]
    weight = np.array([(2 if j >= len(prior)-5 else 1)*.5**min(2, k)
                       for j,k in enumerate(overlap)])
    weight = weight/weight.sum()
    prior_shots = np.array([h['shots'] for h in prior])
    minutes = np.array([h['minutes'] for h in prior])
    lam = exposure_means(minutes, prior_shots, weight)
    rate = meta['rate']
    need(0 < rate < 1 and meta['draws']==N, 'unsupported save rate or draws')
    old = np.random.Generator(np.random.PCG64(meta['seed']))
    ix = old.choice(len(prior), size=N, p=weight)
    shots = prior_shots[ix]
    need(np.array_equal(before, old.binomial(shots, rate)), 'prior index replay mismatch')
    same(minutes[ix].mean(), meta['mean_toi'])
    same(shots.mean(), meta['opportunity'])
    seed = int(digest(('goalie-poisson-v1/'+str(meta['seed'])).encode())[:16], 16)
    new = np.random.Generator(np.random.PCG64(seed))
    generated = new.poisson(lam[ix])
    after = new.binomial(generated, rate)
    draws = np.stack([ix, shots, before, generated, after])
    need(draws.min() >= 0 and draws.max() < 65536, 'save trace overflow')
    return draws.astype('<u2'), meta, seed, weight, prior_shots, lam


def measurements(base, a, draws, actual):
    result = {}
    for arm, saves in [('before', draws[2]), ('after', draws[4])]:
        scores = base.score(saves, actual, LINE)
        for metric, val in scores.items():
            if arm == 'before':
                same(val, a['adjusted_'+metric])
            result[arm+'_'+metric] = float(val)
        # Use the same binary probability as Brier for both arms.
        hits = int(np.sum(saves > LINE))
        favorable = hits if actual > LINE else N-hits
        need(favorable > 0, "undefined empirical log loss")
        result[arm+'_log'] = -math.log(favorable/N)
    return result


def run(folder: Path, out: Path):
    hosted()
    import ice
    import nhl_props as base
    manifest = json.loads((folder/'nhl_manifest.json').read_text())
    receipt = json.loads((folder/'ice_receipt.json').read_text())
    for mod, record in ((ice, receipt), (base, manifest)):
        need(digest(Path(mod.__file__).read_bytes()) == record['code_sha256']
             and np.__version__ == record['numpy'], 'unverified NHL producer')
    for name, sha in receipt['files'].items():
        need(digest((folder/name).read_bytes()) == sha, 'altered NHL archive data')
    teams = {}
    for team, ids in manifest['windows'].items():
        history = []
        for gid in ids:
            data = json.loads((folder/'sources'/f'gamecenter_{gid}_boxscore.json').read_text())
            t = base.start(data)
            need(data['id']==gid and (not history or history[-1]['time'] < t), 'source clock')
            club = ice.club(data, team)
            (pid, v), = [(p, v) for p,v in club.items() if v[0]=='goalies']
            need(0 <= v[2] <= v[3] and v[1] > 0, 'starter exposure')
            history.append(dict(time=t, gid=gid, club=club, starter=pid,
                                minutes=v[1], saves=v[2], shots=v[3]))
        teams[team] = history

    def index(filename):
        rows = [r for r in ice.read(folder/filename) if r['market']=='goalie_saves']
        result = {(r['event'], r['team'], int(r['player_id'])):r for r in rows}
        need(len(rows)==len(result), 'duplicate goalie key')
        return result

    pairs, missing, live, extras, provenance, gap_bins = [], [], [], [], [], []
    raw, hist = {}, {}
    for scope, oldfile, adjfile in [('historical', 'backtest_details.csv','paired_details.csv'),
                                     ('scenario','rows.csv','adjusted.csv')]:
        original, adjusted = index(oldfile), index(adjfile)
        need(original.keys() == adjusted.keys(), 'unpaired goalie')
        for key, a in sorted(adjusted.items()):
            event, team, pid = key
            r = original[key]
            t = datetime.fromisoformat(r['start_utc'])
            need(t == datetime.fromisoformat(a['start_utc']) and r['role']=='goalies'
                 and float(a['line']) == float(r['line']) == LINE, 'goalie contract')
            history = teams[team]
            prior = [h for h in history if h['time'] < t]
            need(len(prior)>=12 and prior[-1]['time'].astimezone(base.PT).date()
                 < t.astimezone(base.PT).date(), 'prior Pacific date coverage')
            reports = {}
            if scope == 'scenario':
                need(len(prior)==18 and datetime.fromisoformat(receipt['completed_utc']) < t,
                     'scenario source cutoff')
                reports = {int(i):s for i,s in receipt['mapped_reports'][team].items()}
                need(a['status']==reports.get(pid,'UNVERIFIED'), 'availability mismatch')
            draws, meta, seed, w, shots, lam = trace(r, prior, reports, ice)
            for k in ('seed', 'draws', 'context_games'):
                need(meta[k]==int(a[k]), 'replay metadata')
            for k in ('known_out_ids','proxy_missing_ids'):
                need(meta[k]==json.loads(a[k]), 'replay availability metadata')
            for k in ('mean_toi','opportunity','rate'):
                same(meta[k], a[k])
            handle = f"{event.split(':')[1]}_{pid}"
            need(handle not in raw, 'duplicate sample identity')
            raw[handle] = draws
            hist[handle] = {}
            identifiers = dict(event=event, team=team, player_id=pid, scope=scope,
                               player=a.get('player',''), market='goalie_saves', line=LINE,
                               block=t.astimezone(base.PT).date().isoformat(),
                               status=a['status'], sample_key=handle)
            row = dict(**identifiers, start_utc=a['start_utc'], actual=a.get('actual',''),
                       n=N, rate=meta['rate'], before_seed=meta['seed'], after_seed=seed,
                       sha256=digest(draws.tobytes()), last_input=prior[-1]['time'].isoformat(),
                       exposure_expectation=float(np.dot(w, shots)), release='HOLD')
            for arm, s, y, pois, vol in [('before', draws[1], draws[2], False, shots),
                                         ('after', draws[3], draws[4], True, lam)]:
                stats, bins = support(y, s)
                row.update({arm+'_'+k:v for k,v in stats.items()})
                hist[handle][arm] = bins
                row[arm+'_exact_p'] = 1-sum(pmf(k, vol, w, meta['rate'], pois) for k in range(25))
            same(row['before_mean'], a['adjusted'])
            same(row['before_p'], a['over'])
            gapset = [int(i) for i in row['before_gaps'].split('|') if i]
            for arm, vol, pois in [('before', shots, False), ('after', lam, True)]:
                probabilities = [pmf(i, vol, w, meta['rate'], pois) for i in gapset]
                mass = sum(probabilities)
                row[arm+'_old_gap_expected'] = N*mass
                row[arm+'_old_gap_zero_prob'] = (1-mass)**N
                row[arm+'_old_gap_draws'] = sum(hist[handle][arm][i] if i < len(hist[handle][arm])
                                                 else 0 for i in gapset)
                for i, prob in zip(gapset, probabilities):
                    gap_bins.append(dict(**identifiers, arm=arm, saves=i, exact_mass=prob,
                                         expected=N*prob, observed=(hist[handle][arm][i]
                                         if i<len(hist[handle][arm]) else 0)))
            for j, h in enumerate(prior):
                chosen = draws[0] == j
                provenance.append(dict(**identifiers, workload_index=j, source_event=h['gid'],
                    source_start=h['time'].isoformat(), starter=h['starter'], minutes=h['minutes'],
                    shots=h['shots'], saves=h['saves'], weight=float(w[j]), sampled=int(chosen.sum()),
                    after_expected_shots=float(lam[j]), before_le5=int((draws[2,chosen] <= 5).sum()),
                    after_le5=int((draws[4,chosen] <= 5).sum())))
            if scope=='scenario':
                path = folder/'ice_samples'/(handle+'.npz')
                need(digest(path.read_bytes())==a['sample_sha256'], 'scenario hash')
                with np.load(path, allow_pickle=False) as archive:
                    need(np.array_equal(archive['counts'], draws[2]), 'scenario replay drift')
                for k in ('q10','q50','q90'):
                    same(row['before_'+k], a[k])
                (live if a['status']=='PROJECTED' else extras).append(row)
            else:
                target, = [h for h in history if h['time']==t and event=='NHL:'+str(h['gid'])]
                matched = target['starter']==pid
                need(r['status']==a['status']==('scored' if matched else 'no matching role')
                     and r['actual']==a['actual']==(str(target['saves']) if matched else ''),
                     'starter result mismatch')
                if matched:
                    row.update(measurements(base, a, draws, target['saves']))
                    pairs.append(row)
                else:
                    need(not a['adjusted_brier'], 'unmatched outcome')
                    missing.append(row)

    need(len(pairs)==44 and len({r['event'] for r in pairs})==40 and len(missing)==53
         and len(live)==8 and len({r['team'] for r in live})==8 and len(extras)==7,
         'goalie census')
    for name, rows in [('pairs',pairs), ('unmatched',missing), ('live',live),
                       ('other',extras), ('workloads',provenance), ('old_gaps',gap_bins)]:
        ice.write(out/f'nhl_{name}.csv', rows)
    np.savez_compressed(out/'nhl_draws.npz', **raw)
    (out/'nhl_histograms.json').write_text(json.dumps(hist,sort_keys=True))
    return dict(status='HOLD', action=False, units=0, matched=len(pairs), unmatched=len(missing),
                projected=len(live), unverified=len(extras), distributions=len(raw)*2, draws=N,
                before='ice-v1 archived adjusted goalie saves. Exact replay of 15 scenario arrays, historical scores and metadata.',
                after='Prior club starter shots/minute weighted by original availability and recency, Poisson shots given the same TOI, unchanged binomial save rate.',
                log='Natural log on unsmoothed threshold probabilities. No zero-likelihood outcome allowed.',
                samples='Per sample_key array in nhl_draws.npz. Row order workload_index, before shots, before saves, after shots, after saves. C-order little endian uint16.',
                rng='PCG64, original workload seed plus first 16 hex digits SHA256(goalie-poisson-v1/<original adjusted seed>) for new shots and saves.',
                caveat='Retrospective conditional starter comparisons. Old gap counts were identified on the observed samples. Exact zero probabilities are descriptive only. Projected starters unconfirmed. No causal exit inference.')
