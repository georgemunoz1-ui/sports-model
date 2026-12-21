"""Discovery only. Run python -m research.accuracy_v2.paired_resolution predictions.csv.

Evaluate archived NFL away ML arms. The cohort is fixed by the native gap,
never reselected by challenger output. No fitting or registration occurs.
"""
import argparse
import csv
from datetime import date
from decimal import Decimal
import hashlib
import io
import json
from pathlib import Path

import numpy as np

from .murphy_psl import breakdown, check


def _res_star(counts):
    """counts[draw,arm,bin,(occupancy,positives)]. Match breakdown's penalty."""
    n, k = counts[..., 0], counts[..., 1]
    rate = k / np.maximum(n, 1)
    total = n.sum(-1)
    base = k.sum(-1) / total
    penalty = rate * (1 - rate) / np.maximum(n - 1, 1)
    return (n * ((rate - base[..., None])**2 - penalty)).sum(-1) / total


def _sample(labels, y, keys, bins, draws, seed):
    keys_sorted = sorted(set(keys))
    if len(keys_sorted) < 2:
        raise ValueError("insufficient independent blocks")
    indices = {key: i for i, key in enumerate(keys_sorted)}
    # Bin sufficient statistics are additive. Each sampled block carries
    # all outcomes and all arms, even when it appears more than once.
    blocks = np.zeros((len(indices), labels.shape[1], bins, 2))
    for i, key in enumerate(keys):
        blocks[indices[key], np.arange(labels.shape[1]), labels[i]] += (1, y[i])
    rng = np.random.default_rng(seed)
    out = []
    for start in range(0, draws, 100):
        size = (min(100, draws - start), len(indices))
        sampled = rng.integers(len(indices), size=size)
        weights = np.zeros(size)
        np.add.at(weights, (np.arange(size[0])[:, None], sampled), 1)
        out.append(_res_star(np.einsum("dc,cabk->dabk", weights, blocks)))
    return np.concatenate(out)


def evaluate(rows, *, challenger="rest_interactions", baseline="conditional",
             bins=8, draws=10000, seed=42):
    """One matched decision per game. Inputs are assumed frozen by the producer."""
    if type(bins) is not int or bins < 2 or type(draws) is not int or draws < 100:
        raise ValueError("invalid bin or resample count")
    arms = (challenger, baseline, "native", "market")
    if len(set(arms)) != len(arms):
        raise ValueError("duplicate arm names")
    rows = sorted(rows, key=lambda r: r["game_id"])
    games, weeks, y, probs = [], [], [], []
    folds = {}
    for r in rows:
        gid = r["game_id"]
        key = int(r["season"]), int(r["week"])
        if not gid.startswith("%d_%02d_" % key) or not 1 <= key[1] <= 18:
            raise ValueError("NFL game/season-week mismatch")
        day, end = date.fromisoformat(r["day"]), date.fromisoformat(r["train_end"])
        if end >= day or folds.setdefault(key, end) != end:
            raise ValueError("inconsistent training cutoff")
        outcome = float(r["y"])
        p = [float(r[a]) for a in arms]
        for v in p:
            check(v, outcome)
        gap = abs(Decimal(str(r["native"])) - Decimal(str(r["market"])))
        if not Decimal(".04") <= gap < Decimal(".12"):
            raise ValueError("outside frozen native gap cohort")
        games.append(gid)
        weeks.append(key)
        y.append(outcome)
        probs.append(p)
    if not games or len(set(games)) != len(games):
        raise ValueError("empty or repeated game")
    labels = np.minimum((np.asarray(probs) * bins).astype(int), bins - 1)
    metrics = {a: breakdown(list(zip(col, y)), labels[:, i].tolist())
               for i, (a, col) in enumerate(zip(arms, zip(*probs)))}
    delta = {a: {"delta_res_star": metrics[challenger]["resolution_penalized"]
                 - metrics[a]["resolution_penalized"],
                 "delta_raw_brier": metrics[challenger]["brier_raw"] - metrics[a]["brier_raw"]}
             for a in arms[1:]}
    for name, keys in (("season_week", weeks), ("game", games)):
        boot = _sample(labels, y, keys, bins, draws, seed)
        for i, a in enumerate(arms[1:], 1):
            interval = np.quantile(boot[:, 0] - boot[:, i], [.025, .975])
            delta[a][name + "_res_star_ci95"] = interval.tolist()
    return dict(cohort="NFL regular season away ML, 4 <= native absolute gap pp < 12",
                games=len(games), weeks=len(folds), bins=bins, draws=draws, seed=seed,
                seasons=sorted(set(s for s, _ in folds)), challenger=challenger,
                ablation_baseline=baseline, metrics=metrics, challenger_minus=delta,
                positive_week_lower_bound=delta[baseline]["season_week_res_star_ci95"][0] > 0,
                method="Paired percentile intervals, fixed equal-width bins, fixed predictions. "
                       "Separate game and season-week resampling. No multiplicity correction, "
                       "refitting, serial dependence adjustment or causal attribution.",
                provenance="Historical discovery. Point-in-time evidence unverified.",
                prospective_credit=0, selection="NO_PICK", action_authority=False,
                official_units=0, market_overlay=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("--challenger", default="rest_interactions")
    parser.add_argument("--baseline", default="conditional")
    args = parser.parse_args()
    data = args.csv_path.read_bytes()
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError("missing or duplicated headers")
    result = evaluate(reader, challenger=args.challenger, baseline=args.baseline)
    result["input_sha256"] = hashlib.sha256(data).hexdigest()
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
