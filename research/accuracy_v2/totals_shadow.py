"""Research only. Two independent tests: conditional totals and total-point scale.

No calibrated probabilities are submitted to selection. No market covariate
enters either fit. The ledger population itself is selected by existing rules.
"""
import json
import os
from math import log
from statistics import fmean
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit

from . import candidate, forward_qualification
from .empirical import ROOT, TRACKS
from .emos import gaussian_crps
from .oos_audit import _groups
from .select_pick import logit

MIN_GAMES = 100  # experiment warmup only, never a qualification threshold
LOCK = dict(status="RESEARCH_ONLY", selection="NO_PICK", action_authority=False,
            official_units=0, publication_eligible=False, market_overlay=False)


def _over(r, key):
    return r[key] if r["side"] == "over" else 1-r[key]


def _fit(history):
    # Slope shrinks towards one; intercept towards zero.
    x = np.array([[1., logit(_over(r, "model_prob"))] for r in history])
    y = np.array([_over(r, "outcome") for r in history])
    if len(y) < MIN_GAMES or np.unique(y).size < 2 or np.ptp(x[:, 1]) == 0:
        return None
    identity = np.array([0., 1.])

    def loss(b):
        z, d = x @ b, b-identity
        return (np.logaddexp(0., z).sum()-y@z + .5*(d@d),
                x.T@(expit(z)-y)+d)

    fit = minimize(loss, identity, jac=True, method="L-BFGS-B",
                   bounds=[(None, None), (0., None)])
    if not fit.success or not np.isfinite(fit.x).all():
        raise ValueError("TOTAL_FIT_FAILED")
    return fit.x.tolist()


def _scores(rows):
    out = {"n": len(rows)}
    for arm in ("native", "shadow", "market"):
        if not rows:
            out[arm] = None
            continue
        errors = [(r[arm], r["over"]) for r in rows]
        out[arm] = dict(brier=fmean((p-y)**2 for p,y in errors),
                        logloss=fmean(-log(max(1e-15, p if y else 1-p)) for p,y in errors))
    return out


def conditional(rows):
    """Input is forward_qualification.report's already partitioned diagnostics."""
    totals = [r for r in rows if r["market_type"] == "TOTAL"
              and r["disposition"] == candidate.CLASS
              and r["date"] >= forward_qualification.FIRST_TEST_DATE]
    if any(r["league"] not in TRACKS or not r.get("model_version") for r in totals):
        raise ValueError("UNBOUND_TOTAL")
    groups, _ = _groups(totals)
    tracks = {k: [] for k in TRACKS}
    for (sport, _, model, settlement, version), events in sorted(groups.items()):
        games = sorted(events.values(), key=lambda x: (x[0], x[3]["event_id"]))
        predictions, folds = [], []
        for day in sorted({g[1] for g in games}):
            train = [r for _, d, end, r, _ in games if d < day and end < day]
            beta = _fit(train)
            folds.append(dict(day=str(day), n_train=len(train), beta=beta))
            if beta is None:
                continue
            for _, d, _, r, _ in games:
                if d != day:
                    continue
                p = _over(r, "model_prob")
                q = float(expit(beta[0]+beta[1]*logit(p)))
                predictions.append(dict(event=r["event_id"], day=str(day),
                                        receipt=r["snapshot_hash"], line=r["line"],
                                        native=p, shadow=q, over=_over(r, "outcome"),
                                        market=_over(r, "fair_prob")))
        tracks[sport].append(dict(model=model, version=version, settlement=settlement,
            n_held=len(games)-len(predictions), folds=folds, predictions=predictions,
            scores=_scores(predictions), native_60=_scores(
                [r for r in predictions if max(r["native"],1-r["native"]) >= .60])))
    return dict(**LOCK, tracks=tracks, basis="OVER_GIVEN_DECISION_ONLY",
                no_candidates=[k for k,v in tracks.items() if not v])


def point_scale(train, targets, features=("abs_margin",)):
    """One track/version/settlement. Caller supplies strictly earlier frozen folds.

    Targets do not require outcomes. Optional pace and roster uncertainty
    require independently verified native values in both sets. No margin SD.
    """
    if not train or not targets or len(train) < MIN_GAMES:
        raise ValueError("INSUFFICIENT_HISTORY")
    all_rows = train + targets
    if (not features or len(set(features)) != len(features) or
            not set(features) <= {"abs_margin", "pace", "roster_uncertainty"} or
            len({r["event"] for r in all_rows}) != len(all_rows) or
            len({(r["sport"],r["version"],r["settlement"]) for r in all_rows}) != 1
            or any(r["sport"] not in TRACKS or not r["version"] or not r["settlement"]
                   or not r["event"] or type(r["fold"]) is not int for r in all_rows)
            or max(r["fold"] for r in train) >= min(r["fold"] for r in targets)):
        raise ValueError("INVALID_SCALE_FOLD")
    raw = np.array([[r[k] for k in features] for r in all_rows],float)
    center = np.array([r["total_mean"] for r in all_rows],float)
    y = np.array([r["actual_total"] for r in train],float)
    n = len(train)
    if any(not np.isfinite(v).all() or (v < 0).any() for v in (raw,center,y)):
        raise ValueError("BAD_INPUT")
    err = y-center[:n]
    bias = float(err.mean())
    base = float(err.std(ddof=1))
    if base <= 0:
        raise ValueError("DEGENERATE_TOTAL")
    x = raw[:n]
    sd = x.std(axis=0)
    design = np.clip((raw-x.mean(axis=0))/np.where(sd>0,sd,1.),-3.,3.)
    design[:,sd==0] = 0.
    squared = ((err-bias)/base)**2

    def objective(b):
        v = design[:n]@b
        return .5*np.mean(v+squared*np.exp(-v)) + .05*(b@b)

    fit = minimize(objective,np.zeros(len(features)),bounds=[(-.5,.5)]*len(features))
    if not fit.success or not np.isfinite(fit.x).all():
        raise ValueError("SCALE_FIT_FAILED")
    scales = base*np.exp(.5*(design[n:]@fit.x))
    return dict(**LOCK, n=n, bias=bias, flat_sd=base, features=list(features),
                slopes=fit.x.tolist(), total_mean=(center[n:]+bias).tolist(),
                total_sd=scales.tolist())


def archive(rows):
    # Week/season proxy only. No pretence of authenticated availability.
    by_year = {}
    for year in (2023, 2024, 2025):
        train = [r for r in rows if r["fold"] < year]
        test = [r for r in rows if r["fold"] == year]
        model = point_scale(train, test)
        y = np.array([r["actual_total"] for r in test])
        mu = np.array(model.pop("total_mean"))
        scale = np.array(model.pop("total_sd"))
        scores = {}
        for name, m, s in (("raw_flat", mu-model["bias"],model["flat_sd"]),
                           ("bias_flat",mu,model["flat_sd"]), ("bias_dynamic",mu,scale)):
            scores[name] = dict(crps=float(gaussian_crps(m,s,y).mean()),
                                mae=float(np.abs(y-m).mean()),
                                coverage80=float(np.mean(np.abs(y-m)<=1.281551565545*s)))
        by_year[year] = dict(n_test=len(test), fit=model, scores=scores)
    return by_year


def hosted():
    if os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Hosted research only")
    from .empirical import nfl_rows
    rows = []
    ledger = forward_qualification.report(ROOT/"data/grading/canonical", rows)
    if ledger["errors"]:
        raise ValueError("INVALID_LEDGER")
    report = conditional(rows)
    report["NFL_QB_OOF_SEASON_PROXY"] = archive([
        dict(event=r["game_id"], sport="NFL", version="qb_fit02", settlement="FULL_OT",
             fold=r["season"], total_mean=r["pred_total"], actual_total=r["total_points"],
             abs_margin=abs(r["pred_margin"])) for r in nfl_rows()])
    return report


if __name__ == "__main__":
    print(json.dumps(hosted(), allow_nan=False, sort_keys=True))
