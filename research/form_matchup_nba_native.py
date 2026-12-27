"""October fixed NBA scoring parent evaluated with its own cutoff and archived inputs."""
from research import form_matchup_goal_sports as archive
from research import form_matchup_nba as efficiency

BASELINE_ID = "nba.fixed_parent.8b20d506d255dd14.research"
EVAL_SEASONS = ("2026",)
RATE_DESCRIPTION = efficiency.RATE_DESCRIPTION.split("Winner, margin")[0] + (
    " This cohort uses the separate October 7 fixed causal-score parent and embargo. "
    "Team rates are missing before the shared three-season possession archive."
)
PRICE_DESCRIPTION = efficiency.PRICE_DESCRIPTION
NATIVE_SOURCES = archive.source_pins("nba","661ee6218650d8a2a3f931dbf6c3c3e40aaa6a8bf8c6c6bf1fc8867d2c0e470c")
SOURCES = {**NATIVE_SOURCES, **{k:v for k,v in efficiency.SOURCES.items() if k != efficiency.ALTERNATE_SOURCE}}


def load():
    rows = archive.load("nba",BASELINE_ID,NATIVE_SOURCES)
    boxes = {g["event_id"]:g for g in efficiency._load_primary()}
    for row in rows:
        g = boxes.get(row["event_id"])
        row.update(home_rate=None,away_rate=None)
        if g is None:
            continue
        if (row["home_score"],row["away_score"],row["home_team"],row["away_team"],row["start_utc"]) != (
            g["home_score"],g["away_score"],g["home"],g["away"],g["start_utc"]):
            raise ValueError("NBA cross-archive box identity conflict")
        row.update({k:v for k,v in g.items() if k.endswith(("_ml","_odds","_decimal","_rate"))
                    or k in ("home_spread","total_line")})
    return rows

UNAVAILABLE_MODELS = {
    "nba.initial_causal_score.research.v1": "The dated daily parent fits differ from the fixed October parent used here.",
    "nba.availability.final_margin.research.v1": "Both-team as-of availability histories and paired out-of-fit forecasts are absent on these folds.",
    "nba.efficiency_monte_carlo.v1": "No version-matched pregame efficiency inputs and historical score draws in this study.",
    "nba.efficiency_monte_carlo.v1_1.defense_direction_fix.shadow": "Historical fitted defense-direction and dated availability inputs are missing.",
    "nba_efficiency:personnel": "The matched two-season archive has no fitted personnel-only increment.",
}
