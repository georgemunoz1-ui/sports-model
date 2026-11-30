"""Acceptance tests for ats.settlement — independent oracles computed from the math."""
import numpy as np
import pytest

from ats.settlement import (adjusted_margin, paper_return, settle,
                            settle_five_state, settle_realized)
from models.common import discrete_research as D


# ---------------------------------------------------------------------------
# adjusted_margin / settle: orientation and push preservation
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("home,away,pick,spread,expected_a,expected_result", [
    # Home -3 wins by exactly 3: A = 3 + (-3) = 0 -> PUSH
    (24, 21, "home", -3.0, 0.0, "PUSH"),
    (17, 14, "home", -3.0, 0.0, "PUSH"),
    # Away +3.5 loses by 3: A = -3 + 3.5 = +0.5 -> COVER
    (24, 21, "away", 3.5, 0.5, "COVER"),
    # Away +2.5 loses by 3: A = -3 + 2.5 = -0.5 -> LOSS
    (24, 21, "away", 2.5, -0.5, "LOSS"),
    # Home +3 loses by 3: A = -3 + 3 = 0 -> PUSH
    (21, 24, "home", 3.0, 0.0, "PUSH"),
    # Doc's interactive example orientation: selected-side +3.5, A = +0.5 -> COVER
    (20, 23, "away", 6.5, 9.5, "COVER"),
    (27, 24, "home", -3.0, 0.0, "PUSH"),
    (27, 20, "home", -3.0, 4.0, "COVER"),
    (27, 20, "away", 3.0, -4.0, "LOSS"),
    # Pick-em
    (14, 14, "home", 0.0, 0.0, "PUSH"),
    (14, 10, "away", 0.0, -4.0, "LOSS"),
])
def test_settle_orientation_and_push(home, away, pick, spread, expected_a, expected_result):
    assert adjusted_margin(home, away, pick=pick, spread_line=spread) == pytest.approx(expected_a)
    assert settle(home, away, pick=pick, spread_line=spread) == expected_result


@pytest.mark.parametrize("home,away,pick,spread", [
    (24, 21, "home", -3.5),
    (24, 21, "home", -2.5),
    (24, 21, "away", 3.5),
    (24, 21, "away", 2.5),
    (21, 24, "home", 3.5),
    (21, 24, "away", -3.5),
    (17, 17, "home", 0.5),
    (17, 17, "away", -0.5),
    (31, 28, "home", -6.5),
    (31, 28, "away", 6.5),
])
def test_half_point_lines_never_push_on_integer_scores(home, away, pick, spread):
    # M is an integer, h is x.5, so A = +/-M + h is never exactly 0.
    result = settle(home, away, pick=pick, spread_line=spread)
    assert result in ("COVER", "LOSS")
    adjusted = adjusted_margin(home, away, pick=pick, spread_line=spread)
    assert abs(adjusted) >= 0.5
    # Sign consistency: adjusted margin sign determines the result.
    assert result == ("COVER" if adjusted > 0 else "LOSS")


def test_adjusted_margin_accepts_numpy_int_scores():
    assert adjusted_margin(np.int64(24), np.int32(21), pick="home", spread_line=-3.0) == 0.0
    assert settle(np.int64(24), np.int64(21), pick="away", spread_line=3.5) == "COVER"


@pytest.mark.parametrize("pick", ["visitor", "HOME", "Home", "dog", "", None, 0])
def test_invalid_pick_raises(pick):
    with pytest.raises(ValueError, match="PICK_INVALID"):
        settle(24, 21, pick=pick, spread_line=-3.0)


@pytest.mark.parametrize("home,away", [(-1, 21), (24, -1), (24.5, 21), (24, 21.0),
                                       ("24", 21), (True, 21)])
def test_invalid_scores_raise(home, away):
    with pytest.raises(ValueError, match="SCORE_"):
        settle(home, away, pick="home", spread_line=-3.0)


@pytest.mark.parametrize("spread", [3.25, -3.75, 0.1, float("nan"), float("inf"), "3", None])
def test_invalid_spread_line_raises(spread):
    with pytest.raises(ValueError, match="SPREAD_LINE_INVALID"):
        settle(24, 21, pick="home", spread_line=spread)


# ---------------------------------------------------------------------------
# paper_return
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("result,odds,stake,expected", [
    ("COVER", -110, 1.0, 100.0 / 110.0),   # +0.9090909...
    ("COVER", -110, 2.0, 2.0 * 100.0 / 110.0),
    ("COVER", 150, 1.0, 1.5),
    ("COVER", 150, 2.0, 3.0),
    ("COVER", 100, 1.0, 1.0),
    ("PUSH", -110, 1.0, 0.0),
    ("PUSH", 150, 2.0, 0.0),
    ("LOSS", -110, 1.0, -1.0),
    ("LOSS", 150, 2.0, -2.0),
])
def test_paper_return(result, odds, stake, expected):
    assert paper_return(result, odds, stake=stake) == pytest.approx(expected)


def test_paper_return_doc_example_cover_at_minus_110():
    # Doc's interactive example: adjusted margin +0.5 at -110 -> COVER -> +0.909u.
    assert settle(24, 21, pick="away", spread_line=3.5) == "COVER"
    assert paper_return("COVER", -110) == pytest.approx(0.9090909090909091)


@pytest.mark.parametrize("odds", [0, 0.0, float("nan"), float("inf")])
def test_paper_return_rejects_zero_or_nonfinite_odds(odds):
    with pytest.raises(ValueError, match="AMERICAN_ODDS_INVALID"):
        paper_return("COVER", odds)


def test_paper_return_rejects_unknown_result():
    with pytest.raises(ValueError, match="RESULT_INVALID"):
        paper_return("WIN", -110)


# ---------------------------------------------------------------------------
# settle_five_state (wraps D.outcome; D.outcome itself is the oracle)
# ---------------------------------------------------------------------------

def _oracle_five_state(home, away, league, settlement, pick, spread):
    margin = home - away
    if pick == "home":
        line, side = spread, "HOME"
    else:
        line, side = -spread, "AWAY"
    return D.outcome(margin, league=league, product="margin",
                     settlement=settlement, line=line, side=side)


@pytest.mark.parametrize("home,away,pick,spread,raw_expected,mapped", [
    # Away +3.5 loses by 3 -> D says "win" -> COVER
    (24, 21, "away", 3.5, "win", "COVER"),
    # Home -3 wins by exactly 3 -> push -> PUSH
    (24, 21, "home", -3.0, "push", "PUSH"),
    # Home -3 wins by 7 -> win -> COVER
    (28, 21, "home", -3.0, "win", "COVER"),
    # Away +2.5 loses by 3 -> loss -> LOSS
    (24, 21, "away", 2.5, "loss", "LOSS"),
])
def test_settle_five_state_nfl(home, away, pick, spread, raw_expected, mapped):
    league, settlement = "nfl", "FULL_GAME_OT_REGULAR"
    assert _oracle_five_state(home, away, league, settlement, pick, spread) == raw_expected
    assert settle_five_state(home, away, league=league, settlement=settlement,
                             pick=pick, spread_line=spread) == mapped


@pytest.mark.parametrize("home,away,pick,spread,raw_expected,mapped", [
    # MLS quarter line: home +0.25, draw -> legs {0, +0.5}: half_win -> HALF_WIN
    (1, 1, "home", 0.25, "half_win", "HALF_WIN"),
    # Away -0.25 (home handicap +0.25, side AWAY), draw -> half_loss -> HALF_LOSS
    (1, 1, "away", -0.25, "half_loss", "HALF_LOSS"),
    # Home +0.25 loses by 1 -> both legs lose -> loss -> LOSS
    (0, 1, "home", 0.25, "loss", "LOSS"),
    # Away +0.75 loses by 1 (home handicap -0.75, legs {-1, -0.5}, M=+1):
    # signs {push, win} flipped for AWAY -> {push, loss} -> half_loss
    (2, 1, "away", 0.75, "half_loss", "HALF_LOSS"),
])
def test_settle_five_state_mls_quarter_lines(home, away, pick, spread, raw_expected, mapped):
    league, settlement = "mls", "REGULATION_90_STOPPING"
    assert _oracle_five_state(home, away, league, settlement, pick, spread) == raw_expected
    assert settle_five_state(home, away, league=league, settlement=settlement,
                             pick=pick, spread_line=spread) == mapped


def test_settle_five_state_quarter_line_outside_mls_raises_from_d():
    with pytest.raises(ValueError, match="QUARTER_LINES_ONLY_MLS"):
        settle_five_state(24, 21, league="nfl", settlement="FULL_GAME_OT_REGULAR",
                          pick="home", spread_line=3.25)


def test_settle_five_state_matches_own_three_state_on_half_and_whole_lines():
    # On non-split lines the five-state mapping must agree with settle().
    for home, away in [(24, 21), (21, 24), (28, 21), (14, 14)]:
        for pick in ("home", "away"):
            for spread in (-3.0, -2.5, 0.0, 3.5):
                three = settle(home, away, pick=pick, spread_line=spread)
                five = settle_five_state(home, away, league="nfl",
                                         settlement="FULL_GAME_OT_REGULAR",
                                         pick=pick, spread_line=spread)
                assert five == three


# ---------------------------------------------------------------------------
# settle_realized (wraps models.nfl.contextual settle_contract)
# ---------------------------------------------------------------------------

def test_settle_realized_home_minus_3_wins_by_7_cover():
    out = settle_realized(28, 21, pick="home", spread_line=-3.0, decimal_price=1.909)
    assert out["result"] == "WIN"
    assert out["three_state"] == "COVER"
    assert out["net_return_per_unit"] == pytest.approx(0.909)
    assert out["reason"] == "SETTLED"


def test_settle_realized_away_plus_3_5_loses_by_3_cover():
    out = settle_realized(24, 21, pick="away", spread_line=3.5, decimal_price=1.909)
    assert out["result"] == "WIN"
    assert out["three_state"] == "COVER"
    assert out["net_return_per_unit"] == pytest.approx(0.909)


def test_settle_realized_push_net_zero():
    out = settle_realized(24, 21, pick="home", spread_line=-3.0, decimal_price=1.909)
    assert out["result"] == "PUSH"
    assert out["three_state"] == "PUSH"
    assert out["net_return_per_unit"] == pytest.approx(0.0)


def test_settle_realized_loss():
    out = settle_realized(24, 21, pick="away", spread_line=2.5, decimal_price=1.909)
    assert out["result"] == "LOSS"
    assert out["three_state"] == "LOSS"
    assert out["net_return_per_unit"] == pytest.approx(-1.0)


def test_settle_realized_void_stays_void():
    out = settle_realized(24, 21, pick="home", spread_line=-3.0,
                          decimal_price=1.909, void=True)
    assert out["result"] == "VOID"
    assert out["three_state"] == "VOID"
    assert out["net_return_per_unit"] == 0.0
    assert out["reason"] == "DECLARED_VOID"


def test_settle_realized_unpriced_returns_none_net():
    out = settle_realized(28, 21, pick="home", spread_line=-3.0)
    assert out["three_state"] == "COVER"
    assert out["net_return_per_unit"] is None
    assert out["reason"] == "PRICE_OR_FEE_UNSPECIFIED"
