"""Retrospective NFL score validation. Restricted to hosted archive execution.

The same-arm residual pool, tie prior and empirical final-score benchmark
expand only after a season ends. The underlying OOF archive is reconstructed,
not prospective. All laws target final scores including OT. Untimed market
thresholds enter only after forecast formation, never as features or prices.
"""
import json
import math
import os
from collections import defaultdict
from statistics import mean

import numpy as np
from models.nfl.contextual.joint_distribution import kernel
from . import empirical
from .select_pick import devig_power
from .scoring import binary_scores, paired_bss_ci, distribution_scores


def _fold(rows, year):
    prior = [r for r in rows if r["season"] < year]
    test = [r for r in rows if r["season"] == year]
    if not test or len(prior) < 100 or len({r["game_id"] for r in prior+test}) != len(prior)+len(test):
        raise ValueError("INVALID_SEASON_SPLIT")
    if any(r["arm"] != "qb" for r in prior+test):
        raise ValueError("FOREIGN_ARM")
    m = np.array([r["home_margin"] for r in prior])
    t = np.array([r["total_points"] for r in prior])
    dm = m - [r["pred_margin"] for r in prior]
    dt = t - [r["pred_total"] for r in prior]
    pool = np.column_stack(((dt+dm)/2, (dt-dm)/2))
    tie = (int((m == 0).sum())+.5)/(len(prior)+1)
    return test, pool, tie, (m, t, np.full(len(m), 1/len(m)))


def _lines():
    lines = defaultdict(dict)
    for r in empirical._csv(empirical.SCORES):
        if r["market"] not in ("spread", "total"):
            continue
        # nflverse uses positive spread_line for a home favorite. A home
        # cover is margin > raw_line. Over likewise means total > raw_line.
        game, key = r["game_id"], r["market"]
        line = float(r["raw_line"])
        if key in lines[game] or not math.isfinite(line) or line % .5:
            raise ValueError("INVALID_HISTORICAL_LINE")
        lines[game][key] = line
    if len(lines) != 816 or any(set(x) != {"spread", "total"} for x in lines.values()):
        raise ValueError("RECORDED_LINE_CENSUS")
    return lines


def _score_law(prediction, pool, tie):
    scores, weights = kernel(prediction["pred_margin"], prediction["pred_total"],
                             prediction["p_home"], pool, tie)
    return scores[:, 0]-scores[:, 1], scores.sum(axis=1), weights


def _conditional(x, w, line):
    win = float(w[x > line].sum())
    loss = float(w[x < line].sum())
    if win+loss <= 0:
        raise ValueError("ZERO_DECISIVE_MASS")
    return win/(win+loss)


def _distribution(x, w, observed):
    # Aggregate identical integer support without approximating the measure.
    support, ids = np.unique(x, return_inverse=True)
    mass = np.bincount(ids, weights=w)
    keep = mass > 0
    return distribution_scores(support[keep].tolist(), observed, mass[keep].tolist())


def _aggregate(records):
    return {k:mean(float(r[k]) for r in records) for k in ("crps", "mis80", "coverage80")}


def _binary(records):
    if not records:
        return {"n_decided": 0, "status": "HOLD"}
    ids, y, p, ref = map(list, zip(*records))
    return dict(n_decided=len(ids), candidate=binary_scores(p, y), baseline=binary_scores(ref, y),
                no_skill=binary_scores([.5]*len(y), y),
                skill=paired_bss_ci(p, ref, y, ids))


def _recorded_reference(rows):
    """Untimed grading only. Source convention is home, home, over."""
    def decimal(value):
        price = int(value)
        if abs(price) < 100:
            raise ValueError("INVALID_AMERICAN_ODDS")
        return 1 + (price/100 if price > 0 else 100/abs(price))

    reference = {}
    for r in rows:
        key = r["game_id"], r["market"]
        if key in reference:
            raise ValueError("DUPLICATE_REFERENCE")
        reference[key] = devig_power([decimal(r["side_odds"]),decimal(r["opposite_odds"])])[0]
    return reference


def _evaluate(rows, years, lines, law=_score_law, *, reference=None, paired=None):
    folds, held = [], []
    dist = {k:{"candidate": [], "baseline": []} for k in ("margin", "total")}
    binary = {k:[] for k in ("moneyline", "spread", "total")}
    pushes = {k:0 for k in binary}
    for year in years:
        test, pool, tie, baseline = _fold(rows, year)
        fold = dict(season=year, prior_n=len(pool), n_test=len(test), n_scored=0)
        folds.append(fold)
        for r in test:
            game = r["game_id"]
            # No outcomes or threshold data passed to the prediction function.
            pred = {k:r[k] for k in ("pred_margin","pred_total","p_home")}
            try:
                m,t,w = law(pred, pool, tie)
            except ValueError as exc:
                if str(exc) != "JOINT_SCORE_SUPPORT_MISSING":
                    raise
                held.append(dict(game_id=game, reason=str(exc)))
                continue
            if (not len(w) or len(m)!=len(w) or len(t)!=len(w) or not np.isfinite(w).all()
                    or (w < 0).any() or not math.isclose(float(w.sum()), 1, abs_tol=1e-12)):
                raise ValueError("INVALID_LAW")
            fold["n_scored"] += 1
            bm,bt,bw = baseline
            for key,x,b,y in (("margin",m,bm,r["home_margin"]), ("total",t,bt,r["total_points"])):
                dist[key]["candidate"].append(_distribution(x,w,y))
                dist[key]["baseline"].append(_distribution(b,bw,y))
            thresholds = {"moneyline":0, **lines.get(game, {})}
            for key,line in thresholds.items():
                x,b,y = (t,bt,r["total_points"]) if key=="total" else (m,bm,r["home_margin"])
                if y == line:
                    pushes[key] += 1
                    continue
                binary[key].append((game, int(y>line), _conditional(x,w,line), _conditional(b,bw,line)))
    scored = sum(f["n_scored"] for f in folds)
    if not scored:
        raise ValueError("EMPTY_EVALUATION")
    comparisons = {}
    if reference is not None:
        if set(reference) != {(game,key) for game in lines for key in binary}:
            raise ValueError("REFERENCE_IDENTITY")
        seasons = {r['game_id']: r['season'] for r in rows}
        for key, records in binary.items():
            matched = [(game,y,p,reference[game,key]) for game,y,p,_ in records if game in lines]
            comparisons[key] = _binary(matched)
            if paired is not None:
                label = {"moneyline": "ML", "spread": "ATS", "total": "TOTAL"}[key]
                for game, y, p, fair in matched:
                    paired.append(dict(game_id=game, season=seasons[game], market=label,
                                       side="over" if key == "total" else "home",
                                       threshold=0 if key == "moneyline" else lines[game][key],
                                       outcome=y, model_prob=p, market_prob=fair))
    return dict(folds=folds, held=held, n_scored=scored, untimed_power=comparisons,
                distributions={k:{name:_aggregate(v) for name,v in stats.items()} for k,stats in dist.items()},
                binary={k:dict(_binary(v), n_push=pushes[k]) for k,v in binary.items()})


def report(*, paired=None):
    if os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Archive validation is hosted only")
    rows = empirical.nfl_rows()
    lines = _lines()
    if set(lines) != {r["game_id"] for r in rows if r["season"] >= 2023}:
        raise ValueError("LINE_IDS")
    result = _evaluate(rows, range(2020, 2026), lines,
                       reference=_recorded_reference(empirical._csv(empirical.SCORES)), paired=paired)
    return dict(result, schema="nfl.reconstructed.validation.v2", status="RED/HOLD",
                model="nfl.qb_oof_joint.full_game_ot.v1.shadow",
                baseline="UNIFORM_EMPIRICAL_PRIOR_SEASONS_FINAL_SCORES",
                grading="FULL_GAME_OT_REGULAR", market_overlay=False, action_authority=False,
                official_units=0, publication_eligible=False, prospective=False,
                source_sha256={k:empirical.PINS[k] for k in (empirical.OOF,empirical.SCORES)},
                first_training_season=2019, market_thresholds="UNTIMED_2023_2025_NO_PRICE_CLAIM",
                law="EXACT_WEIGHTED_INTEGER_SCORE_MEASURE",
                uncertainty="1999 paired game resamples, conditional on fitted histories",
                limitations=["Reused historical rows", "Unproven as-of starter availability",
                             "No regulation transfer", "No real-time quote evidence"])


def compact(result):
    out = dict(distributions=result["distributions"], n_scored=result["n_scored"],
               n_held=len(result["held"]), status=result["status"])
    for market, r in result["binary"].items():
        ref = result["untimed_power"][market]
        out["untimed_"+market] = dict(n=ref["n_decided"], brier=ref["candidate"]["brier"],
                                      fair=ref["baseline"]["brier"], **ref["skill"])
        scores = r["candidate"]
        out[market] = dict(n=r["n_decided"], pushes=r["n_push"], brier=scores["brier"],
                           baseline_brier=r["baseline"]["brier"], bss_vs_climatology=r["skill"]["bss"],
                           ci=[r["skill"]["ci_lo"],r["skill"]["ci_hi"]],
                           base_rate=scores["base_rate"], uncertainty=scores["uncertainty"],
                           bin_correction=scores["binned"]["bin_correction"],
                           reliability10=scores["binned"]["reliability"],
                           resolution10=scores["binned"]["resolution"])
    return out


if __name__ == "__main__":
    print(json.dumps(report(), allow_nan=False, sort_keys=True))
