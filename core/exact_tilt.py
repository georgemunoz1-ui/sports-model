"""Private exact three-moment comparison. Zero ridge, with explicit fit refusals.

This solver is distinct from the fixed-0.15 historical support experiment.
"""
from math import sqrt

import numpy as np

if __package__:
    from .smoothed_tilt import TiltResult, _lattice, _require, _tail_bound
else:
    from smoothed_tilt import TiltResult, _lattice, _require, _tail_bound


def _source(home, away, weights, cap):
    h, a, w = map(np.asarray, (home, away, weights))
    _require(h.shape == a.shape == w.shape and h.ndim == 1 and len(w) >= 3, 'SHAPE')
    _require(all(v.dtype.kind in 'iuf' for v in (h, a, w)), 'BAD_TYPE')
    h, a, w = [v.astype(float) for v in (h, a, w)]
    _require(np.isfinite([h, a, w]).all() and (w > 0).all() and abs(w.sum()-1) < 1e-9, 'MASS')
    _require(all(np.all((v >= 0) & (v <= cap) & (v % 1 == 0)) for v in (h, a))
             and np.all(h != a), 'SCORE_SUPPORT')
    _require(len(np.unique(h*(cap+1)+a)) == len(h), 'DUPLICATE_PAIR')
    w = w / w.sum()
    mu = np.array([w @ h, w @ a])
    dev = np.c_[h, a] - mu
    cov = (dev.T * w) @ dev
    _require(np.linalg.eigvalsh(cov)[0] > 1e-8, 'SINGULAR_BASE')
    return mu, cov


def _exact_projection(log_base, X, tol, scales, max_iter):
    """Minimize log normalizer for features centered at the requested moments."""
    def evaluate(theta):
        logits = log_base + X @ theta
        top = logits.max()
        mass = np.exp(logits-top)
        z = mass.sum()
        return top + np.log(z), mass/z

    theta = np.zeros(3)
    for i in range(max_iter+1):
        value, p = evaluate(theta)
        grad = p @ X
        if np.max(np.abs(grad) * scales) < tol*.5:
            _require(np.isfinite(p).all() and (p>0).all(), 'LOST_SUPPORT')
            return theta, p
        _require(i < max_iter, 'NONCONVERGENCE')
        Y = X - grad
        hessian = (Y.T * p) @ Y
        _require(np.linalg.eigvalsh(hessian)[0] > 1e-12, 'SINGULAR_PROJECTOR')
        step = np.linalg.solve(hessian, grad)
        decrement = grad @ step
        for j in range(35):
            scale = .5**j
            proposal = theta - scale*step
            candidate, weights = evaluate(proposal)
            # Guard rounding when the Newton decrement is below objective precision.
            if candidate <= value - 1e-4*scale*decrement or (
                    abs(candidate-value) <= 1e-13 and
                    np.linalg.norm(weights @ X) < .9*np.linalg.norm(grad)):
                theta = proposal
                break
        else:
            raise ValueError('LINE_SEARCH')
    raise ValueError('NONCONVERGENCE')


def smoothed_exact(league, home, away, weights, *, target_margin, target_total, target_total_var,
                   cap=None, tol=1e-6, max_iter=60):
    """Match E[M], E[T] and Var[T] to absolute tol on a truncated integer grid.

    Input scores and weights define only the base Gaussian kernel. This function
    accepts no prices. All dimensions of the returned law are for the same event.
    Coefficients multiply centered margin, centered total and centered squared
    total, scaled by the base SDs and sqrt(2) times base total variance.
    """
    _require(league in ('NBA','FBS'), 'UNSUPPORTED_LEAGUE')
    if cap is None:
        cap = 240 if league=='NBA' else 180
    _require(type(cap) is int and 1 <= cap <= 512, 'CAP')
    _require(all(isinstance(v, (int, float, np.integer, np.floating)) and
                 not isinstance(v, bool) and np.isfinite(v)
                 for v in (target_margin, target_total, target_total_var, tol)), 'TARGET_TYPE')
    _require(0 < tol <= 1e-6 and type(max_iter) is int and 1 <= max_iter <= 200, 'SOLVER_OPTIONS')
    m,t,v = map(float, (target_margin,target_total,target_total_var))
    _require(1 < t < 2*cap-1 and abs(m) < min(t, 2*cap-t) and
             (t%1)*(1-t%1) < v < (2*cap-1-t)*(t-1), 'INFEASIBLE_TARGET')
    mu, cov = _source(home,away,weights,cap)
    Q = np.linalg.solve(cov,np.eye(2))
    L = np.array([[1.,-1.],[1.,1.]])
    sm,st = np.sqrt(np.diag(L @ cov @ L.T))
    scales = np.array([sm, st, sqrt(2)*st**2])
    h,a = _lattice(cap)
    M,T = h-a,h+a
    x,y = h-mu[0],a-mu[1]
    log_base = -.5*(Q[0,0]*x*x+2*Q[0,1]*x*y+Q[1,1]*y*y)
    X = np.c_[M-m, T-t, (T-t)**2-v] / scales
    theta,p = _exact_projection(log_base,X,tol,scales,max_iter)
    q = theta/scales
    precision = Q - 2*q[2]*np.ones((2,2))
    _require(np.linalg.eigvalsh(precision)[0] > 0, 'NONNORMALIZABLE')
    shift = L.T @ np.array([q[0], q[1]+2*q[2]*(mu.sum()-t)])
    center = mu + np.linalg.solve(precision,shift)
    bound = _tail_bound(cap,center,precision,h,a)
    _require(bound <= 1e-8, 'EXCESS_TAIL')
    _require(abs(p.sum()-1) < 1e-10 and np.all((M-T)%2==0), 'JOINT')
    mm,tt = p @ M,p @ T
    vm,vt = p @ ((M-mm)**2),p @ ((T-tt)**2)
    _require(max(abs(mm-m),abs(tt-t),abs(vt-v)) <= tol, 'MOMENT_DRIFT')
    c = p @ ((M-mm)*(T-tt))
    err = abs(c-(p@((h-p@h)**2)-p@((a-p@a)**2)))
    _require(vm>0 and vt>0 and err<1e-8, 'COVARIANCE')
    corr = c/sqrt(vm*vt)
    _require(abs(corr)<1+1e-10, 'CORRELATION')
    p.flags.writeable=False
    return TiltResult(h,a,p,m,t,v,float(mm),float(tt),float(vt),float(vm),float(c),
                      float(corr),float(err),cap,bound,tuple(map(float,theta)))
