"""Development-only historical OOF diagnostics. No candidate fitting or held-out scoring."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow

ROOT = Path(__file__).resolve().parents[2]
SPEC_PATH = ROOT / "research/calibration_v3_1/CFB_DEVELOPMENT_PREREG.json"
PREREG_COMMIT = "02db25bbd12688ca6781d9e1d3f088fc34efdf57"
DATA_COMMIT = "a3dbda78a07669302ce377aaa81df0cc4c3ce0c7"
DEV = (2011, 2022)
FINAL = (2023, 2025)
SEED = 20261128
REPS = 10000
KEY = ["game_id", "season", "week", "home_team", "away_team"]
OOF_COLS = KEY + ["margin", "pred_margin", "y", "p_model", "p_elo", "p_base_rate"]
FEATURE_COLS = KEY + ["kick", "home_division", "away_division", "home_margin", "home_win", "neutral_site"]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def verify_inputs(spec, path=SPEC_PATH):
    if (spec["data_commit"] != DATA_COMMIT or tuple(spec["development_seasons"]) != DEV
            or tuple(spec["sealed_final_seasons"]) != FINAL or spec["bootstrap"]["seed"] != SEED
            or spec["bootstrap"]["replications"] != REPS or spec["action_authority"] is not False
            or spec["official_units"] != 0):
        raise ValueError("PREREGISTRATION_CHANGED")
    if git("show", f"{PREREG_COMMIT}:{Path(path).relative_to(ROOT)}") != Path(path).read_text().strip():
        raise ValueError("PREREGISTRATION_BYTES_CHANGED")
    if subprocess.run(["git", "merge-base", "--is-ancestor", PREREG_COMMIT, "HEAD"], cwd=ROOT).returncode:
        raise ValueError("PREREGISTRATION_NOT_ANCESTOR")
    out = {}
    for name, entry in spec["inputs"].items():
        p = ROOT / entry["path"]
        if not p.is_file():
            raise ValueError("MISSING_PINNED_INPUT:" + name)
        sha = digest(p)
        if "sha256" in entry and sha != entry["sha256"]:
            raise ValueError("PINNED_INPUT_SHA256_MISMATCH:" + name)
        blob = git("hash-object", str(p))
        pinned_blob = git("rev-parse", f"{DATA_COMMIT}:{entry['path']}")
        if blob != pinned_blob or ("git_blob" in entry and blob != entry["git_blob"]):
            raise ValueError("PINNED_INPUT_GIT_BLOB_MISMATCH:" + name)
        out[name] = {"path": entry["path"], "sha256": sha, "git_blob": blob, "bytes": p.stat().st_size}
    return out


def load_development(spec):
    # Logical holdout isolation: only filter-selected rows enter this process.
    # Whole-file checksums are allowed; no held-out outcome is exposed/scored.
    oof = pd.read_parquet(ROOT / spec["inputs"]["oof"]["path"], engine="pyarrow",
                          columns=OOF_COLS, filters=[("season", ">=", DEV[0]), ("season", "<=", DEV[1])])
    history = pd.read_parquet(ROOT / spec["inputs"]["features"]["path"], engine="pyarrow",
                              columns=FEATURE_COLS, filters=[("season", "<=", DEV[1])])
    return reconcile(oof, history)


def reconcile(oof, history):
    oof, history = oof.copy(), history.copy()
    if oof.empty or not oof.season.between(*DEV).all() or history.empty or (history.season > DEV[1]).any():
        raise ValueError("HOLDOUT_ACCESS_OR_EMPTY_DEVELOPMENT")
    for name, f in (("oof", oof), ("history", history)):
        if f[KEY].isna().any().any() or f.game_id.duplicated().any():
            raise ValueError("INVALID_OR_DUPLICATE_ID:" + name)
        for col in ("season", "week"):
            v = pd.to_numeric(f[col], errors="raise")
            if not np.isfinite(v).all() or not (v == np.floor(v)).all() or (v < 0).any():
                raise ValueError("INVALID_SEASON_WEEK")
    if not isinstance(history.kick.dtype, pd.DatetimeTZDtype) or history.kick.isna().any():
        raise ValueError("MISSING_OR_NAIVE_HISTORICAL_KICKOFF")
    history["kick"] = history.kick.dt.tz_convert("UTC")
    numeric = oof[["margin", "pred_margin", "y", "p_model", "p_elo", "p_base_rate"]].to_numpy(float)
    if not np.isfinite(numeric).all() or not (oof.y == (oof.margin > 0).astype(int)).all():
        raise ValueError("NONFINITE_OR_WINNER_MARGIN_MISMATCH")
    if (oof.margin == 0).any() or not oof.margin.eq(np.round(oof.margin)).all():
        raise ValueError("UNSUPPORTED_FINAL_MARGIN")
    if not oof[["p_model", "p_elo", "p_base_rate"]].apply(lambda c: c.between(0, 1)).all().all():
        raise ValueError("INVALID_PROBABILITY")
    eligible = history.loc[history.home_division.eq("fbs") & history.away_division.eq("fbs")].copy()
    if eligible.empty:
        raise ValueError("EMPTY_FBS_HISTORY")
    if not eligible.neutral_site.isin([0, 1]).all():
        raise ValueError("INVALID_NEUTRAL_SITE")
    hist_kicks = np.sort(eligible.kick.astype("int64").to_numpy())
    first_kicks = np.sort(eligible.groupby("season").kick.min().astype("int64").to_numpy())
    dev = eligible.loc[eligible.season.between(*DEV)].copy()
    folds = dev.groupby(["season", "week"], sort=True).kick.min().rename("fold_cutoff").reset_index()
    cut = folds.fold_cutoff.astype("int64").to_numpy()
    folds["prior_train_games"] = np.searchsorted(hist_kicks, cut, side="left")
    folds["prior_train_seasons"] = np.searchsorted(first_kicks, cut, side="left")
    folds["eligible_original"] = (folds.prior_train_games >= 500) & (folds.prior_train_seasons >= 5)
    folds["thin_training"] = (folds.prior_train_games < 1000) | (folds.prior_train_seasons < 6)
    dev = dev.merge(folds, on=["season", "week"], validate="many_to_one")
    expected = dev.loc[dev.eligible_original]
    if set(oof.game_id) != set(expected.game_id):
        raise ValueError("DEVELOPMENT_COHORT_MISMATCH:missing=%d extra=%d" %
                         (len(set(expected.game_id)-set(oof.game_id)), len(set(oof.game_id)-set(expected.game_id))))
    f = oof.merge(expected, on=KEY, how="left", validate="one_to_one", indicator=True)
    if not f._merge.eq("both").all() or not f.margin.eq(f.home_margin).all() or not f.y.eq(f.home_win).all():
        raise ValueError("IDENTITY_ORIENTATION_OR_TARGET_MISMATCH")
    return f.drop(columns="_merge").sort_values(["season", "week", "game_id"]).reset_index(drop=True), folds


def moments(x, y):
    x, y = np.asarray(x, float), np.asarray(y, float)
    return np.array([len(x), x.sum(), y.sum(), x @ x, x @ y, y @ y], dtype=float)


def fit_moments(v):
    v = np.asarray(v, float)
    n, sx, sy, xx, xy, yy = np.moveaxis(v, -1, 0)
    with np.errstate(divide="ignore", invalid="ignore"):
        xss, yss = xx - sx*sx/n, yy - sy*sy/n
        cross = xy - sx*sy/n
        beta = np.where((n >= 2) & (xss > 0), cross/xss, np.nan)
        alpha = (sy - beta*sx)/n
        r2 = np.where((xss > 0) & (yss > 0), cross*cross/(xss*yss), np.nan)
    return alpha, beta, r2


def block_weights(block_keys, reps=REPS, seed=SEED, length=1):
    """Stratified within-season circular moving-block resampling, per-game weights downstream."""
    rng = np.random.default_rng(seed)
    seasons = np.asarray([k[0] for k in block_keys])
    weights = np.zeros((reps, len(block_keys)), dtype=np.int16)
    for season in np.unique(seasons):
        idx = np.flatnonzero(seasons == season)
        n = len(idx)
        starts = rng.integers(0, n, size=(reps, math.ceil(n / length)))
        drawn = ((starts[:, :, None] + np.arange(length)) % n).reshape(reps, -1)[:, :n]
        np.add.at(weights, (np.broadcast_to(np.arange(reps)[:, None], drawn.shape), idx[drawn]), 1)
    return weights


def interval(values, min_fraction=.99):
    a = np.asarray(values, float)
    finite = np.isfinite(a)
    if finite.mean() < min_fraction:
        return None
    return [float(x) for x in np.percentile(a[finite], [2.5, 97.5])]


def classify(beta, ci):
    if beta <= 0:
        return "BLOCKED_SIGN_IDENTITY_LEAKAGE_SUPPORT_AUDIT"
    if ci is None or ci[0] <= 0:
        return "INSUFFICIENT_PRECISION"
    lo, hi = ci
    if lo >= .9 and hi <= 1.1:
        return "PRACTICAL_EQUIVALENCE"
    if lo > 1.1:
        return "MATERIAL_COMPRESSION"
    if hi < .9:
        return "MATERIAL_OVER_PROJECTION"
    if lo > 1:
        return "COMPRESSION_DIRECTION_MATERIALITY_UNCERTAIN"
    if hi < 1:
        return "OVER_PROJECTION_DIRECTION_MATERIALITY_UNCERTAIN"
    return "INSUFFICIENT_PRECISION"


def describe(f, block_keys, weights_by_length, *, subgroup=False):
    if f.empty:
        return {"games": 0, "blocks": 0, "status": "NO_ROWS"}
    mm = moments(f.pred_margin, f.margin)
    a, b, r2 = fit_moments(mm)
    blocks = f.groupby(["season", "week"], sort=True)
    counts = len(blocks)
    table = {k: moments(g.pred_margin, g.margin) for k, g in blocks}
    matrix = np.stack([table.get(k, np.zeros(6)) for k in block_keys])
    boot = {}
    if counts >= 10 and np.isfinite(b):
        for length, weights in weights_by_length.items():
            if subgroup and length != 1:
                continue
            ba, bb, _ = fit_moments(weights @ matrix)
            boot[str(length)] = {"alpha_ci95": interval(ba), "beta_ci95": interval(bb),
                                 "finite_beta_draws": int(np.isfinite(bb).sum())}
    def finite(x):
        return float(x) if np.isfinite(x) else None
    def binary(p):
        p, y = np.asarray(p, float), f.y.to_numpy(float)
        observed = np.where(y == 1, p, 1-p)
        with np.errstate(divide="ignore"):
            ll = -np.log(observed).mean()
        return {"brier": float(np.mean((p-y)**2)), "log_loss": finite(ll),
                "zero_support_outcomes": int((observed == 0).sum()),
                "winner_accuracy": float(np.mean((p >= .5) == y))}
    err = f.margin-f.pred_margin
    ci = boot.get("1", {}).get("beta_ci95")
    return {"games":len(f), "blocks":counts, "alpha":finite(a), "beta":finite(b), "r_squared":finite(r2),
            "classification":classify(b, ci) if np.isfinite(b) else "DEGENERATE_PREDICTION_VARIANCE",
            "bootstrap":boot, "margin_mae":float(err.abs().mean()), "margin_rmse":float(np.sqrt((err**2).mean())),
            "margin_bias_actual_minus_predicted":float(err.mean()),
            "mean_predicted_margin":float(f.pred_margin.mean()), "mean_actual_margin":float(f.margin.mean()),
            "winner_metrics":{"incumbent":binary(f.p_model),"elo":binary(f.p_elo),"home_rate":binary(f.p_base_rate)},
            "prior_training_min_games":int(f.prior_train_games.min()),
            "prior_training_min_seasons":int(f.prior_train_seasons.min())}


def analyze(f, folds):
    keys = list(f.groupby(["season","week"],sort=True).size().index)
    weights = {length:block_weights(keys,length=length) for length in (1,2,4)}
    summary = describe(f, keys, weights)
    masks = {"nonneutral":f.neutral_site.eq(0), "neutral":f.neutral_site.eq(1),
             "season_2020":f.season.eq(2020), "exclude_2020":f.season.ne(2020),
             "early_week_le_2":f.week.le(2), "week_0":f.week.eq(0), "week_1":f.week.eq(1),
             "week_2":f.week.eq(2), "week_ge_3":f.week.ge(3), "thin_training":f.thin_training,
             "not_thin_training":~f.thin_training}
    masks.update({f"season_{s}":f.season.eq(s) for s in range(DEV[0], DEV[1]+1)})
    subs = {name:describe(f.loc[mask],keys,weights,subgroup=True) for name,mask in masks.items()}
    counts = {"development_games":len(f), "development_blocks":len(keys),
              "ineligible_original_training_blocks":int((~folds.eligible_original).sum()),
              "thin_training_blocks":int(f.loc[f.thin_training].groupby(["season","week"]).ngroups),
              "thin_training_games":int(f.thin_training.sum()),
              "neutral_games":int(f.neutral_site.sum()),
              "week_counts":{str(k):int(v) for k,v in f.groupby("week").size().items()}}
    return {"overall":summary,"subgroups":subs,"population":counts}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output-dir", type=Path, required=True)
    args = p.parse_args()
    spec = json.loads(SPEC_PATH.read_text())
    inputs = verify_inputs(spec)
    f, folds = load_development(spec)
    results = analyze(f, folds)
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=False)
    # All emitted row-level data are development-only, unchanged predictions.
    f[KEY + ["kick", "margin", "pred_margin", "y", "p_model", "p_elo", "p_base_rate",
             "neutral_site", "fold_cutoff", "prior_train_games", "prior_train_seasons",
             "thin_training"]].to_csv(out/"development_rows.csv", index=False)
    folds.to_csv(out/"fold_audit.csv", index=False)
    receipt = {"schema":"sports.cfb.margin_calibration_v3_1.development_diagnostic.v1",
               "generated_at_utc":datetime.now(timezone.utc).isoformat(), "preregistration_commit":PREREG_COMMIT,
               "preregistration_sha256":digest(SPEC_PATH), "code_commit":git("rev-parse","HEAD"),
               "runner_sha256":digest(__file__), "inputs":inputs,
               "versions":{"python":platform.python_version(),"numpy":np.__version__,
                           "pandas":pd.__version__,"pyarrow":pyarrow.__version__},
               "command":sys.argv, "development_seasons":list(DEV), "reserved_seasons":list(FINAL),
               "reserved_outcomes_scored":False, "candidate_fit_or_selection_performed":False,
               "historical_pit_authenticated":False, "qualification":"NO_PICK", "action_authority":False,
               "official_units":0, "release_health":"RED/HOLD", "market_overlay":"OFF",
               "limitations":spec["limitations"], "results":results}
    (out/"diagnostic.json").write_text(json.dumps(receipt,indent=2,allow_nan=False)+"\n")
    entries = {x.name:{"sha256":digest(x),"bytes":x.stat().st_size} for x in sorted(out.iterdir()) if x.is_file()}
    (out/"manifest.json").write_text(json.dumps(entries,indent=2)+"\n")
    print("DEVELOPMENT_DIAGNOSTIC_JSON", json.dumps(receipt, allow_nan=False, separators=(",",":")),flush=True)
    print("MANIFEST_SHA256",digest(out/"manifest.json"),flush=True)


if __name__ == "__main__":
    main()
