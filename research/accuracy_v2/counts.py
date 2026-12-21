"""Research-only low-count baselines for matched historical score periods.

Rates are pooled training means, not team strengths. Dixon-Coles uses
conditional MLE for rho given those rates. Bivariate Poisson estimates
a common shock by constrained moments. The negative multinomial model
shares a unit-mean gamma pace, with dispersion from total factorial moments.
Zero dispersion reduces to independent Poissons. No overtime is appended.
"""
import math

import numpy as np
from scipy.optimize import minimize_scalar
from scipy.special import gammaln
from scipy.stats import poisson, skellam

from .dependence import training, PERIODS


def fit(rows, *, cutoff, period):
    meta, scores = training(rows, cutoff=cutoff, period=period)
    h,a = scores.T
    x,y = map(float, scores.mean(axis=0))
    if min(x,y) <= 0:
        raise ValueError('both scoring rates must be positive')
    # Corrections in order 00, 01, 10, 11 exactly conserve both margins.
    frequencies = np.array([np.count_nonzero((h==i)&(a==j)) for i in range(2) for j in range(2)])
    slope = np.array([-x*y,x,y,-1.])
    rho = None
    if frequencies.sum():
        def objective(r):
            factors = 1+r*slope
            return -float(frequencies@np.log(factors)) if np.all(factors>0) else math.inf
        opt = minimize_scalar(objective, bounds=(-1/max(x,y),min(1.,1/(x*y))),method='bounded')
        if not opt.success or not math.isfinite(opt.fun):
            raise ValueError('Dixon-Coles fit failed')
        rho = float(opt.x)
    common = min(x,y,max(0.,float(np.mean((h-x)*(a-y)))))
    dispersion = max(0.,(float(np.var(h+a,ddof=1))-(x+y))/(x+y)**2)
    return dict(meta,schema='low_score.v1.shadow',home_rate=x,away_rate=y,
                dc_rho=rho,dc_low_cells=frequencies.tolist(),common_rate=common,
                gamma_variance=dispersion)


def _rates(model):
    x,y,c = model['home_rate'],model['away_rate'],model['common_rate']
    if (model['schema']!='low_score.v1.shadow' or model['period'] not in PERIODS
            or not all(math.isfinite(z) for z in (x,y,c)) or min(x,y)<=0 or not 0<=c<=min(x,y)):
        raise ValueError('invalid count model')
    return x,y,c


def skellam_margin(model, margin):
    """Untruncated home-minus-away mass. The common Poisson shock cancels."""
    x,y,c = _rates(model)
    if type(margin) is not int:
        raise ValueError('integer margin required')
    if c == x:
        return float(poisson.pmf(-margin,y-c))
    if c == y:
        return float(poisson.pmf(margin,x-c))
    return float(skellam.pmf(margin,x-c,y-c))


def law(model, *, family, max_score=40, tail_tol=1e-8):
    """Unnormalized [home,away] grid. Refuse excessive omitted tail mass."""
    if type(max_score) is not int or not 1<=max_score<=500 or not 0<tail_tol<=1e-6:
        raise ValueError('invalid support or tail tolerance')
    x,y,c = _rates(model)
    k = np.arange(max_score+1)
    p = np.outer(poisson.pmf(k,x),poisson.pmf(k,y))
    if family == 'dixon_coles':
        r = model['dc_rho']
        if r is None:
            raise ValueError('no low score observations')
        p[:2,:2] *= [[1-x*y*r,1+x*r],[1+y*r,1-r]]
    elif family == 'bivariate_poisson':
        base = np.outer(poisson.pmf(k,x-c),poisson.pmf(k,y-c))
        p.fill(0.)
        for i,mass in enumerate(poisson.pmf(k,c)):
            if mass:
                p[i:,i:] += mass * base[:len(k)-i,:len(k)-i]
    elif family == 'shared_gamma_nb':
        v = model['gamma_variance']
        if not math.isfinite(v) or v<0:
            raise ValueError('invalid shared dispersion')
        if v>0:
            # log Gamma(r+t)/Gamma(r) - t log r, stable even as r -> infinity.
            rising = np.r_[0.,np.cumsum(np.log1p(np.arange(2*max_score)*v))]
            t = k[:,None]+k
            scale = math.log1p(v*(x+y))
            p = np.exp(rising[t]-scale/v-t*scale
                       +(k*math.log(x)-gammaln(k+1))[:,None]
                       +(k*math.log(y)-gammaln(k+1))[None,:])
    else:
        raise ValueError('unsupported family')
    mass = float(p.sum())
    if not np.isfinite(p).all() or (p<0).any() or not 1-tail_tol<=mass<=1+1e-12:
        raise ValueError('invalid law or insufficient support for tail tolerance')
    return p


def settle(matrix, *, period, tie_policy, home_spread, total, score_period=None, tail_tol=1e-8):
    """Conditional-on-retained-support W/P/L with declared tail error.

    For DRAW, the third moneyline outcome is a draw and team bets lose on
    ties. REFUND returns stake for a two-way tie. All score periods must be
    supplied consistently by the caller.
    """
    if period not in PERIODS or score_period != period or tie_policy not in ('DRAW','REFUND'):
        raise ValueError('matched score and contract periods and explicit tie contract required')
    if (not all(type(z) in (int,float) and math.isfinite(z) and z%.5==0 for z in (home_spread,total))
            or total<0 or not 0<tail_tol<=1e-6):
        raise ValueError('invalid line or tail tolerance')
    p = np.asarray(matrix,dtype=float)
    mass = float(p.sum())
    if (p.ndim!=2 or p.shape[0]!=p.shape[1] or not np.isfinite(p).all()
            or (p<0).any() or not 1-tail_tol<=mass<=1+1e-12):
        raise ValueError('invalid joint mass')
    h,a = np.indices(p.shape)
    p = p/mass
    def wpl(z):
        return dict(win=float(p[z>0].sum()),push=float(p[z==0].sum()),loss=float(p[z<0].sum()))
    m = h-a
    ml = {'HOME':wpl(m),'AWAY':wpl(-m)}
    if tie_policy=='DRAW':
        ml = {'HOME':wpl(np.where(m>0,1,-1)), 'AWAY':wpl(np.where(m<0,1,-1)),
              'DRAW':wpl(np.where(m==0,1,-1))}
    return dict(period=period,tie_policy=tie_policy,tail_mass=max(0.,1-mass),
                home_spread=home_spread,total_line=total,moneyline=ml,
                margin={'HOME':wpl(m+home_spread),'AWAY':wpl(-m-home_spread)},
                total={'OVER':wpl(h+a-total),'UNDER':wpl(total-h-a)},
                qualification='NO_PICK',action_authority=False)
