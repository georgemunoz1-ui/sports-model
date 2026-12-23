"""Track D research diagnostics. No selection, promotion, or registry writes.

All probabilities and thresholds are fractions. A threshold grid is a historical
sensitivity analysis only. It cannot replace the inclusive 12 pp quarantine.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from math import fsum, isfinite, sqrt
from statistics import NormalDist
from typing import Optional

_QUARANTINE = 0.12


class _Diagnostic:
    __slots__ = ()

    @property
    def qualifies(self):
        return False

    @property
    def action_authority(self):
        return False

    @property
    def official_units(self):
        return 0


def _number(x):
    return type(x) in (int, float) and -1e308 <= x <= 1e308 and isfinite(x)


def _prob(x):
    return _number(x) and 0 <= x <= 1


def _reaches(gap, threshold):
    # Conservative at binary rounding boundaries such as 0.7 - 0.58.
    return gap >= threshold - 1e-15


def optimal_select_decision(model_prob, market_prob, tau_star, model_skill=0.0):
    """Legacy-shaped audit for probabilities already on an identical side.

    tau_star is checked for validity only. It cannot determine eligibility.
    """
    if not _prob(tau_star) or tau_star <= 0:
        return "SKIP_INVALID_THRESHOLD"
    if not _prob(model_prob) or not _prob(market_prob):
        return "SKIP_INVALID_PROB"
    if _reaches(abs(model_prob - market_prob), _QUARANTINE):
        return "SKIP_QUARANTINE"
    if not _number(model_skill) or not 0 < model_skill <= 1:
        return "SKIP_NO_SKILL"
    return "SHADOW_ONLY"


@dataclass(frozen=True, slots=True)
class Contract:
    event_id: str
    league: str
    product: str
    side: str
    line: Optional[float]
    settlement_id: str


@dataclass(frozen=True, slots=True)
class TrainingObservation:
    """A settled binary score. Exclude voids and pushes before this boundary.

    Both probabilities must use the same conditional-on-decision convention.
    The caller must source-verify contracts and clocks before constructing rows.
    """
    model: Contract
    market: Contract
    model_id: str
    model_prob: float
    market_prob: float
    outcome: int
    captured_at: datetime
    issued_at: datetime
    starts_at: datetime
    settled_at: datetime


def _utc(t):
    if not isinstance(t, datetime) or t.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return t.astimezone(timezone.utc)


def _text(x):
    return type(x) is str and bool(x.strip()) and x == x.strip()


def _check_contract(c):
    if type(c) is not Contract or not all(_text(x) for x in (
        c.event_id, c.league, c.settlement_id, c.product, c.side
    )):
        raise ValueError("contract identity")
    sides = {"ML": ("HOME", "AWAY"), "ATS": ("HOME", "AWAY"), "TOTAL": ("OVER", "UNDER")}
    if c.side not in sides.get(c.product, ()):
        raise ValueError("product or side")
    if c.product == "ML":
        if c.line is not None:
            raise ValueError("moneyline has no handicap")
    elif not _number(c.line) or (c.product == "TOTAL" and c.line <= 0):
        raise ValueError("line")


@dataclass(frozen=True, slots=True)
class ThresholdDiagnostic(_Diagnostic):
    tau_star: Optional[float]
    n_selected: int
    train_brier_gain: Optional[float]
    rejected_because: Optional[str]


def grid_search_tau(rows, *, candidates, registered_at, cutoff, min_n=30):
    """Evaluate a predeclared grid inside a training fold only.

    The cutoff is the first excluded time. Fail on late labels instead of
    silently dropping them. The candidate grid must predate the first label.
    Training gains have no inferential interval.
    """
    grid = tuple(candidates)
    if not grid or not all(_prob(t) and 0 < t <= _QUARANTINE for t in grid):
        raise ValueError("invalid or quarantine-relaxing grid")
    if type(min_n) is not int or min_n < 30:
        raise ValueError("minimum training count")
    registered, end = _utc(registered_at), _utc(cutoff)
    if registered >= end:
        raise ValueError("grid registration must precede cutoff")
    values = {}
    cells = set()
    for r in rows:
        if type(r) is not TrainingObservation:
            raise ValueError("game-level observation required")
        _check_contract(r.model)
        _check_contract(r.market)
        c = r.model
        if c != r.market or c.event_id in values or not _text(r.model_id):
            raise ValueError("unmatched contract or duplicate event")
        if not (_utc(r.captured_at) < _utc(r.issued_at) < _utc(r.starts_at)
                < _utc(r.settled_at) < end and registered < _utc(r.settled_at)):
            raise ValueError("training chronology")
        cells.add((c.league, c.product, c.settlement_id, r.model_id))
        if len(cells) != 1:
            raise ValueError("mixed training cells")
        p, q, y = r.model_prob, r.market_prob, r.outcome
        if not (_prob(p) and _prob(q) and type(y) is int and y in (0, 1)):
            raise ValueError("binary settlement or probability")
        values[c.event_id] = (abs(p - q), (q - y)**2 - (p - y)**2)
    best = None
    for tau in sorted(set(grid)):
        gains = [gain for gap, gain in values.values() if not _reaches(gap, tau)]
        if len(gains) >= min_n:
            avg = fsum(gains) / len(gains)
            if best is None or avg > best.train_brier_gain:
                best = ThresholdDiagnostic(tau, len(gains), avg, None)
    if best is None:
        return ThresholdDiagnostic(None, 0, None, "INSUFFICIENT_TRAINING")
    if best.train_brier_gain <= 0:
        return ThresholdDiagnostic(None, best.n_selected, best.train_brier_gain, "NO_TRAIN_GAIN")
    return best


@dataclass(frozen=True, slots=True)
class CellPosterior:
    """Externally estimated Normal skill posterior, never an e-value."""
    cell_id: str
    n_picks: int
    skill_mean: float
    skill_var: float


@dataclass(frozen=True, slots=True)
class VOIResult(_Diagnostic):
    cell_id: str
    voi: float
    p_good: float


def compute_voi(cell, *, obs_variance):
    """Expected reduction of squared estimation error after one observation.

    Under independent Normal measurement noise this is v - v*r/(v+r).
    This loss targets estimation precision for data collection. No approval
    decision, evidence budget, or posterior is inferred from an e-value.
    """
    if (type(cell) is not CellPosterior or not _text(cell.cell_id)
            or type(cell.n_picks) is not int or cell.n_picks <= 0
            or not _number(cell.skill_mean) or not -1 <= cell.skill_mean <= 1
            or not _number(cell.skill_var) or cell.skill_var <= 0
            or not _number(obs_variance) or obs_variance <= 0):
        raise ValueError("positive observed sample, finite skill and positive variances required")
    v = cell.skill_var
    p_good = NormalDist().cdf(cell.skill_mean / sqrt(v))
    return VOIResult(cell.cell_id, v / (1 + obs_variance / v), p_good)


def allocate_observations(cells, budget, *, obs_variance):
    """One observation per distinct cell at most, then update and rerank."""
    if type(budget) is not int or budget < 0:
        raise ValueError("invalid observation budget")
    ranked = [compute_voi(c, obs_variance=obs_variance) for c in cells]
    if len({r.cell_id for r in ranked}) != len(ranked):
        raise ValueError("duplicate cell")
    return tuple(sorted(ranked, key=lambda r: (-r.voi, r.cell_id))[:budget])


@dataclass(frozen=True, slots=True)
class GateDiagnostic(_Diagnostic):
    failures: tuple[str, ...]

    @property
    def all_conditions_met(self):
        return not self.failures


def gate_diagnostic(n_picks, n_games, bh_pass, lambda_ci_lo, brier_d_ci_hi):
    """Display only. Real qualification requires the independent OOS registry."""
    if (type(n_picks) is not int or type(n_games) is not int
            or not 0 <= n_games <= n_picks or type(bh_pass) is not bool
            or not _number(lambda_ci_lo) or not -1 <= lambda_ci_lo <= 1
            or not _number(brier_d_ci_hi) or not -1 <= brier_d_ci_hi <= 1):
        raise ValueError("invalid gate evidence")
    checks = (("n_picks", n_picks >= 200), ("n_games", n_games >= 100),
              ("bh_pass", bh_pass), ("lambda_ci_lo", lambda_ci_lo > 0),
              ("brier_d_ci_hi", brier_d_ci_hi < 0))
    return GateDiagnostic(tuple(name for name, passed in checks if not passed))
