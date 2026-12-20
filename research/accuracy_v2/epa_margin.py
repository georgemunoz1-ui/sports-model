"""#173 R2, frozen retrospective control. Full game including OT, no total.

Use only the original pinned, pre-week opponent-adjusted EPA edge (the
weekly base_features reducer batches all updates after its forecasts).
For each year fit one OLS intercept and slope on all earlier years, tilt
the earlier integer margin frequencies to that mean, preserve key numbers.
Forecast ML conditional on decisions, score ties in margin metrics. No
historical entry-price, player availability or original PIT claim.
"""
from collections import Counter
import csv
import hashlib
import io
import json
import math
import os
from statistics import fmean

from . import empirical
from .scoring import binary_scores, crps_discrete

SOURCE = "data/nfl/model/runs/2026-08-10_nflverse_2015_2025_oof_v2/features.csv"
PIN = "fa1bfdf5fd41c084762f321ed4cab566fbd90ce1c08ad158e1cfc21c842d2755"
MODEL = "nfl.weekly_adjusted_epa.ols_empirical_tilt.v1.shadow"


def _fit(rows, season):
    prior = [(x,y) for year,x,y in rows if year < season]
    if len(prior) < 2 or not all(math.isfinite(x) and type(y) is int for x,y in prior):
        raise ValueError("EPA_TRAINING")
    xbar, ybar = map(fmean, zip(*prior))
    var = math.fsum((x-xbar)**2 for x,_ in prior)
    if not var:
        raise ValueError("EPA_NO_VARIATION")
    slope = math.fsum((x-xbar)*(y-ybar) for x,y in prior)/var
    return ybar-slope*xbar, slope, Counter(y for _,y in prior)


def _law(hist, target):
    if not min(hist) < target < max(hist):
        raise ValueError("EPA_TARGET_OUTSIDE_PRIOR_SUPPORT")
    lo, hi = -10., 10.
    for _ in range(55):
        beta = (lo+hi)/2
        pivot = max(hist) if beta >= 0 else min(hist)
        raw = {m:n*math.exp(beta*(m-pivot)) for m,n in hist.items()}
        total = math.fsum(raw.values())
        mean = math.fsum(m*w for m,w in raw.items())/total
        if mean < target:
            lo = beta
        else:
            hi = beta
    if abs(mean-target) > 1e-8:
        raise ValueError("EPA_MEAN_MISMATCH")
    return {m:w/total for m,w in raw.items()}


def _decision(law, line):
    win = math.fsum(p for m,p in law.items() if m > line)
    loss = math.fsum(p for m,p in law.items() if m < line)
    if min(win, loss) <= 0:
        raise ValueError("NO_TWO_SIDED_SUPPORT")
    return win/(win+loss)


def report():
    if os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Hosted archive only")
    path = empirical.ROOT/SOURCE
    output = dict(model=MODEL, source=SOURCE, required_sha256=PIN, action_authority=False,
                  publication_eligible=False, official_units=0, market_overlay=False,
                  prospective=False, period="FULL_GAME_OT_REGULAR", total_supported=False)
    if not path.is_file():
        return dict(output, status="HOLD", reason="RJ006_PINNED_FEATURES_MISSING", n=None)
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PIN:
        raise ValueError("EPA_FEATURE_HASH")
    features = {}
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        year = int(row["season"])
        if not 2015 <= year <= 2025:
            continue
        key = row["game_id"]
        m, x = float(row["home_margin"]), float(row["epa_matchup_edge"])
        if (not key.startswith(f"{year}_{int(row['week']):02d}_") or key in features
                or not m.is_integer() or not math.isfinite(x)):
            raise ValueError("EPA_INVALID_ROW")
        features[key] = year, x, int(m)
    if len(features) != 2895:
        raise ValueError("EPA_INCOMPLETE_HISTORY")
    from .validation import _recorded_reference, _lines, _fold, _score_law
    rows = empirical.nfl_rows()
    frozen, fits = [], {}
    for year in (2023, 2024, 2025):
        a,b,hist = _fit(features.values(),year)
        fits[year] = dict(intercept=a,slope=b,n=sum(hist.values()))
        test,pool,tie,_ = _fold(rows,year)
        for r in test:
            key = r["game_id"]
            y,x,m = features[key]
            if y != year or m != r["home_margin"]:
                raise ValueError("EPA_FINAL_MISMATCH")
            margins,_,weights = _score_law({k:r[k] for k in ("pred_margin","pred_total","p_home")},pool,tie)
            qb = Counter()
            for value,weight in zip(margins,weights,strict=True):
                qb[int(value)] += float(weight)
            frozen.append((key,m,dict(epa=_law(hist,a+b*x),qb=qb,
                                      naive={v:n/sum(hist.values()) for v,n in hist.items()})))
    prices = _recorded_reference(empirical._csv(empirical.SCORES))
    lines = _lines()
    if len(frozen) != 816 or {g for g,_,_ in frozen} != set(lines):
        raise ValueError("EPA_CENSUS")
    metrics = {}
    for name in ("epa","qb","naive","archive"):
        scores = {}
        if name != "archive":
            laws = [(m,values[name]) for _,m,values in frozen]
            scores.update(mae=fmean(abs(m-math.fsum(v*p for v,p in d.items())) for m,d in laws),
                          crps=fmean(crps_discrete(d.keys(),m,d.values()) for m,d in laws),
                          predicted_tail_14=fmean(sum(p for v,p in d.items() if abs(v)>=14) for _,d in laws),
                          observed_tail_14=fmean(abs(m)>=14 for m,_ in laws))
        for market in ("moneyline","spread"):
            ps, outcomes = [], []
            for key,m,values in frozen:
                line = 0 if market == "moneyline" else lines[key]["spread"]
                if m == line:
                    continue
                ps.append(prices[key,market] if name=="archive" else _decision(values[name],line))
                outcomes.append(int(m>line))
            s = binary_scores(ps,outcomes)
            scores[market] = dict(n=len(ps),base_rate=fmean(outcomes),brier=s["brier"],
                                  log_loss=s["log_loss"],**s["binned"])
        metrics[name] = scores
    return dict(output,status="RESEARCH_ONLY",n=len(frozen),fits=fits,metrics=metrics,
                benchmark="UNTIMED_GRADING_ONLY", historical_pit=False)


if __name__ == "__main__":
    print(json.dumps(report(),allow_nan=False))
