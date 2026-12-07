"""Bind the public card's five forecast columns to saved event-level evidence."""

from models.common.discrete_research import digest
from scripts.card_admission import AdmissionError, capture, input_gate, reject_graded_pregame, score_comparison
from scripts.quote_clock_counts import quote_counts
from scripts.card_favorites import favorite_cells
from scripts.card_market_directions import market_cells


def event_reviews(card, supplement):
    forecasts = {row["event_id"]: row for row in card["forecasts"]}
    if len(forecasts) != len(card["forecasts"]):
        raise ValueError("DUPLICATE_FORECAST_EVENT")
    if supplement is None:
        return {}
    if supplement["parent_card_sha256"] != digest(card):
        raise ValueError("FORECAST_REVIEW_PARENT_MISMATCH")
    if (supplement.get("schema") != "sports.cross_league_forecast_review.v1"
            or supplement.get("league") != card["league"].lower()
            or supplement.get("phase") != "pregame"):
        raise ValueError("FORECAST_REVIEW_SCOPE_MISMATCH")
    reviews = {}
    for item in supplement["rows"]:
        event = item["event_id"]
        if event in reviews or event not in forecasts:
            raise ValueError("FORECAST_REVIEW_EVENT_IDENTITY")
        if item.get("parent_row_sha256") != digest(forecasts[event]):
            raise ValueError("FORECAST_REVIEW_ROW_MISMATCH")
        if (item.get("home"), item.get("away"), item.get("start")) != (
                forecasts[event].get("home_team"), forecasts[event].get("away_team"),
                forecasts[event]["start_time_utc"]):
            raise ValueError("FORECAST_REVIEW_FIXTURE_MISMATCH")
        if "parent_issued_utc" in item and item["parent_issued_utc"] != card.get("generated_at_utc"):
            raise ValueError("FORECAST_REVIEW_PARENT_ISSUANCE_MISMATCH")
        reviews[event] = item
    if reviews.keys() != forecasts.keys():
        raise ValueError("FORECAST_REVIEW_EVENT_COVERAGE")
    return reviews


def summary_row(league, row, review, stage_root, verified, cutoff=None):
    checks = []
    event = row.get("event_id")
    capture(checks, "availability", event, input_gate, league, row, review, stage_root, verified, cutoff=cutoff)
    capture(checks, "display", event, reject_graded_pregame, row)
    favorites = capture(checks, "display", event, favorite_cells, league, row, stage_root, verified)
    markets = capture(checks, "display", event, market_cells, league, row, review, verified, cutoff)
    comparison = capture(checks, "winner_score", event, score_comparison, league, row, verified)
    failures = [check for check in checks if check["status"] == "FAIL"]
    if failures:
        raise AdmissionError("INVALID_CARD_EVIDENCE", failures)
    model, simulation = favorites
    market, spread, total = markets
    location = review.get("total_location_check") if league == "nfl" and verified else None
    if location and location["status"] == "REVIEW":
        total += (f" · REVIEW: combined total mean {location['law_mean_points']:.2f}, QB direct "
                  f"{location['qb_direct_points']:.2f}, difference {location['law_minus_qb_points']:+.2f} "
                  f"(threshold {location['review_at_absolute_points']:g} points)")
    return {
        "league": league, "event_id": row["event_id"],
        "away": row.get("away_team"), "home": row.get("home_team"),
        "start_utc": row["start_time_utc"], "verified_pregame": verified,
        "model_favorite": model, "simulation_favorite": simulation,
        "market_favorite": market, "spread_forecast": spread, "total_forecast": total,
        **quote_counts(review.get("contracts", []) if verified else []),
        "score_comparison": comparison,
    }
