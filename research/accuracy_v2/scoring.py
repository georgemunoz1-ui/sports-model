"""Scoring diagnostics only. Inputs must be aligned, held-out observations.

All weights are nonnegative masses. Zero-weight observations do not enter
scores or bootstrap counts. Binary observations are decided outcomes only.
"""
from collections import defaultdict
from math import fsum, isfinite, log, log1p
from numbers import Real
from random import Random


def _number(x):
    if isinstance(x, bool) or not isinstance(x, Real) or not isfinite(x):
        raise ValueError("Expected finite numeric observation")
    return float(x)


def _mass(weights, n):
    w = [1.] * n if weights is None else [_number(x) for x in weights]
    if len(w) != n or not w or min(w) < 0 or max(w) <= 0:
        raise ValueError("Expected matching nonnegative weights with positive mass")
    scale = max(w)
    total = fsum(x/scale for x in w)
    return [(x/scale)/total for x in w]


def _support(values, weights):
    xs = [_number(x) for x in values]
    w = _mass(weights, len(xs))
    return sorted((x, a) for x, a in zip(xs, w) if a)


def _crps(pairs, y):
    # Integrate F^2 below y and (1-F)^2 above y, accumulating mass from
    # the relevant tail. Avoids subtracting nearly equal pairwise sums.
    def terms():
        mass = 0.
        last = pairs[0][0]
        for x, a in pairs:
            if x >= y:
                break
            yield (x-last)*mass**2
            mass += a
            last = x
        if mass:
            yield (y-last)*mass**2
        mass = 0.
        last = pairs[-1][0]
        for x, a in reversed(pairs):
            if x <= y:
                break
            yield (last-x)*mass**2
            mass += a
            last = x
        if mass:
            yield (last-y)*mass**2
    return _number(fsum(terms()))


def crps_discrete(values, y, weights=None):
    """Exact empirical CDF score, O(n log n) time and O(n) space."""
    return _crps(_support(values, weights), _number(y))


def crps_for_ensemble(draws, observed, weights=None):
    return crps_discrete(draws, observed, weights)


def interval_score(observed, lower, upper, alpha=.2):
    y, lo, hi, a = map(_number, (observed, lower, upper, alpha))
    if lo > hi or not 0 < a < 1:
        raise ValueError("Invalid interval or alpha")
    return _number((hi-lo) + 2*max(lo-y, y-hi, 0.)/a)


def distribution_scores(draws, observed, weights=None):
    """Equal-tail 80% interval from the weighted inverse empirical CDF."""
    pairs = _support(draws, weights)
    y = _number(observed)

    def quantile(q):
        mass = correction = 0.
        for x, weight in pairs:
            step = weight - correction
            updated = mass + step
            correction = (updated - mass) - step
            mass = updated
            if mass >= q:
                return x
        return pairs[-1][0]

    lo, hi = quantile(.1), quantile(.9)
    return dict(crps=_crps(pairs, y), mis80=interval_score(y, lo, hi),
                coverage80=int(lo <= y <= hi), lower80=lo, upper80=hi)


def brier_skill_score(model_brier, market_brier):
    """Positive indicates improvement. A perfect reference has undefined skill."""
    if market_brier is None:
        return None
    model, market = map(_number, (model_brier, market_brier))
    if not (0 <= model <= 1 and 0 <= market <= 1):
        raise ValueError("Invalid Brier score")
    return _number(1 - model/market) if market else None


def _binary(probabilities, outcomes, weights):
    p = [_number(x) for x in probabilities]
    y = [_number(x) for x in outcomes]
    w = _mass(weights, len(p))
    if len(y) != len(p) or not all(0 <= x <= 1 for x in p) or not all(x in (0, 1) for x in y):
        raise ValueError("Expected aligned probabilities and binary outcomes")
    return p, y, w


def binary_scores(probabilities, outcomes, weights=None, bins=10):
    """Exact Murphy decomposition, plus a corrected fixed-bin diagnostic.

    Brier = reliability - resolution + uncertainty + bin_correction.
    For exact probability groups the correction is zero. Wrong certainty
    has unbounded log loss and is flagged without serializing infinity.
    """
    if type(bins) is not int or bins < 2:
        raise ValueError("Invalid bins")
    p, y, w = _binary(probabilities, outcomes, weights)
    items = [(x, t, a) for x, t, a in zip(p, y, w) if a]
    brier = fsum(a*(x-t)**2 for x, t, a in items)
    rate = fsum(t*a for _, t, a in items)
    uncertainty = rate*(1-rate)
    unbounded = any(abs(x-t) == 1 and x in (0, 1) for x, t, _ in items)
    loss = None if unbounded else -fsum(a*(log(x) if t else log1p(-x)) for x, t, a in items)

    def decompose(group):
        blocks = defaultdict(list)
        for x, t, a in items:
            blocks[group(x)].append((x, t, a))
        terms, residuals, variances, covariances = [], [], [], []
        for label, rows in sorted(blocks.items()):
            mass = fsum(a for _, _, a in rows)
            avg = fsum(a*x for x, _, a in rows)/mass
            freq = fsum(a*t for _, t, a in rows)/mass
            # Within-bin forecast variance minus twice the within-bin
            # forecast/outcome covariance restores the unbinned Brier score.
            variances.append(fsum(a*(x-avg)**2 for x,t,a in rows))
            covariances.append(fsum(a*(x-avg)*(t-freq) for x,t,a in rows))
            residuals.append(fsum(a*(x-avg)*((x-avg)-2*(t-freq)) for x, t, a in rows))
            terms.append(dict(bin=label, n=len(rows), mass=mass, forecast=avg, frequency=freq))
        rel = fsum(r['mass']*(r['forecast']-r['frequency'])**2 for r in terms)
        res = fsum(r['mass']*(r['frequency']-rate)**2 for r in terms)
        return rel, res, terms, fsum(residuals), fsum(variances), fsum(covariances)

    rel, res, *_ = decompose(lambda x: x)
    br, bs, groups, correction, variance, covariance = decompose(lambda x: min(int(x*bins), bins-1))
    return dict(n=len(items), base_rate=rate, brier=brier, log_loss=loss, log_loss_unbounded=unbounded,
                reliability=rel, resolution=res, uncertainty=uncertainty,
                bin_correction=0., binned=dict(base_rate=rate, brier=brier, within_variance=variance, within_covariance=covariance, reliability=br, resolution=bs,
                    uncertainty=uncertainty, bin_correction=correction, bins=groups))


def paired_bss_ci(probabilities, reference, outcomes, game_ids, weights=None,
                  n_boot=1999, seed=20261220):
    """Paired game-cluster percentile CI. Recompute the ratio per resample."""
    if type(n_boot) is not int or n_boot < 99:
        raise ValueError("Insufficient resamples")
    p, y, w = _binary(probabilities, outcomes, weights)
    ref, _, _ = _binary(reference, y, w)
    ids = list(game_ids)
    if len(ids) != len(p):
        raise ValueError("Unaligned game IDs")
    blocks = defaultdict(list)
    for x, f, t, a, game in zip(p, ref, y, w, ids):
        if game is None or (isinstance(game, str) and not game.strip()):
            raise ValueError("Missing game identity")
        if a:
            blocks[game].append((a*(x-t)**2, a*(f-t)**2))
    totals = []
    for cluster in blocks.values():
        model_loss, fair_loss = zip(*cluster)
        totals.append((fsum(model_loss), fsum(fair_loss)))
    loss, base = zip(*totals)
    point = brier_skill_score(fsum(loss), fsum(base))
    lo = hi = None
    samples = []
    if len(totals) > 1 and point is not None:
        rng = Random(seed)
        for _ in range(n_boot):
            m, b = zip(*rng.choices(totals, k=len(totals)))
            denom = fsum(b)
            if denom:
                samples.append(_number(1-fsum(m)/denom))
        # Never discard zero-denominator resamples to manufacture an interval.
        if len(samples) == n_boot:
            samples.sort()
            k = int(.025*(n_boot-1))
            lo, hi = samples[k], samples[-1-k]
    return dict(bss=point, ci_lo=lo, ci_hi=hi, n_games=len(totals), n_valid=len(samples))


def score_breakdown(rows, n_boot=1999, seed=20261220):
    """One held bucket. Distributions keyed by arm share one observed target.

    Missing ensemble inputs remain missing. No reconstruction of an ensemble
    from a binary probability, and no removal from the binary population.
    """
    rows = list(rows)
    if not rows:
        return {}
    y = [r['outcome'] for r in rows]
    w = [r.get('weight', 1.) for r in rows]
    ids = [r['event_id'] for r in rows]
    ref = [r['fair_prob'] for r in rows]
    result = {}
    for arm, key in [('native','model_prob'), ('fair','fair_prob'), ('blend','prediction')]:
        p = [r[key] for r in rows]
        metrics = binary_scores(p, y, w)
        metrics['bss_vs_fair'] = paired_bss_ci(p, ref, y, ids, w, n_boot, seed)
        metrics['bss_vs_no_skill'] = brier_skill_score(metrics['brier'], .25)
        scored = []
        for row, weight in zip(rows, w):
            spec = (row.get('distributions') or {}).get(arm)
            if spec is not None and row.get('observed') is not None and weight:
                scored.append((distribution_scores(spec['draws'], row['observed'],
                                                   spec.get('weights')), weight))
        metrics['distribution_n'] = len(scored)
        mass = _mass([a for _, a in scored], len(scored)) if scored else []
        for name in ('crps', 'mis80', 'coverage80'):
            metrics[name] = fsum(s[name]*a for (s, _), a in zip(scored, mass)) if scored else None
        result[arm] = metrics
    result['no_skill'] = binary_scores([.5]*len(rows), y, w)
    return result
