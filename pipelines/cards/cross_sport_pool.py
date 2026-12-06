"""Descriptive partial pooling for ONE matched binary contract population.

Input is already admitted by the evidence harness: same-cutoff native/market
probabilities on the same canonical side of the same decisive event. This
module does not authenticate inputs. Delta < 0 means smaller model Brier.
"""
from collections import Counter
from datetime import date
import math
from numbers import Real

import numpy as np


def _spread(raw, cov, center, eligible):
    """Moment estimate of Var(random level), subtracting clustered sampling noise.

    For uncentred iid level effects of variance tau^2 the centred effects have
    covariance tau^2 C C'. The sampling covariance is C V C'. Use only
    replicated contrast coordinates for estimating or shrinking a level.
    """
    eligible = np.asarray(eligible, dtype=bool)
    if not eligible.any():
        return None, {}
    c = center[eligible]
    a = c @ raw
    prior_shape = c @ c.T
    if np.linalg.matrix_rank(c) == 0:
        return None, {}
    err = c @ cov @ c.T
    tau2 = max(0., float((a @ a - np.trace(err)) / np.trace(prior_shape)))
    if tau2 == 0:
        pred = np.zeros(len(a))
    else:
        prior = tau2 * prior_shape
        pred = prior @ np.linalg.pinv(prior + err, hermitian=True, rcond=1e-10) @ a
    return tau2, {int(i): float(x) for i, x in zip(np.flatnonzero(eligible), pred)}


def _means(sums, counts):
    """Block totals; covariance of ratio estimates via clustered influence."""
    weights = counts.sum(axis=0)
    raw = sums.sum(axis=0) / weights
    influence = (sums - counts * raw) / weights
    # Per-level small-sample correction: a slate containing only an unrelated
    # sport adds no information about an existing group. Scale the influence
    # columns to preserve the PSD joint covariance for overlapping slates.
    blocks = (counts > 0).sum(axis=0)
    scale = np.sqrt(blocks / np.maximum(blocks - 1, 1))
    adjusted = influence * scale
    cov = adjusted.T @ adjusted
    return raw, weights, cov


def _finite(x):
    return isinstance(x, Real) and not isinstance(x, bool) and math.isfinite(x)


def fit_pool(rows, *, bootstrap_reps=499, seed=155):
    """Fit one global intercept, sport deviations, and within-sport model deviations.

    Target population: draw a matched event uniformly, then one of its included
    models uniformly. No independent weight is granted to repeated model arms.
    Population membership and chosen model set are upstream, never optimized
    using the observed loss. Singleton models and sports confined to one block
    cannot identify distinct effects. Eight slates is a reporting floor only.
    """
    if type(bootstrap_reps) is not int or not 99 <= bootstrap_reps <= 20000:
        raise ValueError("bootstrap_reps must be an integer between 99 and 20000")
    if type(seed) is not int or seed < 0:
        raise ValueError("seed must be a nonnegative integer")
    events, models, data = {}, set(), []
    for r in rows:
        sport, model, event, slate = (r[k] for k in ("sport", "model", "event_id", "slate"))
        if not all(isinstance(k, str) and k.strip() and k == k.strip() for k in (sport, model, event, slate)):
            raise ValueError("missing or malformed grouping identity")
        if date.fromisoformat(slate).isoformat() != slate:
            raise ValueError("invalid Pacific slate")
        p, q, y = (r[k] for k in ("p_model", "p_market", "outcome"))
        if not all(_finite(k) and 0 <= k <= 1 for k in (p,q)) or not _finite(y) or y not in (0,1):
            raise ValueError("finite probabilities and decisive binary outcome required")
        key = (sport, event)
        if key in events and events[key] != (slate, q, y):
            raise ValueError("inconsistent event cutoff benchmark, outcome or slate")
        if (key, model) in models:
            raise ValueError("duplicate event/model")
        events[key] = (slate, q, y)
        models.add((key, model))
        data.append((slate, sport, event, model, (p-y)**2 - (q-y)**2))

    schema = dict(method="event_weighted_nested_empirical_bayes_moments.v2",
                  metric="binary Brier(model) minus Brier(same-cutoff no-vig)",
                  qualification="DESCRIPTIVE_ONLY", uncertainty_unit="Pacific slate",
                  inference_limit="Assumes independent slate blocks; repeated teams and longer-term dependence may invalidate intervals. Not power or promotion evidence.",
                  n_events=len(events), n_rows=len(data), n_slates=len({d[0] for d in data}),
                  n_sports=len({d[1] for d in data}), bootstrap_reps=bootstrap_reps, seed=seed,
                  estimand="Event-mix-standardized mean paired loss over admitted models; all observed events retain their weight in the grand mean; partial pooling preserves the weighted mean within each replicated subset.",
                  grouping="Centred Gaussian sport deviations and model-within-sport deviations; moment variance components net of slate-cluster sampling noise, bounded at zero. Effects are estimated only among replicated levels. Singleton sport/model effects are inseparable.",
                  interval_method="Exponential-multiplier whole-slate bootstrap; pooled percentile interval and simultaneous max-absolute-deviation bands for unshrunk sport-minus-pool contrasts. No bands for unreplicated or degenerate contrasts.",
                  interval_exclusions=[],
                  pooled_delta=None, pooled_interval95=None, raw_delta=None, sport_rows=[], model_rows=[],
                  sport_shrinkage_reference=None, n_replicated_sports=0,
                  tau2_sport=None, tau2_model_within_sport=None)
    if not data:
        return dict(schema, status="NO_ADMITTED_ROWS")
    cells = sorted({(d[1], d[3]) for d in data})
    sports = sorted({c[0] for c in cells})
    dates = sorted({d[0] for d in data})
    ci, di = ({v:i for i,v in enumerate(axis)} for axis in (cells,dates))
    mult = Counter((s,e) for _,s,e,_,_ in data)
    sums = np.zeros((len(dates),len(cells)))
    counts = np.zeros_like(sums)
    ns = Counter()
    for day,s,e,m,delta in sorted(data):
        w = 1/mult[s,e]
        i,j = di[day], ci[s,m]
        counts[i,j] += w
        sums[i,j] += w*delta
        ns[s,m] += 1

    by_sport = np.array([[float(s==sport) for sport in sports] for s,_ in cells])
    sc = counts @ by_sport
    ss = sums @ by_sport
    sr, sw, sv = _means(ss,sc)
    mr, mw, mv = _means(sums,counts)
    g = float(sums.sum()/counts.sum())
    schema["raw_delta"] = g
    n_days = len(dates)
    sport_days = (sc>0).sum(axis=0)
    model_days = (counts>0).sum(axis=0)
    # Estimate differences among replicated levels without using a one-day
    # sport's unestimable noise variance as either signal or comparison noise.
    # The subset intercept is its observed, event-weighted mean; it equals the
    # all-event mean when all sports replicate. A sparse level retains its
    # original weight in that all-event mean but receives no fitted effect.
    si = np.flatnonzero(sport_days >= 2)
    schema["n_replicated_sports"] = len(si)
    scenter = np.zeros((len(sports),len(sports)))
    selig = np.zeros(len(sports), dtype=bool)
    sport_ref = None
    if len(si) >= 2:
        selig[si] = True
        scenter[np.ix_(si,si)] = np.eye(len(si)) - sw[si]/sw[si].sum()
        sport_ref = float(np.average(sr[si],weights=sw[si]))
    tau_s, sd = _spread(sr,sv,scenter,selig)
    schema["sport_shrinkage_reference"] = sport_ref
    schema["tau2_sport"] = tau_s
    sport_fit = {j:sport_ref + d for j,d in sd.items()}
    for i,s in enumerate(sports):
        schema["sport_rows"].append(dict(sport=s, events=sum(s0==s for s0,e in events), slates=int(sport_days[i]),
                                         raw_delta=float(sr[i]), shrunk_delta=sport_fit.get(i),
                                         effect_status="ESTIMATED" if i in sd else "INSUFFICIENT_REPLICATION",
                                         raw_vs_pool=float(sr[i]-g), simultaneous_vs_pool_interval95=None))

    # Nested model contrasts use only replicated models within that sport.
    # Their empirical centre may differ from the full sport mean if a sparse
    # model is present. Add that difference as an explicit offset to the
    # fitted sport mean; this preserves the eligible subgroup's average
    # while applying the same sport-level shrinkage to each eligible model.
    mcenter = np.zeros((len(cells),len(cells)))
    eligible = np.zeros(len(cells),bool)
    model_ref = {}
    for j,s in enumerate(sports):
        ix = np.flatnonzero((by_sport[:,j] > 0) & (model_days >= 2))
        if j not in sd or len(ix) < 2:
            continue
        eligible[ix] = True
        mcenter[np.ix_(ix,ix)] = np.eye(len(ix)) - mw[ix]/mw[ix].sum()
        model_ref[j] = float(np.average(mr[ix],weights=mw[ix]))
    tau_m, md = _spread(mr,mv,mcenter,eligible)
    schema["tau2_model_within_sport"] = tau_m
    for j,(s,m) in enumerate(cells):
        k=sports.index(s)
        singleton=int(by_sport[:,k].sum())==1
        offset = model_ref[k] - float(sr[k]) if k in model_ref else None
        val=sport_fit[k]+offset+md[j] if j in md else None
        if singleton and k in sd:
            val=sport_fit[k]
        schema["model_rows"].append(dict(sport=s,model=m,events=ns[s,m],slates=int(model_days[j]),
                                         event_weight=float(mw[j]),raw_delta=float(mr[j]),shrunk_delta=val,
                                         replicated_model_center_offset=offset if j in md else None,
                                         effect_status=("ALIASED_WITH_SPORT" if singleton else
                                                        "ESTIMATED" if j in md else "INSUFFICIENT_REPLICATION")))
    if len(sports)<2:
        return dict(schema,status="ONE_SPORT_ONLY")
    schema["pooled_delta"] = g
    if n_days<8 or not np.all(sport_days>=2):
        return dict(schema,status="INSUFFICIENT_BLOCKS_FOR_INTERVAL")

    # Fixed observed panel: each positive block multiplier follows every arm of
    # every event on that date. Recalculate the event-weighted target inside
    # each draw. Intervals for raw contrasts avoid overconfidence at tau^2=0.
    rng=np.random.default_rng(seed)
    gs, maxima = [], []
    for start in range(0,bootstrap_reps,64):
        w=rng.exponential(size=(min(64,bootstrap_reps-start),n_days))
        pooled=(w @ ss.sum(axis=1))/(w @ sc.sum(axis=1))
        sport_means=(w @ ss)/(w @ sc)
        gs.extend(pooled)
        maxima.extend(np.max(np.abs((sport_means-pooled[:,None])-(sr-g)),axis=1))
    if np.ptp(gs)>1e-14:
        schema["pooled_interval95"]=np.quantile(gs,[.025,.975]).tolist()
    else:
        schema["interval_exclusions"].append("NO_OBSERVED_POOLED_BLOCK_VARIATION")
    width=float(np.quantile(maxima,.95))
    if np.all(sport_days>=8) and width>1e-14:
        for rec in schema["sport_rows"]:
            contrast=rec["raw_vs_pool"]
            rec["simultaneous_vs_pool_interval95"]=[contrast-width,contrast+width]
    else:
        schema["interval_exclusions"].append("SPORT_BANDS_REQUIRE_REPLICATED_BLOCK_VARIATION")
    return dict(schema,status="DESCRIPTIVE_POOLED_ESTIMATE")
