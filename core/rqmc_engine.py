"""core/rqmc_engine.py -- Randomized QMC (scrambled Sobol) game-market simulator with replicate SEs.
Convention: home_spread is the line ON THE HOME TEAM (home -3.5 => home_spread=-3.5). Home covers iff margin + home_spread > 0; push = 0.5.
Factors must be listed primary -> secondary -> tail_branch (Sobol balance is strongest on leading dimensions)."""
from __future__ import annotations
from dataclasses import dataclass
import numpy as np
from scipy.stats import norm, qmc

TIER_ORDER = {"primary": 0, "secondary": 1, "tail_branch": 2}

@dataclass(frozen=True)
class FactorSpec:
    name: str
    tier: str

def _sobol(d, seed):
    rng = np.random.default_rng(seed)
    try: return qmc.Sobol(d=d, scramble=True, rng=rng)
    except TypeError: return qmc.Sobol(d=d, scramble=True, seed=rng)

def simulate_game_markets(score_fn, factors, home_spread=None, total_line=None, m=12, n_replicates=16, seed=42):
    tiers = [TIER_ORDER[f.tier] for f in factors]
    if tiers != sorted(tiers): raise ValueError("FACTOR_ORDER: list primary, then secondary, then tail_branch")
    if n_replicates < 4: raise ValueError("N_REPLICATES_TOO_FEW")
    d = len(factors); R = n_replicates
    acc = {k: np.empty(R) for k in ("win", "cover", "over", "margin", "total", "m2", "t2")}
    for r in range(R):
        u = _sobol(d, seed + 1009 * r).random_base2(m)
        z = norm.ppf(np.clip(u, 1e-12, 1 - 1e-12))
        hp, ap = score_fn(z); mg = hp - ap; tt = hp + ap
        acc["win"][r] = np.mean(np.where(mg > 0, 1.0, np.where(mg == 0, 0.5, 0.0)))
        if home_spread is not None:
            c = mg + home_spread; acc["cover"][r] = np.mean(np.where(c > 0, 1.0, np.where(c == 0, 0.5, 0.0)))
        if total_line is not None:
            acc["over"][r] = np.mean(np.where(tt > total_line, 1.0, np.where(tt == total_line, 0.5, 0.0)))
        acc["margin"][r], acc["total"][r] = mg.mean(), tt.mean(); acc["m2"][r], acc["t2"][r] = (mg ** 2).mean(), (tt ** 2).mean()
    def est(k): return float(acc[k].mean()), float(acc[k].std(ddof=1) / np.sqrt(R))
    out = {"n_paths": R * (2 ** m), "home_win_p": est("win")[0], "home_win_p_se": est("win")[1],
           "mean_margin": est("margin")[0], "mean_total": est("total")[0],
           "margin_sd": float(np.sqrt(max(acc["m2"].mean() - acc["margin"].mean() ** 2, 0))),
           "total_sd": float(np.sqrt(max(acc["t2"].mean() - acc["total"].mean() ** 2, 0)))}
    if home_spread is not None: out["home_cover_p"], out["home_cover_p_se"] = est("cover")
    if total_line is not None: out["over_p"], out["over_p_se"] = est("over")
    return out
