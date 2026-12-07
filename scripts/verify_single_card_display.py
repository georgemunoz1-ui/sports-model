"""Render or recheck a manual research card against its native forecast and bound review."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.ranking_approvals import research_only
from scripts.card_summary_evidence import event_reviews, summary_row
from scripts.visible_card import verify_visible_card, write_visible_card

FIELDS = (
    "league", "event_id", "away", "home", "start_utc", "native_status", "verified_pregame",
    "model_favorite", "simulation_favorite", "market_favorite", "spread_forecast", "total_forecast", "score_comparison",
)


def source_rows(card_path, review_path):
    card_bytes, review_bytes = card_path.read_bytes(), review_path.read_bytes()
    card, review = json.loads(card_bytes), json.loads(review_bytes)
    research_only(card)
    league = card["league"].lower()
    day = card["card_date"]
    if card.get("authority") != "SHADOW_ONLY" or card.get("actionable") is not False:
        raise ValueError("Unexpected manual research card authority")
    if review.get("slate") != day or review.get("action_authority") is not False:
        raise ValueError("Unexpected manual review date or authority")
    reviews = event_reviews(card, review)
    board = []
    for row in card["forecasts"]:
        research_only(row)
        generated = row["forecast_status"] == "FORECAST_GENERATED"
        item = summary_row(league, row, reviews[row["event_id"]], card_path.parent, generated, card.get("as_of_utc"))
        # The standalone runner saved a diagnostic forecast. It did not run the daily pregame verifier.
        item.update(verified_pregame=False, native_status=row["forecast_status"])
        board.append(item)
    hashes = {"native_card_sha256": hashlib.sha256(card_bytes).hexdigest(),
              "forecast_review_sha256": hashlib.sha256(review_bytes).hexdigest()}
    return day, board, hashes


def check(card_path, review_path, output, *, verify_only=False):
    if not verify_only:
        day, board, source_hashes = source_rows(card_path, review_path)
        if output.exists():
            raise FileExistsError(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output.parent) as scratch:
            stage = Path(scratch) / "candidate"
            stage.mkdir()
            write_visible_card(stage, day, "Manual research card", FIELDS, board)
            _, expected, hashes = source_rows(card_path, review_path)
            if source_hashes != hashes:
                raise ValueError("Saved sources changed during rendering")
            verify_visible_card(stage, expected)
            stage.rename(output)
    else:
        _, expected, hashes = source_rows(card_path, review_path)
        verify_visible_card(output, expected)
    return {**hashes, "checked_rows": len(expected),
            "html_sha256": hashlib.sha256((output / "board.html").read_bytes()).hexdigest(),
            "summary_sha256": hashlib.sha256((output / "board-summary.md").read_bytes()).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("card", type=Path)
    parser.add_argument("review", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    result = check(args.card, args.review, args.output, verify_only=args.verify_only)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
