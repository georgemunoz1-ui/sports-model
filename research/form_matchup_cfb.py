"""Archived FBS models evaluated within a broader FBS/FCS regular-season census."""
from datetime import datetime
import gzip
import hashlib
import io
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from models.common.discrete_research import digest
from research import form_matchup_goal_sports as shared

ROOT = Path(__file__).resolve().parents[1]
FILE = "data/research/form_matchup/cfb_2021_2026.json.gz"
FIXED = "data/research/distribution_replay_20261007/cfb/margin_cohort.json.gz"
SOURCES = {FILE: 'e5189edad40f8c160ad48aaa08ef7ea8b90bd91bb7da2db412e4c30b25dfe38b', FIXED: "b8d2cae7a00b862da01cef764df628262a5448f82b3550f2f13d793bd04fc9c5"}
for suffix, checksum in {
    "empirical.json": "0c0cded43e7ad50d93817afe81aa2b94d8ac0e7da5f818d01f332fe4c78d31d2",
    "conditional_scale.json": "2bf34e1827bace1f88fae31bf605555abc8c4c4cc503617697d44178af8f3503",
    "frozen_distributions.json.gz": "32e2696868069d4ad5c39fa15276d1a1dc45dc4fc694ed8d0be64bfad48de946",
}.items():
    SOURCES["data/research/distribution_replay_20261007/cfb/margin_" + suffix] = checksum
FEATURES_FILE = "data/cfb/model/cfb_v1_features.parquet"
ARCHIVED_OOF = "data/cfb/model/cfb_v1_oof.parquet"
PROFILE_RECORD = "data/cfb/model/CFB_V2_LIFECYCLE_2026-08-28.json"
OPENER_ID = "cfb.fbs.elo_context_logit.v1_0.week1_shadow"
OPENER_REPLAY = OPENER_ID + ".reconstructed_weekly_fit"
ALTERNATE_IDS = (OPENER_REPLAY,)
RECONSTRUCTION_EVIDENCE = {}
SOURCES.update({
    FEATURES_FILE: "30dc3cc56cb959cd36c184877525a32ee5d75416dd11cab82d90f980c1a46b90",
    ARCHIVED_OOF: "de3a1911a7eab70db00ae6c7a684dd788727f775b8d7be1092a6abd1ffe7059e",
    PROFILE_RECORD: "f02b92c219d21995dfc5fca7ffcaca1b83475a64988390cf0b896f859cfced9f",
    "harness/cfb_forecast_0829.py": "faead7713142ea813a00222f391f85f082d61d9bcb929c1feb6d5919b8001f8c",
    "harness/cfb_v1_port.py": "5f3454c780cebf32a2ba193cf9537dc1fb1b5d5d405ad54482f7c7ce1488926a",
})
FIXED_ID = "cfb.fixed_parent.69a37eacd4269467.research"
BASELINE_ID = "cfb.fbs.elo_form_logit_ridge.v1_0.shadow"
EVAL_SEASONS = ("2025", "2026")
RATE_DESCRIPTION = ("Full-game points scored and allowed. Source is the October cfbfastR schedule "
                    "plus the ESPN FCS group scoreboard through Oct 18; FCS games with no stored "
                    "control remain in coverage. The weekly freeze precedes the first FBS matchup with a 24-hour result lag. 2026 is a partial season.")
PRICE_DESCRIPTION = ("Two-sided historical DraftKings cfbfastR lines and prices where exact game "
                     "and team identities match. The source through 2025 lacks quote observation "
                     "clocks. Later published consensus cannot supply an individual book price.")
UNAVAILABLE_MODELS = {
    "cfb.division_i.opponent_adjusted_paired_scores.v1.research": "Open PR #153 defines the all-Division-I paired-score research model. Its three November weekend exercises do not supply prior and evaluation controls for this historical fold.",
    "cfb.fbs.elo_context_logit.v1_0.week1_shadow": "Separate opener head; its archived per-event probability vector was not identified.",
    "cfb_efficiency:personnel": "Availability model requires a separately fitted and dated two-team personnel snapshot.",
    "cfb.margin_distribution.v1": "A distribution child of a margin head; the archive does not pair this child with a separate fitted point forecaster.",
    "cfb.spread_simulator.v1": "Conditional pricing engine on parent margin distribution; no independent head to refit.",
    "cfb.joint_final_score.knn256.v1.research": "No matched chronological archive of KNN score forecasts and results.",
    "cfb.fbs.epa_talent_hgb.v2_0.challenger": "Lifecycle evidence covers an unqualified challenger; a paired prediction archive is unavailable.",
}
ODDS = ("home_ml", "away_ml", "home_spread", "total_line", "home_spread_odds", "away_spread_odds", "over_odds", "under_odds")


def load_sources():
    raw = (ROOT / FILE).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCES[FILE]:
        raise ValueError("CFB historical source digest mismatch")
    games = json.loads(gzip.decompress(raw))
    indexed = {g["event_id"]:g for g in games}
    frozen = (ROOT / FIXED).read_bytes()
    if hashlib.sha256(frozen).hexdigest() != SOURCES[FIXED]:
        raise ValueError("CFB fixed parent digest mismatch")
    blocks = json.loads(gzip.decompress(frozen))
    for rows in blocks.values():
        for r in rows:
            g = indexed.get(r["event_id"])
            if g is None:
                continue
            if (r["parent_model_id"] != FIXED_ID or r["market_input"] or
                    r["observed"] != g["home_score"] - g["away_score"] or
                    datetime.fromisoformat(r["start_time_utc"]) != datetime.fromisoformat(g["start"]) or
                    FIXED_ID in g["models"]):
                raise ValueError("CFB fixed parent joint identity mismatch")
            g["models"][FIXED_ID] = {"p":None,"margin":r["predicted_mean"],"total":None}
    for g in games:
        # Exact integers have no admitted CFB push law. Preserve the source handicap for audit.
        if g.get("home_spread") is not None and float(g["home_spread"]).is_integer():
            g["recorded_home_spread"] = g.pop("home_spread")
        g["start_utc"] = g["start"]
        for key in ODDS:
            g.setdefault(key, None)
        g["home_rate"], g["away_rate"] = g["home_score"], g["away_score"]
        vals = g["models"].get(BASELINE_ID, {})
        g.update({f"base_{k}": vals.get(k) for k in ("p", "margin", "total")})
        g["date"] = datetime.fromisoformat(g.pop("start")).astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()
    return games


def _pinned(path):
    return shared.read_pinned(path, SOURCES[path.relative_to(ROOT).as_posix()])


def validate_child_fit(artifact, phases):
    training = phases["residual"]
    later = phases["calibration"] + phases["evaluation"]
    training_ids = {r["event_id"] for r in training}
    last_result = max(datetime.fromisoformat(r["result_available_at"]) for r in training)
    first_use = min(datetime.fromisoformat(r["forecast_cutoff"]) for r in later)
    fit = datetime.fromisoformat(artifact["fit_as_of_utc"])
    if (artifact["training_sha256"] != digest(training)
            or artifact["training_event_ids"] != sorted(training_ids)
            or len(training_ids) != len(training) or artifact["training_n"] != len(training)
            or training_ids.intersection(r["event_id"] for r in later)
            or datetime.fromisoformat(artifact["last_result_available_at"]) != last_result
            or not last_result < fit <= first_use):
        raise ValueError("CFB child training chronology or membership mismatch")



def _opener_controls():
    """Reproduce the weekly fitting recipe. The named frozen per-game vectors are absent."""
    import numpy as np
    import pyarrow.parquet as pq
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    for name in ("harness/cfb_forecast_0829.py", "harness/cfb_v1_port.py"):
        _pinned(ROOT / name)
    feat = pq.read_table(io.BytesIO(_pinned(ROOT / FEATURES_FILE))).to_pandas()
    oof = pq.read_table(io.BytesIO(_pinned(ROOT / ARCHIVED_OOF))).to_pandas()
    spec = json.loads(_pinned(ROOT / PROFILE_RECORD))["week1_finding"]["week1_arm_adopted"]
    cols = ["elo_diff_with_home_advantage", "neutral_site", "conference_game"]
    if spec["model_id"] != OPENER_ID or spec["features"] != cols:
        raise ValueError("Opener recipe identity mismatch")
    fbs = feat[(feat.home_division == "fbs") & (feat.away_division == "fbs")]
    reference = oof[oof.week == 1].set_index("game_id", verify_integrity=True)
    probability, outcomes, ids, bounds = [], [], [], {}
    for season in range(2011, 2026):
        target = fbs[(fbs.season == season) & (fbs.week == 1)]
        cutoff = target.kick.min()
        training = fbs[fbs.kick < cutoff]
        if len(training) < 500 or training.season.nunique() < 5 or set(training.game_id) & set(target.game_id):
            raise ValueError("CFB week-one native training cutoff mismatch")
        model = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                              LogisticRegression(C=1.0,max_iter=2000))
        model.fit(training[cols], training.home_win)
        probability.extend(model.predict_proba(target[cols])[:,1])
        outcomes.extend(target.home_win)
        ids.extend(int(i) for i in target.game_id)
        bounds[str(season)] = {"training_n":len(training), "latest_training_start":training.kick.max().isoformat(),
                               "earliest_scored_start":cutoff.isoformat(), "native_numeric_week1":len(target)}
    if (len(set(ids))!=len(ids) or set(ids)!=set(reference.index) or
            list(reference.loc[ids,"y"])!=outcomes):
        raise ValueError("CFB opener census/label mismatch")
    p = np.asarray(probability)
    y = np.asarray(outcomes)
    lgt = np.log(np.clip(p,1.e-6,1-1.e-6) / (1-np.clip(p,1.e-6,1-1.e-6)))
    cal = LogisticRegression(C=1.e6,max_iter=2000).fit(lgt.reshape(-1,1), y)
    actual = {"n_games":len(p), "n_seasons":len(bounds), "brier":round(float(np.mean((p-y)**2)),5),
              "calibration_intercept":round(float(cal.intercept_[0]),3),
              "calibration_slope":round(float(cal.coef_[0,0]),3)}
    expected = {k:spec[k] for k in actual}
    passed = actual == expected
    receipt = dict(observed=actual, expected=expected, verified=passed, source_train_folds=bounds,
                   retained_event_vector=False,
                   source_scope="Original numeric week 1 includes postseason records; evaluation retains regular season only.")
    if not passed:
        UNAVAILABLE_MODELS[OPENER_REPLAY] = "Fixed week-one recipe did not reproduce the published rounded diagnostics."
    controls = {"CFB:"+str(eid):float(v) for eid,v in zip(ids,p)} if passed else {}
    return controls,receipt

def load():
    """Replay the two fitted CFB margin laws only on hosted Actions."""
    games = load_sources()
    base = shared.REPLAY / "cfb"
    cohort_raw = _pinned(ROOT / FIXED)
    phases = json.loads(gzip.decompress(cohort_raw))
    for variant in ("empirical", "conditional_scale"):
        validate_child_fit(json.loads(_pinned(base / ("margin_" + variant + ".json"))), phases)
    heads = {"margin": shared.cohort(cohort_raw, FIXED_ID, "cfb", "margin")}
    children = shared.distribution_controls("cfb", heads, _pinned)
    for g in games:
        for mid, child in children.pop(g["event_id"], {}).items():
            if FIXED_ID not in g["models"] or mid in g["models"] or child["p"] is not None:
                raise ValueError("CFB child scope mismatch")
            g["models"][mid] = child
    if children:
        raise ValueError("CFB child absent from source schedule")
    openers, receipt = _opener_controls()
    accepted = {}
    for g in games:
        if g["event_id"] in openers and g["scope"] == "fbs/fbs":
            g["models"][OPENER_REPLAY] = {"p":openers[g["event_id"]],"margin":None,"total":None}
            accepted[g["season"]] = accepted.get(g["season"],0) + 1
    receipt["regular_season_controls_before_history_checks"] = accepted
    RECONSTRUCTION_EVIDENCE[OPENER_REPLAY] = receipt
    print("CFB_OPENER_REPRODUCTION", json.dumps(receipt,sort_keys=True))
    return games
