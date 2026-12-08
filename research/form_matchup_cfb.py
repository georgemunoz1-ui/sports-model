"""Archived FBS models evaluated within a broader FBS/FCS regular-season census."""
from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from pipelines.cards.close_benchmark_source import CFB_MODELS

ROOT = Path(__file__).resolve().parents[1]
FILE = "data/research/form_matchup/cfb_2021_2026.json.gz"
FIXED = "data/research/distribution_replay_20261007/cfb/margin_cohort.json.gz"
SOURCES = {FILE: 'e5189edad40f8c160ad48aaa08ef7ea8b90bd91bb7da2db412e4c30b25dfe38b', FIXED: "b8d2cae7a00b862da01cef764df628262a5448f82b3550f2f13d793bd04fc9c5"}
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
    "cfb.fbs.elo_context_logit.v1_0.week1_shadow": "Separate opener head; its archived per-event probability vector was not identified.",
    "cfb_efficiency:personnel": "Availability model requires a separately fitted and dated two-team personnel snapshot.",
    "cfb.margin_distribution.v1": "A distribution child of a margin head; the archive does not pair this child with a separate fitted point forecaster.",
    "cfb.spread_simulator.v1": "Conditional pricing engine on parent margin distribution; no independent head to refit.",
    "cfb.joint_final_score.knn256.v1.research": "No matched chronological archive of KNN score forecasts and results.",
    "cfb.fbs.epa_talent_hgb.v2_0.challenger": "Lifecycle evidence covers an unqualified challenger; a paired prediction archive is unavailable.",
}
ODDS = ("home_ml", "away_ml", "home_spread", "total_line", "home_spread_odds", "away_spread_odds", "over_odds", "under_odds")


def load():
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
