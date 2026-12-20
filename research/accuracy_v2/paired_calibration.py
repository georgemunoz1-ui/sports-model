"""NFL shadow screen. Export via python -m research.accuracy_v2.paired_calibration --csv FILE.

Power de-vigged archive probabilities are untimed grading references only.
The first season is calibration history. Fitted slopes are frozen for each
subsequent season. Reused history and game bootstrap cannot qualify a release.
"""
import argparse
import csv
import math

from .scoring import binary_scores, paired_bss_ci


def _logit(p):
    if not 0 <= p <= 1:
        raise ValueError("Invalid probability")
    p = min(1 - 1e-12, max(1e-12, p))
    return math.log(p) - math.log1p(-p)


def _sigmoid(x):
    return 1 / (1 + math.exp(-x))


def _fit(history):
    """Log-loss fit constrained to attenuation, with unit ridge toward identity."""
    data = [(_logit(p), y) for p, y in history]
    lo, hi = 0., 1.
    for _ in range(48):
        mid = (lo + hi) / 2
        gradient = mid - 1 + math.fsum(x * (_sigmoid(mid*x) - y) for x, y in data)
        if gradient < 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _scores(rows, predictions):
    y = [r["outcome"] for r in rows]
    result = {"n": len(y), "constant_half_brier": .25}
    for name, ps in (("native", [r["model_prob"] for r in rows]),
                     ("archive", [r["market_prob"] for r in rows]),
                     ("shadow", predictions)):
        s = binary_scores(ps, y)
        result[name] = {k: s[k] for k in ("brier", "log_loss", "log_loss_unbounded")}
    return result


def forward(rows):
    if (len({r["market"] for r in rows}) != 1 or
            len({r["game_id"] for r in rows}) != len(rows) or
            any(type(r["season"]) is not int or r["outcome"] not in (0, 1)
                or not 0 <= r["market_prob"] <= 1 for r in rows)):
        raise ValueError("Need one market with unique decided games")
    years = sorted({r["season"] for r in rows})
    if len(years) < 2:
        raise ValueError("Need a separate calibration season")
    folds, tested, predictions = [], [], []
    for year in years[1:]:
        history = [(r["model_prob"], r["outcome"]) for r in rows if r["season"] < year]
        slope = _fit(history)
        test = [r for r in rows if r["season"] == year]
        p = [_sigmoid(slope * _logit(r["model_prob"])) for r in test]
        folds.append(dict(season=year, prior_n=len(history), slope=slope, **_scores(test, p)))
        tested.extend(test)
        predictions.extend(p)
    scores = _scores(tested, predictions)
    for name, key in (("native", "model_prob"), ("archive", "market_prob")):
        scores["skill_vs_" + name] = paired_bss_ci(
            predictions, [r[key] for r in tested], [r["outcome"] for r in tested],
            [r["game_id"] for r in tested])
    return dict(folds=folds, pooled=scores, warmup=years[0], status="RESEARCH_ONLY",
                candidate="nfl.qb_oof_joint.annual_logit_attenuation.v1.shadow",
                prospective=False, action_authority=False, publication_eligible=False)


def audit(rows):
    from .brier_decomp_audit import brier_decomposition, format_report
    summary = forward(rows)
    outcomes = [r["outcome"] for r in rows]
    model, archive = [brier_decomposition([r[k] for r in rows], outcomes)
                      for k in ("model_prob", "market_prob")]
    print(format_report(rows[0]["market"], model, archive), flush=True)
    for k in (5, 20):
        pair = [brier_decomposition([r[key] for r in rows], outcomes, n_bins=k)
                for key in ("model_prob", "market_prob")]
        print(format_report(f"{rows[0]['market']} bins={k}", *pair), flush=True)
    return model, archive, summary


if __name__ == "__main__":
    from .validation import report
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", required=True)
    args = parser.parse_args()
    paired = []
    report(paired=paired)
    with open(args.csv, "x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(paired[0]))
        writer.writeheader()
        writer.writerows(paired)
