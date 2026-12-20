"""Paired, decided-only forecast vs recorded benchmark diagnostics.

python -m research.accuracy_v2.brier_decomp_audit --csv paired.csv --bins 10
Each row must describe one event at the same side, line and settlement.
Recorded probabilities are grading references only.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from math import fsum

from .scoring import binary_scores


@dataclass(frozen=True)
class BinSummary:
    bin_idx: int
    n: int
    mean_prob: float
    obs_rate: float
    reliability_contrib: float
    resolution_contrib: float


@dataclass(frozen=True)
class BrierDecomposition:
    n: int
    base_rate: float
    brier: float
    reliability: float
    resolution: float
    uncertainty: float
    bins: list[BinSummary]
    bin_correction: float = 0.0
    within_variance: float = 0.0
    within_covariance: float = 0.0


def brier_decomposition(probs, outcomes, *, n_bins=10) -> BrierDecomposition:
    """Raw BS = REL - RES + UNC + within-bin Var(p) - 2 Cov(p,y).

    The last two terms are averaged over bins by occupancy. They vanish
    when each occupied bin contains a single distinct probability.
    """
    score = binary_scores(probs, outcomes, bins=n_bins)
    b = score["binned"]
    rate = fsum(outcomes) / score["n"]
    rows = []
    for g in b["bins"]:
        p, y, w = g["forecast"], g["frequency"], g["mass"]
        rows.append(BinSummary(g["bin"], g["n"], p, y, w*(p-y)**2, w*(y-rate)**2))
    return BrierDecomposition(score["n"], rate, score["brier"], b["reliability"],
                              b["resolution"], b["uncertainty"], rows, b["bin_correction"],
                              b["within_variance"], b["within_covariance"])


def _market(name):
    key = name.strip().upper()
    return {"TOTALS": "TOTAL", "SPREAD": "ATS", "MONEYLINE": "ML"}.get(key, key)


def load_paired_csv(path, market):
    target = _market(market)
    model, reference, outcomes = [], [], []
    seen = set()
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = csv.DictReader(fh)
        fields = rows.fieldnames or []
        if len(set(fields)) != len(fields) or not {"market", "model_prob", "market_prob", "outcome"} <= set(fields):
            raise ValueError("Expected unique paired CSV headers")
        for row in rows:
            if None in row or None in row.values():
                raise ValueError(f"Malformed row {rows.line_num}")
            if _market(row["market"]) != target:
                continue
            raw = row["outcome"].strip().upper()
            if raw in ("", "PUSH", "VOID", "TIE"):
                continue
            y = float(raw)
            if y == .5:
                continue
            p, q = float(row["model_prob"]), float(row["market_prob"])
            if y not in (0, 1) or not (0 <= p <= 1 and 0 <= q <= 1):
                raise ValueError(f"Invalid paired values at row {rows.line_num}")
            if "game_id" in row:
                key = row["game_id"].strip()
                if not key or key in seen:
                    raise ValueError(f"Missing or repeated game at row {rows.line_num}")
                seen.add(key)
            model.append(p)
            reference.append(q)
            outcomes.append(y)
    return model, reference, outcomes


def format_report(label, mod, mkt):
    if mod.n != mkt.n or mod.base_rate != mkt.base_rate:
        raise ValueError("Mismatched cohorts")
    rel = mod.reliability - mkt.reliability
    lost = mkt.resolution - mod.resolution
    residual = mod.bin_correction - mkt.bin_correction
    verdict = "MIXED / PARITY"
    if mod.brier > mkt.brier + 1e-12:
        if rel > max(abs(lost), abs(residual)):
            verdict = "RELIABILITY-DOMINATED"
        elif lost > max(abs(rel), abs(residual)):
            verdict = "RESOLUTION-DOMINATED"
        elif abs(residual) >= max(abs(rel), abs(lost)):
            verdict = "MIXED / PARITY (bin sensitive)"
    elif mod.brier < mkt.brier - 1e-12:
        verdict = "MODEL LOWER BRIER"
    skill = f"{1-mod.brier/mkt.brier:.2%}" if mkt.brier else "undefined"
    lines = [f"=== {label} (n={mod.n}, base_rate={mod.base_rate:.6f}) ===",
             f"{'Metric':<16} {'Model':>11} {'Market':>11} {'Delta (M-K)':>12}"]
    for name in ("base_rate", "brier", "reliability", "resolution", "uncertainty", "within_variance", "within_covariance", "bin_correction"):
        a, b = getattr(mod, name), getattr(mkt, name)
        lines.append(f"{name.capitalize():<16} {a:11.7f} {b:11.7f} {a-b:+12.7f}")
    lines.extend([f"BSS vs Market   {skill}", f"Diagnostic: {verdict} (descriptive only)"])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", required=True)
    parser.add_argument("--bins", type=int, default=10)
    args = parser.parse_args(argv)
    if args.bins < 2:
        parser.error("--bins must be at least 2")
    count = 0
    for market in ("ML", "ATS", "TOTAL"):
        p, q, y = load_paired_csv(args.csv, market)
        if not y:
            print(f"Skipping {market}: no decided pairs.")
            continue
        count += len(y)
        print(format_report(market, brier_decomposition(p, y, n_bins=args.bins),
                            brier_decomposition(q, y, n_bins=args.bins)))
    return int(count == 0)


if __name__ == "__main__":
    raise SystemExit(main())
