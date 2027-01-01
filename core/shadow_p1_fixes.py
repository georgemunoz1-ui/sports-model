"""
core/shadow_p1_fixes.py — Shadow-only, market-blind fixes for:
  1. NBA probability allocation (expanding-window margin-slope shrinkage + total-preserving tilt)
  2. CFB totals regularization tradeoff (exact LOO-CV with Huberized tail protection)

Governance:
  - Strictly NO_MARKET_INPUTS (uses only completed prior-window scores/predictions).
  - Read-only shadow challengers; does not alter Lab, MV, or production fitters.
  - Bounds ([0.55, 1.05] for gamma; [6.0, 24.0] for lambda) were informed by the
    Dec 21 historical backtest and Dec 26 audit; they are frozen going forward
    for prospective charter evaluation, not blind to the prior historical screen.
"""
from __future__ import annotations

from dataclasses import dataclass
import numpy as np


class ShadowFixError(ValueError):
    """Fail-closed error for invalid inputs or infeasible/unconverged tilts."""


from .verified_archive import Archive, Record, digest, canonical, EMBARGO
from .exact_tilt import smoothed_exact

PARENTS = ("mean_variance",)


def require(ok, code):
    if not ok:
        raise ShadowFixError(code)


@dataclass(frozen=True)
class Coeff:
    n:int
    alpha:float
    gamma:float
    raw_intercept:float
    raw_slope:float
    history:str

def _regression(x,y):
    """Joint OLS with 50 identity pseudo-games. Caller must verify the history."""
    x=np.asarray(x,float);y=np.asarray(y,float)
    require(x.ndim==1 and x.shape==y.shape and len(x)>=24 and np.isfinite([x,y]).all(),'BAD_SAMPLE')
    d=x-x.mean()
    require(np.isfinite(d@d) and d@d>1e-9,'DEGENERATE')
    b=float(d@(y-y.mean())/(d@d));a=float(y.mean()-b*x.mean())
    require(np.isfinite([a,b]).all(), 'BAD_COEFFICIENTS')
    k=len(x)/(len(x)+50.)
    g=float(np.clip(1+k*(b-1),.55,1.05))
    # Penalized mean residual: a = k (mean(y) - g mean(x)), including bound solutions.
    return float(k*(y.mean()-g*x.mean())),g,a,b

def fit_nba_margin_shrinkage(archive,parent,target=None,prior=None):
    """Prior is checked against all and only independently rebuilt eligible records.

    Upper clip permits at most 5 percent amplification. No CBB transfer or live use.
    Refuse raw prediction arrays. Return None on fewer than 24 prior forecasts.
    """
    require(type(archive) is Archive and type(parent) is str and type(target) is str and parent in PARENTS and (parent,target) in archive.vetted,'BAD_TARGET')
    expected=archive.history(parent,target);cut=archive.vetted[parent,target].cutoff
    require(type(prior) is tuple,'UNVERIFIED_ROWS')
    seen=set()
    for r in prior:
        require(type(r) is Record and (r.league,r.market,r.parent)==('NBA','margin',parent),'WRONG_SCOPE')
        require(r.event not in seen and r.event!=target,'OVERLAP')
        seen.add(r.event)
        require(r.event not in r.training,'IN_SAMPLE')
        require(r.start.utcoffset() is not None and r.cutoff.utcoffset() is not None,'NAIVE_CLOCK')
        require(r.cutoff<r.start and r.start+EMBARGO<cut,'PRIOR_NOT_AVAILABLE')
        require(archive.vetted.get((parent,r.event))==r,'UNVERIFIED_OOS_RECORD')
    require(prior==expected,'INCOMPLETE_OR_REORDERED')
    if len(prior)<24:return None
    a,g,raw_a,raw_b=_regression([r.predicted for r in prior],[r.observed for r in prior])
    pin=digest(canonical([dict(event=r.event,history=r.history_sha,law=r.law_sha,parent=parent,
                               observed=r.observed,predicted=r.predicted) for r in prior]))
    return Coeff(len(prior),a,g,raw_a,raw_b,pin)

def tilt_joint_law_total_priority(
    home_scores, away_scores, base_probs, target_margin, target_total,
    target_total_var, max_iter=60, tol=1e-6,
):
    """NBA v2.1. Use the RETURNED home and away indices for settlement.

    Returned support is an untied integer lattice, not the original empirical
    pairs. Achieved moments, covariance and a discarded-tail bound are recorded.
    """
    try:
        return smoothed_exact("NBA", home_scores, away_scores, base_probs,
                              target_margin=target_margin, target_total=target_total,
                              target_total_var=target_total_var, max_iter=max_iter, tol=tol)
    except (ValueError, TypeError, ArithmeticError, np.linalg.LinAlgError) as e:
        raise ShadowFixError(str(e)) from e


def _huber(r: np.ndarray, delta: float) -> np.ndarray:
    a = np.abs(r)
    return np.where(a <= delta, 0.5 * a * a, delta * (a - 0.5 * delta))


def fit_fbs_loo(
    Z_teams: np.ndarray,
    y_totals: np.ndarray,
    lambda_grid: np.ndarray | None = None,
    huber_delta: float = 14.0,
):
    """
    Training-only exact Leave-One-Out CV for paired-team FBS totals ridge.
    Default grid [6.0, 24.0] is post-Dec-21-informed (bounded away from the
    5.87 MoM collapse) and frozen going forward.
    """
    Z = np.asarray(Z_teams, dtype=np.float64)
    y = np.asarray(y_totals, dtype=np.float64)
    if Z.ndim != 2 or y.ndim != 1 or Z.shape[0] != y.shape[0] or Z.shape[0] < 2:
        raise ShadowFixError("INVALID_LOO_SHAPES")
    if not np.isscalar(huber_delta) or isinstance(huber_delta, (str, bool)) or huber_delta <= 0.0 or not np.isfinite(huber_delta):
        raise ShadowFixError(f"INVALID_HUBER_DELTA: {huber_delta}")

    require(np.isfinite(Z).all() and np.isfinite(y).all(), 'NONFINITE_DATA')
    require(np.isin(Z,[0.,1.]).all() and (Z.sum(axis=1)==2).all(), 'PAIR_DESIGN')
    y_mean = float(np.mean(y))
    yc = y - y_mean
    Zc = Z - np.mean(Z, axis=0, keepdims=True)

    U, s, Vt = np.linalg.svd(Zc, full_matrices=False)
    s2 = s * s
    Uty = U.T @ yc

    if lambda_grid is None:
        lambda_grid = np.geomspace(6.0, 24.0, 19)

    lambda_grid = np.asarray(lambda_grid, dtype=float)
    require(lambda_grid.ndim == 1 and lambda_grid.size > 0 and
            np.isfinite(lambda_grid).all() and (lambda_grid >= 6.).all() and
            (lambda_grid <= 24.).all() and (np.diff(lambda_grid)>0).all(), 'GRID')
    losses = {}
    best_lam = float(lambda_grid[0])
    best_loss = np.inf

    for lam in lambda_grid:
        shrink = s2 / (s2 + lam)
        # Centering does not remove the unpenalized intercept's leverage.
        h_diag = 1.0 / len(y) + (U * U) @ shrink
        y_hat = U @ (shrink * Uty)
        resid = yc - y_hat
        denom = 1.0 - h_diag
        require(np.min(denom) > 1e-10, 'LOO_LEVERAGE')
        loo_resid = resid / denom
        loss = float(np.mean(_huber(loo_resid, delta=huber_delta)))
        require(np.isfinite(loss),'NONFINITE_LOSS')
        losses[float(lam)] = loss
        if loss < best_loss:
            best_loss = loss
            best_lam = float(lam)

    coef = Vt.T @ ((s / (s2 + best_lam)) * Uty)
    intercept = y_mean - float(np.mean(Z, axis=0) @ coef)
    require(np.isfinite(coef).all() and np.isfinite(intercept),'NONFINITE_FIT')
    return best_lam, coef, intercept, losses


def select_fbs_lambda_loo(Z_teams, y_totals, lambda_grid=None, huber_delta=14.0):
    """Compatibility interface. fit_fbs_loo also exposes all training losses."""
    return fit_fbs_loo(Z_teams, y_totals, lambda_grid, huber_delta)[:3]


def sweep_fbs_huber_delta(
    Z_teams: np.ndarray,
    y_totals: np.ndarray,
    deltas: tuple[float, ...] = (8.0, 11.0, 14.0, 18.0, 24.0),
    lambda_grid: np.ndarray | None = None,
) -> dict[float, float]:
    """Diagnostic helper: report lambda*(delta) across a small delta grid before freezing delta."""
    return {
        float(d): select_fbs_lambda_loo(Z_teams, y_totals, lambda_grid=lambda_grid, huber_delta=float(d))[0]
        for d in deltas
    }
