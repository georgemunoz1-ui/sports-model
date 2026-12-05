import gzip
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

STUDY = Path(__file__).resolve().parents[1] / "data/research/closing_holdout_20261205"
sys.path.insert(0, str(STUDY))
import score_dec04_public_books as replay


def test_public_replay_counts_common_prices_once_and_keeps_forecasts_out_of_the_market():
    result = replay.compare(replay.ARCHIVE)
    expected = json.loads((STUDY / "dec04_public_book_scores.json").read_text())
    # Numerical optimizers on different runner CPUs can round the fitted
    # slopes and profile endpoints a few ULPs apart. Keep the rest exact.
    for arm in ("raw", "challenger"):
        def calibration(source):
            return source["cross_publisher"]["margin"]["price_matched_diagnostics"]["arms"][arm]["home_calibration"]

        actual_fit, expected_fit = calibration(result), calibration(expected)
        for key in ("slope", "profile_likelihood_95"):
            saved = expected_fit[key]
            if key == "slope":
                assert abs(actual_fit[key] - saved) <= 8 * math.ulp(saved)
            else:
                for observed, reference in zip(actual_fit[key], saved, strict=True):
                    assert abs(observed - reference) <= 8 * math.ulp(reference)
            expected_fit[key] = actual_fit[key]
    assert result == expected
    assert result["action_authority"] is False and result["operator_close_verified"] is False
    spreads = result["cross_publisher"]["margin"]["price_matched_scores"]
    totals = result["cross_publisher"]["total"]["price_matched_scores"]
    assert (spreads["decisive_n"], totals["decisive_n"]) == (11, 7)
    assert spreads["scores"]["challenger"]["brier"] == pytest.approx(0.25630108445)
    assert totals["scores"][replay.MARKET_KEY]["log_loss"] == pytest.approx(0.69813904538)
    common = result["cross_publisher"]["margin"]["price_matched_diagnostics"]
    bins = common["arms"]["challenger"]["preferred_side_bins"]
    assert [(b["games"], b["correct"]) for b in bins] == [(11, 6)] + [(0, 0)] * 4
    lo, hi = common["model_minus_benchmark"][replay.MARKET_KEY]["iid_game_95"]
    assert lo < 0 < hi
    assert all(set(row["close"]["conditional_on_decisive"]) >= {"raw", "coin", replay.MARKET_KEY}
               for source in result["publishers"].values() for market in source.values() for row in market["rows"])


def test_different_lines_or_one_sided_prices_cannot_make_a_two_book_comparison():
    stamp = datetime(2026, 12, 4, 23, tzinfo=timezone.utc)
    clock = dict(draftkings=stamp, fanduel=stamp, betmgm=stamp)
    sides = dict(home={"draftkings": (-2.5, -110), "betmgm": (-3, -110), "fanduel": (-2.5, -110)},
                 away={"draftkings": (2.5, -110), "betmgm": (3, -105), "fanduel": (3.5, -105)})
    assert replay.select_pair("margin", sides, clock) is None
    sides["away"]["fanduel"] = (2.5, -105)
    pair = replay.select_pair("margin", sides, clock)
    assert pair["line"] == -2.5 and [r["book"] for r in pair["books"]] == ["draftkings", "fanduel"]
    assert pair["no_vig_decisive"] == pytest.approx((0.5 + (110 / 210) / (110 / 210 + 105 / 205)) / 2)


def test_cannot_accept_a_late_clock_or_swapped_identity():
    data = json.loads(gzip.decompress(replay.ARCHIVE.read_bytes()))
    src = next(r for r in data if r["source"] == "betsharp" and r["event_id"] == "CBB:401911314")
    tip = replay.instant(src["start"])
    with pytest.raises(ValueError, match="pretip"):
        replay.clock("6:00 PM ET", tip, "betsharp")
    with pytest.raises(ValueError, match="orientation"):
        replay.read_book_table(src, {"home": {"displayName": src["away"]},
                                     "away": {"displayName": src["home"]}}, tip)
