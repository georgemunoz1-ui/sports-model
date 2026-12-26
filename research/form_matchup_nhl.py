"""October fixed-parent NHL regular-season study, including overtime/shootout."""
from research import form_matchup_goal_sports as archive

BASELINE_ID = "nhl.fixed_parent.03ce6285cdbfaa24.research"
EVAL_SEASONS = ("2026",)
RATE_DESCRIPTION = ("NHL goals per game, including overtime and one shootout-deciding goal. Score-based "
                    "defensive suppression lacks shot quantity/quality and confirmed-goalie context. "
                    "ESPN 2026 denotes the complete 2025–26 regular season. Challenger history "
                    "uses the earlier of the parent UTC boundary and the assumed 48-hour result lag at cutoff.")
PRICE_DESCRIPTION = ("Odds-API.io archived DraftKings full-game (OT/SO) moneyline, home puck line and total "
                     "decimal pairs. The native game and converted full-game score match the publisher. Individual "
                     "quote observation times and a contemporaneous rules snapshot are missing.")
SOURCES = archive.source_pins("nhl", "879fda1444abdb4ae1c0fd6a365f573329ea3ff8dae80ccf05ea4f196fba3094",
                              "32148cc9bce85dcbfeba3c532f01156df206bd141a0471ef34d99f1d5ddec576")
UNAVAILABLE_MODELS = {
    "nhl.initial_causal_score.research.v1": "Daily fitted versions lack version-matched out-of-time controls for this full fold; separate October fixed-parent controls evaluated.",
    "nhl.availability.final_margin.research.v1": "No season-length cutoff-aligned both-team availability and original out-of-fit head series.",
    "nhl.initial_causal_score.operational_rest_candidate.v1": "Archived operational rest candidate has five game-specific examples, insufficient chronological season controls.",
    "nhl.margin.empirical.research.ce191ef893a5dd16.cdf.971cd24841edf05d": "CDF fitted at opening of the 2025–26 evaluation season; no pre-evaluation out-of-fit challenger training cohort."
}


def load():
    return archive.load("nhl", BASELINE_ID, SOURCES)
