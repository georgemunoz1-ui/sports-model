"""Offline challengers for frozen, held-out forecast scores.

Low-level functions take a separate calibration split only. The dated adapter
uses the same issue checks and earliest revision rule as the OOS audit.
"""
from bisect import bisect_left
from fractions import Fraction
from math import ceil, exp, isfinite, log, log1p

from .select_pick import issue_clock, logit, sigmoid, valid, valid_line


def _sample(scores, outcomes, target):
    x, y = list(scores), list(outcomes)
    if (not x or len(x) != len(y) or not valid(target) or not all(map(valid, x))
            or any(type(v) is not int or v not in (0, 1) for v in y)):
        raise ValueError("Expected finite interior probabilities and decided binary labels")
    return list(zip(x, y))


def _pava(sample, target):
    """Pool tied scores before adjacent violations. Interpolate between knots."""
    knots = sorted({p for p, _ in sample})
    success = dict.fromkeys(knots, 0)
    count = success.copy()
    for p, y in sample:
        success[p] += y
        count[p] += 1
    blocks = []
    for p in knots:
        lo, hits, n = p, success[p], count[p]
        while blocks and blocks[-1][2] * n > hits * blocks[-1][3]:
            lo, _, k, size = blocks.pop()
            hits += k
            n += size
        blocks.append((lo, p, hits, n))
    i = bisect_left([b[1] for b in blocks], target)
    if i == len(blocks):
        return blocks[-1][2] / blocks[-1][3]
    lo, _, hits, n = blocks[i]
    if i == 0 or target >= lo:
        return hits / n
    _, hi, left, size = blocks[i-1]
    return left/size + (hits/n - left/size) * (target-hi)/(lo-hi)


def venn_abers(scores, outcomes, target):
    """Hypothetical-label isotonic pair. Neither a CI nor a trading rule."""
    rows = _sample(scores, outcomes, target)
    return tuple(_pava(rows + [(target, y)], target) for y in (0, 1))


def conformal_interval(prediction, absolute_errors, alpha=.2):
    """Split-conformal symmetric interval. Marginal coverage needs exchangeability.

    Return None if the finite-sample rank exceeds the calibration sample size.
    Rolling sports data can drift, so audit realized coverage separately.
    """
    errors = list(absolute_errors)
    if (not valid(alpha) or type(prediction) not in (int, float) or not isfinite(prediction)
            or any(type(e) not in (int, float) or not isfinite(e) or e < 0 for e in errors)):
        raise ValueError("Expected finite prediction, nonnegative absolute errors and 0 < alpha < 1")
    rank = ceil((len(errors)+1) * (1-Fraction(str(alpha))))
    if rank > len(errors):
        return None
    radius = sorted(errors)[rank-1]
    return prediction-radius, prediction+radius


def challengers(scores, outcomes, target, *, ridge=1.0):
    """Compare monotone Platt on logits, beta and isotonic on one held score.

    Penalize logistic coefficients toward the identity link. Tune ridge on
    separate earlier folds only. Require both classes for logistic fits.
    """
    from scipy.optimize import minimize
    rows = _sample(scores, outcomes, target)
    if (type(ridge) not in (int, float) or not isfinite(ridge) or ridge <= 0
            or len({y for _, y in rows}) != 2):
        raise ValueError("Need positive ridge and both labels")
    result = {"isotonic": _pava(rows, target)}
    for name, features in (
        ("platt", lambda p: (logit(p), 1.0)),
        ("beta", lambda p: (log(p), -log1p(-p), 1.0)),
    ):
        design = [(features(p), y) for p, y in rows]
        identity = [1.] * (len(design[0][0])-1) + [0.]

        def objective(coeff):
            diff = coeff - identity
            loss = .5 * ridge * (diff @ diff)
            gradient = ridge * diff
            for x, y in design:
                z = coeff @ x
                loss += max(z, 0) - z*y + log1p(exp(-abs(z)))
                error = sigmoid(z)-y
                for j, v in enumerate(x):
                    gradient[j] += error*v
            return loss, gradient

        fit = minimize(objective, identity, jac=True, method="L-BFGS-B",
                       bounds=[(0., None)]*(len(identity)-1) + [(None, None)])
        if not fit.success or not isfinite(fit.fun):
            raise ValueError("Calibration fit failed")
        result[name] = sigmoid(float(fit.x @ features(target)))
    return result


def prior_sample(history, current):
    """Decided native probabilities, same contract and side, prior Pacific dates."""
    from .oos_audit import _groups, PACIFIC
    key = tuple(current[k] for k in ("league", "market_type", "model_id", "settlement_id"))
    if "model_version" in current:
        key += (current["model_version"],)
    event, side = current["event_id"], current["side"]
    sides = ("over", "under") if key[1] == "TOTAL" else ("home", "away")
    if (not all(isinstance(v, str) and v and v.strip() == v for v in
                (*key, event, current["snapshot_hash"])) or side not in sides
            or not valid_line(key[1], current.get("line")) or not valid(current["model_prob"])):
        raise ValueError("Invalid target")
    day = issue_clock(current)[0].astimezone(PACIFIC).date()
    groups, _ = _groups(history)
    return [(row["model_prob"], row["outcome"])
            for _, issued, resolved, row, _ in groups.get(key, {}).values()
            if row["event_id"] != event and row["side"] == side and issued < day and resolved < day]
