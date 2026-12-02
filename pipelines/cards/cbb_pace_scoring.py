"""Empirical full-game CBB total challenger using paired, prequential possession and scoring errors."""

import math
from collections import Counter

from models.common import discrete_research as D

MODEL = "cbb.pace_scoring.empirical.v1.research"
SETTLEMENT = "FULL_GAME_INCLUDING_OVERTIME"


def positive(value):
    v = D.finite(value)
    if v <= 0:
        raise ValueError("POSITIVE_PACE_AND_RATINGS_REQUIRED")
    return v


def center(record):
    pace = positive(record["projected_possessions"])
    average = positive(record["division_average"])
    home = (
        positive(record["home_offense"])
        * positive(record["away_defense"])
        / (average * 100)
    )
    away = (
        positive(record["away_offense"])
        * positive(record["home_defense"])
        / (average * 100)
    )
    return pace, home + away


def forecast(record, event_id, cutoff, start):
    history = record["history"]
    if not history or D.digest(history) != record["history_sha256"]:
        raise ValueError("CBB_HISTORY_BINDING")
    pace, ppp = center(record)
    seen = {event_id}
    counts = Counter()
    for old in history:
        key = old["event_id"]
        if key in seen or old["settlement"] != SETTLEMENT or old["league"] != "cbb":
            raise ValueError("CBB_HISTORY_IDENTITY")
        seen.add(key)
        if not (
            D.stamp(old["forecast_frozen"])
            < D.stamp(old["start"])
            <= D.stamp(old["final_observed"])
            <= cutoff
            < start
        ):
            raise ValueError("CBB_HISTORY_CLOCK")
        D.source_hash(old["forecast_sha256"])
        D.source_hash(old["final_sha256"])
        expected_pace, expected_ppp = center(old)
        actual_pace = positive(old["final_possessions_per_team"])
        total = old["final_total"]
        if type(total) is not int or total <= 0:
            raise ValueError("CBB_HISTORY_TOTAL")
        # Keep each game's pace and scoring residuals paired, including overtime.
        adjusted_pace = positive(pace + actual_pace - expected_pace)
        adjusted_ppp = positive(ppp + total / actual_pace - expected_ppp)
        counts[math.floor(adjusted_pace * adjusted_ppp + 0.5)] += 1
    law = dict(
        league="cbb",
        product="total",
        settlement=SETTLEMENT,
        model_id=MODEL,
        support=sorted(counts),
        masses=[counts[n] / len(history) for n in sorted(counts)],
    )
    law["distribution_sha256"] = D.digest(law)
    return dict(
        model_id=MODEL,
        projected_possessions=pace,
        projected_points_per_possession=ppp,
        history_sha256=record["history_sha256"],
        calibration_games=len(history),
        products={"total": law},
        learning_status="RESEARCH_ONLY",
    )
