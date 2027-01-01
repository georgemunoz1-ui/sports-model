"""core/stacked_ridge_v4.py -- league-generic stacked-ridge fit WITH ridge-posterior standard errors.
Wraps the shipped NBA v4 fitter (same guards, recency weights, unweighted anchors, weighted sigma-fit scale), then adds
per-team off_se / def_se = sqrt(diag(sigma2 * inv(X'WX + ridge*I))), sigma2 = team_eff_sd^2 + shared_eff_sd^2 (per-100 residual var).
Adds min_median_team_games (CBB has ~360 teams: a global game floor alone does not make ratings identifiable)."""
from __future__ import annotations
import hashlib, json
import numpy as np, pandas as pd
import scipy.sparse as sp
from scripts import fit_nba_shadow_state_v4 as _v4   # single source of truth for the v4 fitter

def _canon_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps({k: v for k, v in payload.items() if k != "state_sha256"}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

def verify_state_sha256(state: dict) -> bool:
    return _v4.verify_state_sha256(state)

def fit_stacked_ridge_v4(games: pd.DataFrame, as_of_utc: str, league_id: str, ridge: float = 4.0, half_life_days: float | None = 21.0,
                         min_games: int = 150, oof_folds: int = 4, min_median_team_games: int = 8) -> dict:
    anchor = _v4._parse_as_of(as_of_utc)
    d = _v4._validate(games, anchor, min_games)
    tg = pd.concat([d["home_team"], d["away_team"]]).value_counts()
    if float(tg.median()) < min_median_team_games:
        _v4._fail("MIN_MEDIAN_TEAM_GAMES", f"median games/team {float(tg.median()):.1f} < {min_median_team_games}")
    st = _v4.fit_nba_state_v4(games, as_of_utc, ridge=ridge, half_life_days=half_life_days, min_games=min_games, oof_folds=oof_folds)
    tm = sorted(st["teams"]); ti = {t: i for i, t in enumerate(tm)}; T = len(tm)
    ii, jj, rows = [], [], 0
    for r in d.itertuples():
        ii += [rows, rows, rows + 1, rows + 1]; jj += [ti[r.home_team], T + ti[r.away_team], ti[r.away_team], T + ti[r.home_team]]; rows += 2
    X = sp.csr_matrix((np.ones(len(ii)), (ii, jj)), shape=(rows, 2 * T))
    if half_life_days is not None:
        age = (anchor - d["_ts"]).dt.total_seconds().values / 86400.0
        w = np.repeat(0.5 ** (np.maximum(age, 0.0) / half_life_days), 2)
    else:
        w = np.ones(rows)
    A = (X.T @ sp.diags(w) @ X).toarray() + ridge * np.eye(2 * T)
    sigma2 = st["parameters"]["team_eff_sd"] ** 2 + st["parameters"]["shared_eff_sd"] ** 2
    se = np.sqrt(np.maximum(np.diag(np.linalg.inv(A)) * sigma2, 0.0))
    for t in tm:
        st["teams"][t]["off_se"] = round(float(se[ti[t]]), 4); st["teams"][t]["def_se"] = round(float(se[T + ti[t]]), 4)
    st["league_id"] = league_id; st["diagnostics"]["posterior"] = "ridge Gaussian: sigma2*inv(X'WX+ridge*I); sigma2=team^2+shared^2"
    st["diagnostics"]["min_median_team_games"] = min_median_team_games
    st["state_sha256"] = _canon_hash(st)
    return st
