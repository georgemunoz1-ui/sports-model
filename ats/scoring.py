"""ATS probability scoring: unconditional and conditional bases, benchmarks, rewards.

Four independent evaluation dimensions with PILOT weights (configurable, but
NEVER silently redistributed — a model missing an eligible margin distribution
or a comparable closing quote gets an explicit ``None`` plus a reason, not a
renormalized weight):

    PILOT_WEIGHTS = {"settlement_brier": 0.35, "settlement_log_loss": 0.30,
                     "margin_crps": 0.20, "clv": 0.15}

SIMULATED_ROI is tracked separately and is never mixed into the composite.

Basis rule (docs/MARGIN_INTEGRATION_20261021.md, "Push-excluded evaluation"):
either score full settlement states on ALL games unconditionally, or use
conditional ex-push probabilities with explicit denominators — never mix
unconditional probabilities into push-excluded scoring.  Every score this
module returns therefore NAMES its basis ("UNCONDITIONAL_THREE_STATE",
"CONDITIONAL_NON_PUSH", "UNDEFINED_ALL_PUSH", "UNAVAILABLE_SPLIT_HANDICAP",
"EXCLUDED_REALIZED_PUSH").

Scalar log-loss semantics match harness/grade_ledger.logloss: natural log,
probabilities clipped to [eps, 1 - eps] with eps = 1e-6, loss returned as a
POSITIVE number.  LOG_LOSS_50 = -ln(0.5) = 0.6931471805599453 is the correct
benchmark for a binary 50% forecast (natural logs — NOT 0.5).
"""
from __future__ import annotations

import math

PILOT_WEIGHTS = {
    "settlement_brier": 0.35,
    "settlement_log_loss": 0.30,
    "margin_crps": 0.20,
    "clv": 0.15,
}

LOG_LOSS_50 = -math.log(0.5)  # 0.6931471805599453

THREE_STATE = ("COVER", "PUSH", "LOSS")
BINARY_STATE = ("COVER", "LOSS")

BASIS_UNCONDITIONAL = "UNCONDITIONAL_THREE_STATE"
BASIS_CONDITIONAL = "CONDITIONAL_NON_PUSH"
BASIS_ALL_PUSH = "UNDEFINED_ALL_PUSH"
BASIS_SPLIT = "UNAVAILABLE_SPLIT_HANDICAP"
BASIS_REALIZED_PUSH = "EXCLUDED_REALIZED_PUSH"


def _prob(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"PROBABILITY_INVALID: {name}={value!r} must be a finite number in [0, 1]")
    value = float(value)
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise ValueError(f"PROBABILITY_INVALID: {name}={value!r} must be a finite number in [0, 1]")
    return value


def _finite(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"FINITE_NUMBER_REQUIRED: {name}={value!r}")
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"FINITE_NUMBER_REQUIRED: {name}={value!r}")
    return value


def _one_hot(result):
    if result not in THREE_STATE:
        raise ValueError(f"RESULT_INVALID: {result!r} must be one of {THREE_STATE}")
    return tuple(1.0 if result == state else 0.0 for state in THREE_STATE)


def brier_three(p_cover, p_push, p_loss, result):
    """UNCONDITIONAL three-state Brier: sum of (p_i - y_i)^2 over COVER/PUSH/LOSS.

    Always defined; realized pushes are included as their own outcome.
    """
    probs = (_prob(p_cover, "p_cover"), _prob(p_push, "p_push"), _prob(p_loss, "p_loss"))
    outcome = _one_hot(result)
    return sum((p - y) ** 2 for p, y in zip(probs, outcome))


def conditional_binary(p_cover, p_push, p_loss, *, split_handicap=False):
    """Conditional ex-push cover probability p_cover / (1 - p_push), with named basis.

    Returns (p, "CONDITIONAL_NON_PUSH"); (None, "UNDEFINED_ALL_PUSH") when
    1 - p_push == 0; (None, "UNAVAILABLE_SPLIT_HANDICAP") when the
    probabilities carry half-states (split/quarter handicap).
    """
    p_cover = _prob(p_cover, "p_cover")
    p_push = _prob(p_push, "p_push")
    _prob(p_loss, "p_loss")
    if split_handicap:
        return None, BASIS_SPLIT
    denominator = 1.0 - p_push
    if denominator == 0.0:
        return None, BASIS_ALL_PUSH
    return p_cover / denominator, BASIS_CONDITIONAL


def _binary_outcome(result_ex_push):
    if result_ex_push not in BINARY_STATE:
        raise ValueError(f"RESULT_INVALID: {result_ex_push!r} must be one of {BINARY_STATE}")
    return 1.0 if result_ex_push == "COVER" else 0.0


def brier_binary(p, result_ex_push):
    """Binary Brier (p - y)^2 on a push-excluded result in {"COVER", "LOSS"}."""
    p = _prob(p, "p")
    y = _binary_outcome(result_ex_push)
    return (p - y) ** 2


def log_loss_binary(p, result_ex_push, eps=1e-6):
    """POSITIVE binary log loss -ln(clipped p_realized), natural log.

    Clipping matches harness/grade_ledger.logloss: p clipped to [eps, 1-eps].
    """
    p = _prob(p, "p")
    y = _binary_outcome(result_ex_push)
    if isinstance(eps, bool) or not isinstance(eps, (int, float)) or not 0.0 < float(eps) < 0.5:
        raise ValueError(f"EPS_INVALID: {eps!r} must be in (0, 0.5)")
    eps = float(eps)
    clipped = min(1.0 - eps, max(eps, p))
    return -(y * math.log(clipped) + (1.0 - y) * math.log(1.0 - clipped))


def matched_reward(agent_loss, benchmark_loss):
    """benchmark_loss - agent_loss; positive means the agent beat the benchmark."""
    return _finite(benchmark_loss, "benchmark_loss") - _finite(agent_loss, "agent_loss")


def matched_brier_reward(agent_p, result_ex_push, benchmark_p=0.5):
    """brier(benchmark_p, y) - brier(agent_p, y); positive means agent beat benchmark.

    Against the 50% baseline (brier(0.5, y) == 0.25) this reproduces the doc's
    illustrative table: p=0.55 -> +0.0475/-0.0525, p=0.60 -> +0.09/-0.11,
    p=0.70 -> +0.16/-0.24, p=0.80 -> +0.21/-0.39, p=0.90 -> +0.24/-0.56,
    p=0.95 -> +0.2475/-0.6525, p=0.50 -> 0.0 (cover/loss respectively).
    """
    _prob(benchmark_p, "benchmark_p")
    return brier_binary(benchmark_p, result_ex_push) - brier_binary(agent_p, result_ex_push)


def score_claim_probabilities(p_cover, p_push, p_loss, result, *, split_handicap=False):
    """Score one settled claim, naming the basis of every number returned.

    The unconditional three-state Brier is always defined (pushes included).
    The conditional block only carries scores when an ex-push probability is
    defined AND the realized result is not a push; otherwise the basis string
    says exactly why the conditional scores are None.
    """
    unconditional = brier_three(p_cover, p_push, p_loss, result)
    p_cond, basis = conditional_binary(p_cover, p_push, p_loss, split_handicap=split_handicap)
    brier = log_loss = None
    if result == "PUSH":
        # Realized pushes are dropped from the conditional sample, explicitly.
        p_cond, basis = None, BASIS_REALIZED_PUSH
    elif p_cond is not None:
        brier = brier_binary(p_cond, result)
        log_loss = log_loss_binary(p_cond, result)
    return {
        "unconditional_brier": unconditional,
        "unconditional_basis": BASIS_UNCONDITIONAL,
        "conditional": {"p": p_cond, "basis": basis, "brier": brier, "log_loss": log_loss},
        "log_loss_benchmark": LOG_LOSS_50,
    }


def distribution_crps(pmf, observed_margin):
    """Discrete CRPS of an integer margin PMF: E|X - y| - 0.5 * E|X - X'|.

    Implemented directly from the pmf dict (independent of D.score).  Example:
    pmf {1: 0.5, 2: 0.5}, y = 1 -> E|X-y| = 0.5, E|X-X'| = 0.5 -> CRPS 0.25.
    Unlike log loss, CRPS stays finite when the observed outcome has zero mass.
    """
    if not isinstance(pmf, dict) or not pmf:
        raise ValueError("PMF_INVALID: pmf must be a non-empty dict of int -> probability")
    support, masses = [], []
    for value, mass in pmf.items():
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"PMF_INVALID: support point {value!r} must be an int")
        masses.append(_finite(mass, f"pmf[{value!r}]"))
        if masses[-1] < 0.0:
            raise ValueError(f"PMF_INVALID: negative mass at {value!r}")
        support.append(value)
    total = sum(masses)
    if not math.isclose(total, 1.0, rel_tol=0.0, abs_tol=1e-9):
        raise ValueError(f"PMF_INVALID: total mass {total!r} must equal 1.0")
    if isinstance(observed_margin, bool) or not isinstance(observed_margin, int):
        raise ValueError(f"OBSERVED_MARGIN_INVALID: {observed_margin!r} must be an int")
    first = sum(m * abs(x - observed_margin) for x, m in zip(support, masses))
    second = 0.0
    for x_i, m_i in zip(support, masses):
        for x_j, m_j in zip(support, masses):
            second += m_i * m_j * abs(x_i - x_j)
    return first - 0.5 * second


def weighted_composite(components, weights=None):
    """Weighted mean over the PRESENT components, with explicit disclosure.

    Missing components (None or absent) are excluded and the remaining weights
    renormalized — never silently: the returned dict reports exactly what
    happened via "used" (renormalized weights, summing to 1.0), "renormalized"
    and "missing".
    """
    if weights is None:
        weights = PILOT_WEIGHTS
    if not isinstance(weights, dict) or not weights:
        raise ValueError("WEIGHTS_INVALID: weights must be a non-empty dict")
    clean_weights = {}
    for name, weight in weights.items():
        clean_weights[name] = _finite(weight, f"weights[{name!r}]")
        if clean_weights[name] < 0.0:
            raise ValueError(f"WEIGHTS_INVALID: negative weight for {name!r}")
    if sum(clean_weights.values()) <= 0.0:
        raise ValueError("WEIGHTS_INVALID: weights must have positive total mass")
    if not isinstance(components, dict):
        raise ValueError("COMPONENTS_INVALID: components must be a dict of name -> float|None")
    unknown = set(components) - set(clean_weights)
    if unknown:
        raise ValueError(f"COMPONENT_UNKNOWN: {sorted(unknown)!r} have no weight")
    used_raw, missing = {}, []
    for name, weight in clean_weights.items():
        value = components.get(name)
        if value is None:
            missing.append(name)
        else:
            used_raw[name] = (weight, _finite(value, f"components[{name!r}]"))
    total_weight = sum(weight for weight, _ in used_raw.values())
    if total_weight <= 0.0:
        return {"composite": None, "used": {}, "renormalized": bool(missing),
                "missing": sorted(missing),
                "reason": "NO_COMPONENTS_AVAILABLE" if not used_raw else "ZERO_WEIGHT_COMPONENTS"}
    used = {name: weight / total_weight for name, (weight, _) in used_raw.items()}
    composite = sum(used[name] * value for name, (_, value) in used_raw.items())
    return {"composite": composite, "used": used, "renormalized": bool(missing),
            "missing": sorted(missing)}
