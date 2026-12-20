"""Hosted historical NFL ML screen, conditional on a decisive final including OT.

The offset is the selected QB probability. Team scoring surprises are proxies
for offensive and defensive form, including special teams and turnovers. Only
prior regular-season weeks enter state. No claim of true availability clocks,
player effects, independent information, or future generalization.
"""
import json
import math
import os
from collections import defaultdict
from itertools import groupby

import numpy as np

from . import empirical
from .scoring import binary_scores, paired_bss_ci

WINDOWS = (5, 10, 15)
FEATURES = [f"L{k}_{name}" for k in WINDOWS for name in
            ("scoring_delta", "suppression_delta", "matchup_delta")]
# Candidate penalties on summed log loss, selected by earlier-season Brier.
PENALTIES = (1., 10., 100., 1000.)


def _form(home, away):
    values = []
    for k in WINDOWS:
        # A positive suppression error means fewer points conceded than expected.
        ho, hd = np.mean(home[-k:], axis=0)
        ao, ad = np.mean(away[-k:], axis=0)
        values.extend((ho-ao, hd-ad, ho*ad-ao*hd))
    return values


def features(rows):
    """Process a full week as one batch. 2019 initializes rolling histories."""
    ordered = sorted(rows, key=lambda r: (r["season"], r["week"], r["game_id"]))
    state, seen, data = defaultdict(list), set(), []
    for (year, week), games in groupby(ordered, key=lambda r: (r["season"], r["week"])):
        pending = {}
        for r in games:
            game = r["game_id"]
            _, _, away, home = game.split("_")
            if (game in seen or home == away or not home or not away or
                    game != f"{year}_{week:02d}_{away}_{home}" or
                    r["arm"] != "qb" or not 0 < r["p_home"] < 1 or
                    home in pending or away in pending):
                raise ValueError("UNBOUND_OR_DUPLICATE_WEEK")
            seen.add(game)
            # Preserve fixture IDs and carry 2019 Oakland history into Las Vegas.
            home, away = ("LV" if team == "OAK" else team for team in (home, away))
            if year >= 2020:
                if min(len(state[home]), len(state[away])) < max(WINDOWS):
                    raise ValueError("INSUFFICIENT_TEAM_HISTORY")
                data.append(dict(game_id=game, season=year, week=week,
                                 native=r["p_home"], x=_form(state[home], state[away]),
                                 outcome=None if not r["home_margin"] else int(r["home_margin"] > 0)))
            dm = r["home_margin"] - r["pred_margin"]
            dt = r["total_points"] - r["pred_total"]
            home_error, away_error = (dt+dm)/2, (dt-dm)/2
            pending[home] = home_error, -away_error
            pending[away] = away_error, -home_error
        for team, errors in pending.items():
            state[team].append(errors)
    return data


def _design(rows):
    p = np.array([r["native"] for r in rows])
    return np.column_stack((np.ones(len(rows)), np.log(p)-np.log1p(-p))), np.array(
        [r["x"] for r in rows], dtype=float)


def _prob(logits):
    return np.exp(-np.logaddexp(0., -logits))


def _predict(train, test, penalty):
    """Project off intercept and native logit in train, then fit a ridge offset."""
    if (not train or not test or max(r["season"] for r in train) >= min(r["season"] for r in test)
            or any(r["outcome"] not in (0, 1) for r in train) or penalty not in PENALTIES):
        raise ValueError("INVALID_FOLD")
    design, x = _design(train)
    future, z = _design(test)
    projection = np.linalg.lstsq(design, x, rcond=None)[0]
    x = x - design @ projection
    scale = x.std(axis=0)
    scale[scale < 1e-10] = 1.
    x /= scale
    z = (z - future @ projection)/scale
    y = np.array([r["outcome"] for r in train])
    beta = np.zeros(x.shape[1])
    for _ in range(50):
        p = _prob(design[:, 1] + x @ beta)
        grad = x.T @ (p-y) + penalty*beta
        curvature = (x.T * (p*(1-p))) @ x + penalty*np.eye(len(beta))
        step = np.linalg.solve(curvature, grad)
        beta -= step
        if np.linalg.norm(step) < 1e-9:
            break
    else:
        raise ValueError("UNIT_FIT_NOT_CONVERGED")
    return _prob(future[:, 1] + z @ beta).tolist(), dict(
        slope=beta.tolist(), projection=projection.tolist(), scale=scale.tolist())


def _fold(data, year):
    """Inner folds use 2020 as first fit and 2021 as first validation year."""
    train = [r for r in data if r["season"] < year and r["outcome"] is not None]
    test = [r for r in data if r["season"] == year]
    losses = {}
    for penalty in PENALTIES:
        scores = []
        for validation in range(2021, year):
            earlier = [r for r in train if r["season"] < validation]
            held = [r for r in train if r["season"] == validation]
            pred, _ = _predict(earlier, held, penalty)
            scores.extend((p-r["outcome"])**2 for p, r in zip(pred, held, strict=True))
        losses[penalty] = math.fsum(scores)/len(scores)
    penalty = min(losses, key=lambda k: (losses[k], -k))
    pred, fit = _predict(train, test, penalty)
    return [dict(r, shadow=p) for r, p in zip(test, pred, strict=True)], dict(
        season=year, prior_decisions=len(train), penalty=penalty, inner_brier=losses, fit=fit)


def _evaluate(rows):
    y = [r["outcome"] for r in rows]
    result = dict(n=len(rows))
    for arm in ("native", "shadow", "archive"):
        s = binary_scores([r[arm] for r in rows], y)
        result[arm] = dict(brier=s["brier"], log_loss=s["log_loss"],
                           base_rate=s["base_rate"], uncertainty=s["uncertainty"],
                           bin_correction=s["binned"]["bin_correction"],
                           within_variance=s["binned"]["within_variance"],
                           within_covariance=s["binned"]["within_covariance"],
                           resolution10=s["binned"]["resolution"],
                           reliability10=s["binned"]["reliability"])
    return result


def report():
    if os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Hosted historical evaluation only")
    from .validation import _recorded_reference
    data = features(empirical.nfl_rows())
    folds = [_fold(data, year) for year in (2023, 2024, 2025)]
    # First access to prices is after every held prediction has been frozen.
    prices = _recorded_reference(empirical._csv(empirical.SCORES))
    matched, ties, details = [], [], []
    for rows, fit in folds:
        decided = []
        for r in rows:
            if r["outcome"] is None:
                ties.append(r["game_id"])
                continue
            decided.append(dict(r, archive=prices[r["game_id"], "moneyline"]))
        matched.extend(decided)
        details.append(dict(fit, scores=_evaluate(decided)))
    out = _evaluate(matched)
    for arm in ("native", "archive"):
        skill = paired_bss_ci([r["shadow"] for r in matched], [r[arm] for r in matched],
                              [r["outcome"] for r in matched],
                              [(r["season"], r["week"]) for r in matched])
        skill["n_weeks"] = skill.pop("n_games")
        out["skill_vs_"+arm] = skill
    return dict(candidate="nfl.qb_unit_surprise.ml.v1.shadow", features=FEATURES, folds=details,
                pooled=out, ties=ties, status="RED/HOLD", market_overlay=False,
                prospective=False, publication_eligible=False, official_units=0, action_authority=False,
                uncertainty="1999 paired season-week resamples conditional on fits",
                limitations="Reconstructed week order, reused seasons, untimed grading prices, no player or weather attribution",
                source_sha256={k:empirical.PINS[k] for k in (empirical.OOF, empirical.SCORES)})


if __name__ == "__main__":
    print(json.dumps(report(), allow_nan=False))
