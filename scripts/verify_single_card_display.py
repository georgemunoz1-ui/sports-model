"""Render or recheck a manual research card against its native forecast and bound review."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import forecast_provenance as provenance
from scripts.ranking_approvals import research_only
from scripts.card_summary_evidence import event_reviews, summary_row
from scripts.visible_card import verify_visible_card, write_visible_card

FIELDS = (
    "league", "event_id", "away", "home", "start_utc", "native_status", "verified_pregame",
    "model_favorite", "simulation_favorite", "market_favorite", "spread_forecast", "total_forecast", "score_comparison",
)


def source_rows(card_path, review_path, saved=None):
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
        item.update(verified_pregame=False, native_status=row["forecast_status"],
                    panel_cutoff=card.get("as_of_utc") if generated else None,
                    panel_writer=card.get("generated_at_utc"))
        board.append(item)
    hashes = {"native_card_sha256": hashlib.sha256(card_bytes).hexdigest(),
              "forecast_review_sha256": hashlib.sha256(review_bytes).hexdigest()}
    native = provenance.verify_native(card, card_path.parent)
    producer = provenance.assembler_for_readback(saved) if saved is not None else provenance.execution()
    return day, board, hashes, provenance.publication(day, producer, {league: native}, board,
                  assembled_at=saved["assembled_at_utc"] if saved is not None else None)


def _manual_panels(day, board):
    """Summary-only until a daily stage receipt verifies native pair identity."""
    from scripts.card_simulation_view import panel_game
    from scripts.slate_panels import embed
    from html import escape
    games = [panel_game(dict(event=s["event_id"], league=s["league"], start=s["start_utc"],
                             home=s["home"], away=s["away"], status=s["native_status"],
                             cutoff=s.get("panel_cutoff"), writer=s.get("panel_writer"),
                             reason="Manual diagnostic. No daily verification of paired scores."), s)
             for s in board]
    return ('<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width">'
            '<title>Manual diagnostics</title><body><h1>' + escape(day) +
            ' · Manual research only</h1>' + embed(games, day) + '</body></html>\n').encode()


def _verify_panels(output, day, board):
    page = output / "simulation-view.html"
    if page.is_symlink() or not page.is_file() or page.read_bytes() != _manual_panels(day, board):
        raise ValueError("MANUAL_SIMULATION_VIEW_MISMATCH")


def check(card_path, review_path, output, *, verify_only=False):
    if not verify_only:
        day, board, source_hashes, record = source_rows(card_path, review_path)
        if output.exists():
            raise FileExistsError(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output.parent) as scratch:
            stage = Path(scratch) / "candidate"
            stage.mkdir()
            (stage / "provenance.json").write_text(json.dumps(record, sort_keys=True, allow_nan=False) + "\n")
            (stage / "simulation-view.html").write_bytes(_manual_panels(day, board))
            write_visible_card(stage, day, "Manual research card", FIELDS, board)
            _, expected, hashes, check_record = source_rows(card_path, review_path, record)
            if source_hashes != hashes or check_record != record:
                raise ValueError("Saved sources changed during rendering")
            _verify_panels(stage, day, expected)
            verify_visible_card(stage, expected)
            stage.rename(output)
    else:
        saved = json.loads((output / "provenance.json").read_bytes())
        if not isinstance(saved, dict) or saved.get("schema") != "sports.card_publication.v1" or not {
                "assembler", "assembled_at_utc"}.issubset(saved):
            raise ValueError("MANUAL_PROVENANCE_READBACK_MISMATCH")
        day, expected, hashes, check_record = source_rows(card_path, review_path, saved)
        if saved != check_record:
            raise ValueError("MANUAL_PROVENANCE_READBACK_MISMATCH")
        _verify_panels(output, day, expected)
        verify_visible_card(output, expected)
    return {**hashes, "checked_rows": len(expected),
            "provenance_sha256": hashlib.sha256((output / "provenance.json").read_bytes()).hexdigest(),
            "native_provenance_sha256": hashlib.sha256((card_path.parent / "forecast-provenance.json").read_bytes()).hexdigest(),
            "simulation_view_sha256": hashlib.sha256((output / "simulation-view.html").read_bytes()).hexdigest(),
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
