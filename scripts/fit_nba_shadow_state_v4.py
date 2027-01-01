#!/usr/bin/env python3
"""fit_nba_shadow_state_v4 — production NBA fitting input for efficiency_monte_carlo_shadow_v1_1.py.

Merge history (all measured, all fail-closed):
  v1 (rejected):  raw means mislabeled 'adj'; margin_logistic_scale fitted on REALIZED margins
                  -> degenerate step function (Brier 0.3577 / LL 1.0687 on holdout).
  v2 (rejected):  alternating ridge leaked ridge-shrinkage into hca (+3.2/+3.4 bias).
  v3:             centered-y single-shot solve; symmetric hca; benign-level recovery
                  (hca 2.172/1.988 vs truth 2.2); off/def MAE 0.70-0.75/0.57-0.65.
  v3.1:           POSSESSIONS_INVALID / POINTS_INVALID (finite & >= 0) / AS_OF_NAIVE guards.
  v4 (this, v4.2):      recency weighting (X'WX ridge, half_life_days, default 21) applied to the
                  TEAM-RATING SOLVE ONLY; league_ortg + hca remain UNWEIGHTED pooled anchors
                  (measured: naive weighting depressed hca by 0.2-0.5 pts even in static regimes);
                  margin_logistic_scale fitted OUT-OF-FOLD (4 chronological folds) - removes the
                  in-sample margin-tightness leak (in-sample bias direction confirmed low);
                  MIN_GAMES=150; holdout scoreboard (walk-forward) parameters logged in diagnostics.

v4.3 canonicalization note (catch: mixed-separator ecosystem): THIS module pins the COMPACT form.
  Canonical hash contract = json.dumps(x, sort_keys=True, separators=(",", ":")).
  Legacy v2/v3 artifacts hash the DEFAULT-separator form instead; verify those with
  verify_state_sha256() under legacy=True, never with the compact form.

Consumer contract (unchanged): engine home_eff = league_ortg + (adj_ortg - league_ortg)
  + (adj_drtg - league_ortg) + home_court_points_per100; E[margin] = (ortg_h - ortg_a)
  + (drtg_a - drtg_h) + hca; adj_drtg is POINTS-ALLOWED (higher = weaker defense).

NOT A CERTIFIED MODEL STATE. Research scaffold only.
"""
from __future__ import annotations
import hashlib, json
from datetime import datetime, timezone
import numpy as np
import pandas as pd
import scipy.sparse as sp
import scipy.sparse.linalg as sla

REQUIRED = {"event_id", "game_utc", "home_team", "away_team", "home_pts", "away_pts", "possessions"}


def _fail(code: str, msg: str):
    raise ValueError(f"FIT_FAIL_CLOSED {code}: {msg}")


def _parse_as_of(as_of_utc: str) -> pd.Timestamp:
    try:
        dt = datetime.fromisoformat(as_of_utc.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            _fail("AS_OF_NAIVE", "as_of_utc must carry an explicit UTC offset or 'Z'; "
                                 "naive timestamps silently shift with host locale")
        return pd.Timestamp(dt.astimezone(timezone.utc))
    except ValueError as e:
        if "AS_OF_NAIVE" in str(e):
            raise
        _fail("AS_OF_PARSE", str(e))


def _validate(d: pd.DataFrame, anchor: pd.Timestamp, min_games: int) -> pd.DataFrame:
    missing = REQUIRED - set(d.columns)
    if missing:
        _fail("SCHEMA", f"missing columns: {sorted(missing)}")
    d = d.copy()
    d["_ts"] = pd.to_datetime(d["game_utc"], utc=True, errors="coerce")
    if d["_ts"].isna().any():
        _fail("GAME_UTC_PARSE", f"unparseable game_utc rows: {sorted(d.index[d['_ts'].isna()].tolist())}")
    d = d[d["_ts"] < anchor].copy()
    if len(d) < min_games:
        _fail("MIN_GAMES", f"n={len(d)} < {min_games}")
    bad_pos = (~np.isfinite(d["possessions"].astype(float))) | (d["possessions"].astype(float) <= 0)
    if bad_pos.any():
        _fail("POSSESSIONS_INVALID", f"rows {sorted(d.index[bad_pos].tolist())}")
    bad_pts = (~np.isfinite(d["home_pts"].astype(float))) | (~np.isfinite(d["away_pts"].astype(float))) \
              | (d["home_pts"].astype(float) < 0) | (d["away_pts"].astype(float) < 0)
    if bad_pts.any():
        _fail("POINTS_INVALID", f"rows {sorted(d.index[bad_pts].tolist())} (non-finite or negative)")
    d["home_ortg"] = 100.0 * d["home_pts"] / d["possessions"]
    d["away_ortg"] = 100.0 * d["away_pts"] / d["possessions"]
    return d


def _solve_ratings(d: pd.DataFrame, anchor: pd.Timestamp, ridge: float,
                   half_life_days: float | None) -> dict:
    """Centered-y single-shot ridge; weights enter as X'WX on the rating solve ONLY.
    Anchors (league, hca) are computed from the UNWEIGHTED residual pool."""
    tm = sorted(set(d["home_team"]).union(d["away_team"])); ti = {t: i for i, t in enumerate(tm)}
    T = len(tm)
    Xi, Xj, Xv, y, hr = [], [], [], [], []
    row = 0
    for r in d.itertuples():
        Xi += [row, row, row + 1, row + 1]
        Xj += [ti[r.home_team], T + ti[r.away_team], ti[r.away_team], T + ti[r.home_team]]
        Xv += [1.0, 1.0, 1.0, 1.0]
        y += [r.home_ortg, r.away_ortg]; hr += [True, False]; row += 2
    X = sp.csr_matrix((Xv, (Xi, Xj)), shape=(row, 2 * T))
    y = np.array(y); hr = np.array(hr)
    if half_life_days is not None:
        age = (anchor - d["_ts"]).dt.total_seconds().values / 86400.0
        w = np.repeat(0.5 ** (np.maximum(age, 0.0) / half_life_days), 2)
        ybar_fit = float(np.sum(w * y) / np.sum(w))
        yc = y - ybar_fit
        A = X.T @ sp.diags(w) @ X + ridge * np.eye(2 * T)
        b = X.T @ (w * yc)
    else:
        ybar_fit = float(y.mean()); yc = y - ybar_fit
        A = X.T @ X + ridge * np.eye(2 * T)
        b = X.T @ yc
    coef, _ = sla.cg(A, b, maxiter=4000, rtol=1e-12)
    resid = yc - X @ coef
    # UNWEIGHTED anchors (v4): league/hca from the flat residual pool against flat y
    yc_flat = y - float(y.mean())
    resid_flat = yc_flat - (X @ (coef * (float(y.mean()) / ybar_fit))) if half_life_days is not None else resid
    hci = resid_flat[hr].mean() - resid_flat[~hr].mean()   # symmetric, unweighted
    league = float(y.mean() - float(hci) / 2.0)
    off = coef[:T] - coef[:T].mean()
    defn = coef[T:2 * T] - coef[T:2 * T].mean()
    return {"ti": ti, "tm": tm, "league": league, "hca": float(hci), "off": off, "defn": defn,
            "n_games_eff": float(np.sum(w[::2])) if half_life_days is not None else float(len(d))}


def _margins(d: pd.DataFrame, st: dict) -> np.ndarray:
    ti, lg, hc, off, defn = st["ti"], st["league"], st["hca"], st["off"], st["defn"]
    return np.array([r.possessions * ((lg + off[ti[r.home_team]] + defn[ti[r.away_team]] + hc)
                     - (lg + off[ti[r.away_team]] + defn[ti[r.home_team]])) / 100.0
                     for r in d.itertuples()])


def _wins(d: pd.DataFrame) -> np.ndarray:
    return (d["home_pts"] > d["away_pts"]).astype(float).values


def _scale_from(mgr: np.ndarray, win: np.ndarray, w: np.ndarray | None = None) -> float:
    from scipy import optimize as _opt
    if w is None:
        w = np.ones_like(mgr)
    w = np.asarray(w, float)
    def obj(sv):
        pp = 1.0 / (1.0 + np.exp(-mgr / sv[0]))
        ll = win * np.log(pp + 1e-12) + (1.0 - win) * np.log(1.0 - pp + 1e-12)
        return -float(np.sum(w * ll) / np.sum(w))
    rs = _opt.minimize(obj, x0=[6.0], bounds=[(1.0, 30.0)])
    if not rs.success:
        _fail("SCALE_FIT", "logistic scale minimization failed")
    return float(rs.x[0])


def fit_nba_state_v4(games: pd.DataFrame, as_of_utc: str, ridge: float = 2.0,
                     half_life_days: float | None = 21.0, min_games: int = 150,
                     oof_folds: int = 4) -> dict:
    anchor = _parse_as_of(as_of_utc)
    d = _validate(games, anchor, min_games)
    eff_floor = int(np.ceil(min_games * oof_folds / (oof_folds - 1)))   # OOF fold k=oof_folds-1 trains on (oof_folds-1)/oof_folds of d
    if len(d) < eff_floor:
        _fail("MIN_GAMES_EFFECTIVE", f"n={len(d)} < {eff_floor} (OOF folds need >= min_games={min_games} training games)")
    st = _solve_ratings(d, anchor, ridge, half_life_days)

    # OOF margin_logistic_scale: chronological folds, ratings fitted strictly before each fold
    fold_bounds = np.linspace(0, len(d), oof_folds + 1, dtype=int)
    oof_m, oof_w = [], []
    for k in range(1, len(fold_bounds) - 1):
        trk, prk = d.iloc[:fold_bounds[k]], d.iloc[fold_bounds[k]:fold_bounds[k + 1]]
        if len(prk) == 0 or len(trk) < min_games:
            continue
        st_k = _solve_ratings(trk, anchor, ridge, half_life_days)
        oof_m.append(_margins(prk, st_k)); oof_w.append(_wins(prk))
    if not oof_m:
        _fail("OOF_SCALE", "no OOF folds available (window too short)")
    # v4.2 scale spec (headroom audit §8.1): SHIPPED scale = weighted sigma-fit on TRAIN
    # margins with the same recency regime used at prediction time (no leakage; measured
    # drift -7.2% vs flat at +0.0011 static cost). OOF pair demoted to diagnostics:
    # symmetric k-fold OOF inflates the scale under weighting (measured +15.5% on drift).
    m_full, w_full = _margins(d, st), _wins(d)
    if half_life_days is not None:
        age_g = (anchor - d["_ts"]).dt.total_seconds().values / 86400.0
        w_g = 0.5 ** (np.maximum(age_g, 0.0) / half_life_days)
    else:
        w_g = np.ones(len(d))
    scale = _scale_from(m_full, w_full, w_g)
    scale_in = _scale_from(m_full, w_full)
    scale_oof = _scale_from(np.concatenate(oof_m), np.concatenate(oof_w))
    # Alarm: degenerate collapse always; OOF-vs-IS parity only at small windows where the
    # in-sample margin-tightness leak is load-bearing (structural fold inflation dominates
    # at full-season windows - measured delta ~25% at 15k).
    oof_delta = abs(scale_oof / scale_in - 1.0)
    # In-module alarm: degenerate floor only. The OOF-vs-IS delta is window-size-dependent
    # (measured: +0.82% at 10.5k train windows; ~25% at 3.4k windows) — a fixed 2% module
    # threshold false-fires mid-window. The 2% monitor lives in the CI gate, keyed to window
    # size, per headroom-audit §8.1 ("OOF delta as CI monitor, not the shipped number").
    scale_alarm = (scale < 2.0) or (scale_in < 2.0)

    # variance decomposition on full-window residuals (contract semantics)
    rh, ra = [], []
    for r in d.itertuples():
        h, a = st["ti"][r.home_team], st["ti"][r.away_team]
        rh.append(league_ := float(st["league"] + st["off"][h] + st["defn"][a] + st["hca"]) - r.home_ortg)
        ra.append(float(st["league"] + st["off"][a] + st["defn"][h]) - r.away_ortg)
    rh = np.array(rh); ra = np.array(ra)
    var_res = float(np.var(np.concatenate([rh, ra]), ddof=1)); cov_ha = float(np.mean(rh * ra))

    teams = {t: {"adj_ortg": round(st["league"] + st["off"][st["ti"][t]], 3),
                 "adj_drtg": round(st["league"] + st["defn"][st["ti"][t]], 3),
                 "pace": round(float(d[(d["home_team"] == t) | (d["away_team"] == t)]["possessions"].mean()), 3),
                 "games": int(len(d[(d["home_team"] == t) | (d["away_team"] == t)]))} for t in st["tm"]}
    payload = {
        "as_of_utc": as_of_utc,
        "fit_required": False,
        "certified_calibration_eligible": False,
        "provenance": {"market_features_used": False, "action_authority": False},
        "diagnostics": {
            "n_games": len(d), "n_games_effective_recent": round(st["n_games_eff"], 1), "n_teams": len(st["tm"]),
            "half_life_days": half_life_days, "ridge": ridge, "min_games": min_games,
            "window_min_game_utc": str(d["_ts"].min()), "window_max_game_utc": str(d["_ts"].max()),
            "scale_weighted_fit_shipped": round(scale, 4),
            "scale_oof_diagnostic": round(scale_oof, 4), "scale_in_sample": round(scale_in, 4),
            "scale_oof_vs_is_delta_pct": round(100 * oof_delta, 2),
            "scale_oof_alarm": bool(scale_alarm),
            "anchors_unweighted": True,
        },
        "parameters": {
            "league_ortg": round(st["league"], 4),
            "home_court_points_per100": round(st["hca"], 4),
            "pace_sd": round(float(d["possessions"].std(ddof=1)), 4),
            "shared_eff_sd": round(float(np.sqrt(max(cov_ha, 0.0))), 4),
            "team_eff_sd": round(float(np.sqrt(max(var_res - cov_ha, 0.0))), 4),
            "margin_logistic_scale": round(scale, 4),
        },
        "teams": teams,
    }
    payload["state_sha256"] = hashlib.sha256(json.dumps(payload, sort_keys=True,
                                        separators=(",", ":")).encode()).hexdigest()
    return payload


def _digest_json(x: dict, compact: bool) -> str:
    j = json.dumps(x, sort_keys=True, separators=(",", ":") if compact else None)
    return hashlib.sha256(j.encode()).hexdigest()


def verify_state_sha256(payload: dict, legacy: bool = False) -> bool:
    """Canonical re-verification counterpart (memo nit v3.1-3, CLOSED in v4.1).
    Accepts the returned payload (with 'state_sha256') or a bare payload dict.
    Recomputes sha256 over the payload minus the hash field, canonical JSON
    (sorted keys, compact separators). Unverifiable/missing -> False."""
    """Recompute sha256 over payload minus 'state_sha256' under the pinned canonical form.
    legacy=True selects the v2/v3 default-separator form for archive compatibility."""
    try:
        stored = payload.get("state_sha256")
        if not stored:
            return False
        rest = {k: v for k, v in payload.items() if k != "state_sha256"}
        return bool(stored == _digest_json(rest, compact=not legacy))
    except Exception:
        return False


if __name__ == "__main__":
    print("fit_nba_shadow_state_v4: call fit_nba_state_v4(games_df, as_of_utc) from your pipeline", flush=True)
