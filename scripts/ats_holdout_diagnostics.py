"""Compare decisive exact-line ATS probabilities to 50/50 on a native evaluation holdout."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import numpy as np
from scipy.optimize import brentq
from scipy.special import expit, logit
from scipy.stats import binomtest, chi2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from models.common.discrete_research import stamp
from research.ats_calibration import GROUP_KEYS, _calibration, _pregame, evaluate_ats


def slope_profile(p, y):
    """Logistic calibration on the home side; intercept is free at each candidate slope."""
    intercept, slope = _calibration(p, y)
    info = {"intercept": intercept, "slope": slope, "profile_likelihood_95": None}
    if slope is None:
        return info
    x, log_odds = logit(p), logit(np.mean(y))

    def nll(beta):
        shift = beta * x
        left, right = log_odds - shift.max() - 1, log_odds - shift.min() + 1
        alpha = brentq(lambda a: np.sum(expit(a + shift) - y), left, right)
        return np.sum(np.logaddexp(0., alpha + shift) - y * (alpha + shift))

    target = nll(slope) + chi2.ppf(.95, 1) / 2
    limits = []
    for sign in (-1, 1):
        step = 1.
        for _ in range(40):
            other = slope + sign * step
            if nll(other) >= target:
                endpoints = sorted([slope, other])
                limits.append(float(brentq(lambda beta: nll(beta) - target, *endpoints)))
                break
            step *= 2
        else:
            limits.append(None)
    info["profile_likelihood_95"] = limits
    return info


def confidence_bins(p, y):
    confidence = np.maximum(p, 1 - p)
    direction = ~np.isclose(p, .5, rtol=0., atol=1e-12)
    correct = ((p > .5) == y)
    index = np.minimum(9, np.floor(10 * confidence + 1e-12).astype(int))
    bins = []
    for i in range(5, 10):
        members = direction & (index == i)
        count, wins = int(members.sum()), int(correct[members].sum())
        interval = binomtest(wins, count).proportion_ci(.95, method="exact") if count else None
        bins.append({"lower": i / 10, "upper": (i + 1) / 10, "games": count, "correct": wins,
                     "mean_confidence": float(confidence[members].mean()) if count else None,
                     "hit_rate": wins / count if count else None,
                     "hit_rate_95": list(interval) if count else None})
    return bins, int((~direction).sum())


def bootstrap_interval(values, blocks):
    """Paired mean differences, resampling entire blocks with replacement."""
    groups = {}
    for block, value in zip(blocks, values):
        groups.setdefault(block, []).append(value)
    if len(groups) < 2:
        return None
    sums = np.array([sum(v) for v in groups.values()])
    counts = np.array([len(v) for v in groups.values()])
    rng = np.random.default_rng(20261204)
    means = []
    for _ in range(20):
        ix = rng.integers(len(groups), size=(500, len(groups)))
        means.extend(sums[ix].sum(axis=1) / counts[ix].sum(axis=1))
    return np.quantile(means, [.025, .975]).tolist()


def diagnose(ats_input):
    evaluated = evaluate_ats(**ats_input)
    if len(evaluated["reports"]) != 1 or "holdout_quotes" not in evaluated["reports"][0]:
        raise ValueError("One fitted forecast cohort with an evaluated holdout is required")
    cell = evaluated["reports"][0]
    originals = {r["event_id"]: r for r in ats_input["rows"]}
    obs, raw, challenger, days = [], [], [], []
    for quote in cell["holdout_quotes"]:
        if quote["home_outcome"] == "push":
            continue
        r = originals[quote["event_id"]]
        _, _, mass = _pregame(r)
        if mass[0] + mass[2] <= 0 or quote["p_home_win"] + quote["p_home_loss"] <= 0:
            raise ValueError("Undefined home probability conditional on a decisive outcome")
        raw.append(mass[2] / (mass[0] + mass[2]))
        challenger.append(quote["p_home_win"] / (quote["p_home_win"] + quote["p_home_loss"]))
        obs.append(int(quote["home_outcome"] == "win"))
        days.append(stamp(r["start_time_utc"]).astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat())
    if not obs:
        raise ValueError("No decisive holdout games")
    y = np.array(obs)
    report = {**{k: cell[k] for k in (*GROUP_KEYS, "training_n", "holdout_n", "fit_cutoff_utc",
                                       "fit_input_sha256", "holdout_input_sha256", "final_status_counts")},
              "schema": "ats_holdout_diagnostics.v1", "procedure_sha256": cell["calibrator"]["procedure_sha256"],
              "n_decisive": len(y), "n_push": cell["holdout_n"] - len(y), "pacific_game_dates": sorted(set(days)),
              "method": {"bins": "Preferred side, conditional on no push. Probability ties abstain. "
                                "Clopper-Pearson 95% intervals assume independent binomial trials within each bin.",
                         "slope": "Logit of home cover probability conditional on no push, with a free intercept. "
                                  "Profile-likelihood 95% interval assumes independent games, asymptotic LR cutoff.",
                         "paired": "Challenger minus comparator. 10,000 paired percentile bootstrap draws using seed "
                                   "20261204. Game intervals assume independent games; game-date intervals need multiple "
                                   "observed dates. Neither accounts for model selection on prior data."},
              "action_authority": False, "arms": {}, "paired_differences": {}}
    by_arm = {}
    for name, p in (("raw", np.array(raw)), ("challenger", np.array(challenger)), ("neutral", np.full(len(y), .5))):
        brier = (p - y) ** 2
        correct_p = np.where(y == 1, p, 1 - p)
        log_loss = -np.log(correct_p) if np.all(correct_p > 0) else None
        by_arm[name] = {"brier": brier, "log_loss": log_loss}
        bins, ties = confidence_bins(p, y)
        report["arms"][name] = {"brier": float(brier.mean()), "log_loss": float(log_loss.mean()) if log_loss is not None else None,
                                "zero_support_outcomes": int((correct_p == 0).sum()), "direction_ties": ties,
                                "home_calibration": slope_profile(p, y), "preferred_side_bins": bins}
    for baseline in ("raw", "neutral"):
        diffs = {}
        for metric in ("brier", "log_loss"):
            a, b = by_arm["challenger"][metric], by_arm[baseline][metric]
            if a is None or b is None:
                diffs[metric] = None
                continue
            diff = a - b
            diffs[metric] = {"mean": float(diff.mean()), "iid_game_95": bootstrap_interval(diff, range(len(y))),
                             "game_date_95": bootstrap_interval(diff, days)}
        report["paired_differences"]["challenger_minus_" + baseline] = diffs
    return report


def plot(report, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter

    fig, axes = plt.subplots(1, 2, figsize=(9.8, 5.1), sharey=True)
    fig.subplots_adjust(top=.79, left=.09, right=.98, bottom=.24, wspace=.14)
    fig.suptitle("ATS reliability at the recorded spread", fontsize=18, fontweight="bold", y=.98)
    dates = report["pacific_game_dates"]
    date_label = dates[0] if len(dates) == 1 else f"{dates[0]} to {dates[-1]}"
    fig.text(.5, .872, f"{report['sport'].upper()}   •   {date_label}   •   {report['n_decisive']} decisive games",
             ha="center", color="#334155")
    for ax, arm, title, color in zip(axes, ["raw", "challenger"], ["Original forecast", "Recalibrated forecast"],
                                     ["#235f94", "#a44418"]):
        ax.plot([.5, 1.], [.5, 1.], linestyle="--", color="#8a96a3", linewidth=1.1)
        for b in report["arms"][arm]["preferred_side_bins"]:
            if not b["games"]:
                continue
            x, rate = b["mean_confidence"], b["hit_rate"]
            lo, hi = b["hit_rate_95"]
            ax.errorbar(x, rate, yerr=[[rate-lo], [hi-rate]], fmt="o", color=color, capsize=4, linewidth=1.8)
            ax.annotate(f"{b['correct']}/{b['games']}", (x, rate), xytext=(7, 6), textcoords="offset points", color=color)
        ax.set(title=title, xlim=(.48, 1.02), ylim=(-.035, 1.035), xlabel="Mean predicted cover probability")
        ax.xaxis.set_major_formatter(PercentFormatter(1))
        ax.yaxis.set_major_formatter(PercentFormatter(1))
        ax.grid(axis="y", color="#e1e5e9", alpha=.9)
        ax.spines[["top", "right"]].set_visible(False)
    axes[0].set_ylabel("Observed cover rate for the preferred side")
    fig.text(.09, .08, "Labels show covers / games in 10-point confidence bins. Dashed line shows perfect calibration.",
             fontsize=9, color="#334155")
    fig.text(.09, .042, "Bars show exact 95% binomial intervals under independent games. Empty bins have no observations.",
             fontsize=9, color="#334155")
    fig.savefig(path, dpi=160, metadata={"Software": "sports-model"})
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Native evaluate-ats JSON, or compressed CBB replay bundle")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--plot", type=Path)
    args = parser.parse_args()
    source = args.input.read_bytes()
    payload = json.loads(gzip.decompress(source) if args.input.suffix == ".gz" else source)
    result = diagnose(payload.get("ats_input", payload))
    result["source_file_sha256"] = hashlib.sha256(source).hexdigest()
    result["code_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists() or (args.plot and args.plot.exists()):
        raise FileExistsError("Supply new diagnostic output paths")
    if args.plot:
        args.plot.parent.mkdir(parents=True, exist_ok=True)
        plot(result, args.plot)
    with args.output.open("x") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
