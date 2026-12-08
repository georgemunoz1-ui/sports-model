"""October fixed-parent MLS regular-season study, regulation including stoppage."""
from research import form_matchup_goal_sports as archive

BASELINE_ID = "mls.fixed_parent.10fec600d69ebf4d.research"
EVAL_SEASONS = ("2026",)
RATE_DESCRIPTION = ("MLS goals per regulation match, including stoppage time. Win/draw/loss probabilities "
                    "come from the parent Poisson home and away goal heads. Defensive suppression lacks event-level "
                    "expected goals and lineup data. The October 7 archive contains 405 completed 2026 league matches. "
                    "The rest of the calendar season is outside its capture. History admits starts before the "
                    "stricter parent UTC-day and assumed 48-hour-result-lag boundary.")
PRICE_DESCRIPTION = ("Football-Data.co.uk Bet365 three-way regulation closing moneyline decimals. Exact "
                     "oriented teams, kickoff and final scores are required. The source contains no individual quote "
                     "clock, handicap or total in the reviewed 2026 sample.")
SOURCES = archive.source_pins("mls", "a0ad4f07ef2c0b3bda9789d591c79390168cfd3395a72448e9ae2706d1de16e3",
                              "fe2cfbb80d3410bd083b24e9fca690904024305593af113046f034db2dac1fb9")
UNAVAILABLE_MODELS = {
    "mls.initial_causal_score.research.v1": "Daily fitted versions lack version-matched out-of-time controls for this fold; separate October fixed-parent controls evaluated."
}


def load():
    return archive.load("mls", BASELINE_ID, SOURCES)
