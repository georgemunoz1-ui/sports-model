"""Private research. Smoothed MV for the historical NBA/FBS score-law format."""
from dataclasses import dataclass
from functools import lru_cache
from math import erfc, pi, sqrt

import numpy as np


@dataclass(frozen=True)
class TiltResult:
    home: np.ndarray
    away: np.ndarray
    probability: np.ndarray
    requested_margin: float
    requested_total: float
    requested_total_variance: float
    achieved_margin: float
    achieved_total: float
    achieved_total_variance: float
    achieved_margin_variance: float
    achieved_cov_mt: float
    achieved_corr_mt: float
    covariance_identity_error: float
    cap: int
    tail_probability_bound: float
    coefficients: tuple[float, ...]


def _require(ok, label):
    if not ok:
        raise ValueError(label)


@lru_cache(maxsize=4)
def _lattice(cap):
    h, a = np.triu_indices(cap + 1, 1)
    home, away = np.r_[h, a], np.r_[a, h]
    home.flags.writeable = away.flags.writeable = False
    return home, away


def _solve(log_mass, features, target):
    """Minimize log Z(b) - b' target + 0.075 ||b||²."""
    def evaluate(b):
        logs = log_mass + features @ b
        top = logs.max()
        p = np.exp(logs - top)
        norm = p.sum()
        obj = top + np.log(norm) - target @ b + .075 * (b @ b)
        return obj, p / norm

    b = np.zeros(3)
    for _ in range(50):
        value, p = evaluate(b)
        mean = p @ features
        grad = mean - target + .15 * b
        if np.max(np.abs(grad)) < 1e-7:
            _require(np.isfinite(p).all() and (p > 0).all(), "LOST_SUPPORT")
            return b, p
        centered = features - mean
        hess = (centered.T * p) @ centered + .15 * np.eye(3)
        d = np.linalg.solve(hess, grad)
        for scale in (2. ** -i for i in range(32)):
            if evaluate(b - scale * d)[0] <= value - 1e-4 * scale * (grad @ d):
                b -= scale * d
                break
        else:
            raise ValueError("LINE_SEARCH")
    raise ValueError("NONCONVERGENCE")


def _tail_bound(cap, center, precision, home, away):
    """Bound probability of either score above cap for this tilted infinite lattice.

    The radial Gaussian using the minimum precision eigenvalue dominates
    the unnormalized tilted kernel. Bound each missing half-plane by an
    integral in its tail axis times 1 + the full integral in the other.
    The retained untied partition is a lower bound for the true partition.
    """
    eig = np.linalg.eigvalsh(precision)[0]
    _require(eig > 0 and np.isfinite(eig), "NONNORMALIZABLE")
    _require(np.isfinite(center).all() and max(center) < cap, "CENTER_OUTSIDE")
    tail = sum(erfc((cap - u) * sqrt(eig / 2)) for u in center)
    tail *= sqrt(pi / (2 * eig)) * (1 + sqrt(2 * pi / eig))
    x, y = home - center[0], away - center[1]
    q = precision[0, 0]*x*x + 2*precision[0, 1]*x*y + precision[1, 1]*y*y
    z = np.exp(-.5*q).sum()
    _require(np.isfinite(z) and z > 0, "PARTITION")
    return float(tail/z)


def smoothed_mv(league, home, away, weights, *, net, points, variance_ratio_target, cap=None):
    """Receive only Lagged Lab outcomes/mass and the three frozen MV fit values.

    Base moments parameterize a discrete Gaussian. The likelihood is conditioned
    on an unequal score. This approximates settled games without modeling OT.
    """
    _require(league in ('NBA', 'FBS'), 'UNSUPPORTED_LEAGUE')
    if cap is None:
        cap = 240 if league == 'NBA' else 180
    _require(type(cap) is int and 1 <= cap <= 512, 'CAP')
    h, a, w = map(np.asarray, (home, away, weights))
    _require(h.shape == a.shape == w.shape and h.ndim == 1 and len(w) >= 3, "SHAPE")
    _require(all(v.dtype.kind in 'iuf' for v in (h, a, w)), 'BAD_TYPE')
    h, a, w = [v.astype(float) for v in (h, a, w)]
    _require(np.isfinite([h, a, w]).all() and (w > 0).all() and abs(w.sum()-1) < 1e-9, 'MASS')
    _require(all(np.all((v >= 0) & (v <= cap) & (v % 1 == 0)) for v in (h, a))
             and np.all(h != a), 'SCORE_SUPPORT')
    _require(len(np.unique(h*(cap+1)+a)) == len(h), 'DUPLICATE_PAIR')
    _require(all(isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool)
                 and np.isfinite(v) for v in (net, points, variance_ratio_target)), 'TARGET_TYPE')
    _require(abs(net) <= points and points + abs(net) <= 2*cap and
             1 <= points <= 2*cap-1 and .65 <= variance_ratio_target <= 1.5, 'TARGET')
    w = w / w.sum()
    mu = np.array([w @ h, w @ a])
    dev = np.c_[h, a] - mu
    cov = (dev.T * w) @ dev
    _require(np.linalg.eigvalsh(cov)[0] > 1e-8, 'SINGULAR_BASE')
    prec = np.linalg.solve(cov, np.eye(2))
    direction = np.array([[1., -1.], [1., 1.]])
    center = direction @ mu
    sd = np.sqrt(np.diag(direction @ cov @ direction.T))
    dm, dt = (np.array([net, points])-center)/sd
    target = np.array([dm, dt, (variance_ratio_target-1+dt**2)/sqrt(2)])
    hh, aa = _lattice(cap)
    M, T = hh-aa, hh+aa
    x, y = hh-mu[0], aa-mu[1]
    log_mass = -.5*(prec[0, 0]*x*x + 2*prec[0, 1]*x*y + prec[1, 1]*y*y)
    zm, zt = (M-center[0])/sd[0], (T-center[1])/sd[1]
    features = np.c_[zm, zt, (zt*zt-1)/sqrt(2)]
    b, p = _solve(log_mass, features, target)
    tilted = prec - (sqrt(2)*b[2]/sd[1]**2)*np.ones((2, 2))
    _require(np.linalg.eigvalsh(tilted)[0] > 0, 'NONNORMALIZABLE')
    loc = mu + np.linalg.solve(tilted, direction.T @ (b[:2]/sd))
    bound = _tail_bound(cap, loc, tilted, hh, aa)
    _require(bound <= 1e-8, 'EXCESS_TAIL')
    _require(abs(p.sum()-1) < 1e-10 and np.all((M-T)%2 == 0), 'JOINT')
    mm, tt = p @ M, p @ T
    vm, vt = p @ ((M-mm)**2), p @ ((T-tt)**2)
    c = p @ ((M-mm)*(T-tt))
    err = abs(c - (p @ ((hh-p@hh)**2) - p @ ((aa-p@aa)**2)))
    _require(vm > 0 and vt > 0 and err < 1e-8, 'COVARIANCE')
    corr = c/sqrt(vm*vt)
    _require(abs(corr) < 1+1e-10, 'CORRELATION')
    p.flags.writeable = False
    return TiltResult(hh, aa, p, float(net), float(points), float(sd[1]**2*variance_ratio_target),
                      float(mm), float(tt), float(vt), float(vm), float(c), float(corr), float(err),
                      cap, bound, tuple(map(float, b)))
