"""Shadow Gaussian EMOS for continuous marginal scores. No settlement use."""
import os
import numpy as np
from scipy.optimize import minimize
from scipy.special import ndtr, ndtri


def _matrix(x):
    x = np.asarray(x, dtype=float)
    if x.ndim != 2 or not len(x) or x.shape[1] < 2 or not np.isfinite(x).all():
        raise ValueError("Expected finite rows of aligned model predictions")
    return x


def gaussian_crps(mu, sd, y):
    mu, sd, y = np.broadcast_arrays(mu, sd, y)
    if not all(np.isfinite(a).all() for a in (mu,sd,y)) or (sd <= 0).any():
        raise ValueError("Invalid normal score inputs")
    z = (y-mu)/sd
    return sd*(z*(2*ndtr(z)-1) + np.sqrt(2/np.pi)*np.exp(-.5*z*z)-1/np.sqrt(np.pi))


def fit(x, y):
    """Fit on earlier out-of-fold predictions only. Sample variance across arms."""
    x = _matrix(x)
    y = np.asarray(y, dtype=float)
    if y.shape != (len(x),) or len(x) < max(30, x.shape[1]+4) or not np.isfinite(y).all():
        raise ValueError("Invalid training sample")
    center = x.mean(axis=0)
    design = np.column_stack((np.ones(len(x)),x-center))
    spread = x.var(axis=1, ddof=1)

    def objective(v):
        mu = design @ v[:-2]
        sd = np.sqrt(v[-2]+v[-1]*spread)
        z = (y-mu)/sd
        ds = (np.sqrt(2/np.pi)*np.exp(-.5*z*z)-1/np.sqrt(np.pi))/(2*sd)
        grad = np.r_[design.T@(1-2*ndtr(z))/len(x),ds.mean(),(ds*spread).mean()]
        return gaussian_crps(mu,sd,y).mean(), grad

    start = np.r_[y.mean(),np.full(x.shape[1],1/x.shape[1]),max(.01,y.var()),0.]
    result = minimize(objective, start, jac=True, method='L-BFGS-B',
                      bounds=[(None,None)]*(len(start)-2)+[(1e-6,None),(0,None)],
                      options=dict(maxiter=1000,maxls=60,ftol=1e-12))
    if not result.success or not np.isfinite(result.x).all():
        raise ValueError("EMOS fit failed")
    a, *b, c, d = result.x
    return dict(intercept=float(a-center@b), coefficients=list(map(float,b)),
                variance=float(c), spread_multiplier=float(d), n_train=len(x))


def predict(model, x):
    x = _matrix(x)
    return (model["intercept"]+x@model["coefficients"],
            np.sqrt(model["variance"]+model["spread_multiplier"]*x.var(axis=1,ddof=1)))


def compare(x, y, seasons, first):
    """Expanding prior-season fits, with frozen parameters throughout each season."""
    x, y, years = _matrix(x), np.asarray(y,float), np.asarray(seasons)
    if y.shape != (len(x),) or years.shape != y.shape or years.dtype.kind not in 'iu':
        raise ValueError("Misaligned season data")
    folds, metrics = {}, {"qb":[], "dynamic":[], "emos":[]}
    if x.shape[1] != 2 or not (years>=first).any():
        raise ValueError("Expected two arms and a held season")
    for year in np.unique(years[years>=first]):
        train, test = years<year, years==year
        m = fit(x[train], y[train])
        folds[int(year)] = m
        predictions = {"emos":predict(m,x[test])}
        for i, k in enumerate(("qb","dynamic")):
            sd = (y[train]-x[train,i]).std(ddof=1)
            predictions[k] = (x[test,i],sd)
        for k,(mu,sd) in predictions.items():
            half = ndtri(.9)*sd
            err = abs(y[test]-mu)
            metrics[k].append(np.column_stack((gaussian_crps(mu,sd,y[test]),
                                2*half+10*np.maximum(0,err-half),err<=half)))
    test = years>=first
    errors = y[test,None]-x[test]
    corr = float(np.corrcoef(errors.T)[0,1]) if (errors.std(axis=0)>0).all() else None
    return dict(n=int(test.sum()), error_correlation=corr, folds=folds,
                scores={k:dict(zip(("crps","mis80","coverage80"),map(float,np.vstack(v).mean(axis=0))))
                        for k,v in metrics.items()})


def report():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Historical forecasting requires hosted execution")
    from .empirical import nfl_rows
    from .fundamentals import nfl_weekly
    rows = nfl_rows()
    dynamic = {p["event_id"]:p for p in nfl_weekly(rows)}
    result = dict(status="RED/HOLD", official_units=0, action_authority=False,
                  cohort="NFL historical full game OT, week proxy, 2023-25", prospective=False)
    for name,target,sign in (("margin","home_margin",-1),("total","total_points",1)):
        x = []
        for r in rows:
            p = dynamic[r["game_id"]]
            x.append([r["pred_"+name],p["home_mean"]+sign*p["away_mean"]])
        result[name] = compare(x,[r[target] for r in rows],[r["season"] for r in rows],2023)
    return result
