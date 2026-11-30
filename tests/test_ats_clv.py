"""Tests for ats.clv -- handicap-adjusted closing line value."""

import math

import pytest

from sportsim.core.market import american_to_prob

from ats.clv import (
    KEY_NUMBERS,
    cross_line_price_clv,
    handicap_clv,
    handicap_clv_value,
    key_number_mass,
    price_clv,
)


# ---------------------------------------------------------------------------
# price_clv
# ---------------------------------------------------------------------------
def test_price_clv_beat_the_close_is_positive():
    # Bought at -110, market closed -120: we hold the better price.
    clv = price_clv(-110, -120)
    assert clv > 0
    # Independent oracle: implied-probability movement per american_to_prob.
    expected = american_to_prob(-120) - american_to_prob(-110)
    assert clv == pytest.approx(expected)
    assert clv == pytest.approx(120 / 220 - 110 / 210)


def test_price_clv_lost_to_close_is_negative():
    assert price_clv(-120, -110) < 0
    # Underdog: took +130, closed +150 -- the market drifted away from us.
    assert price_clv(130, 150) < 0


def test_price_clv_zero_odds_raise():
    with pytest.raises(ValueError, match="ATS_CLV_ODDS_ZERO"):
        price_clv(0, -110)
    with pytest.raises(ValueError, match="ATS_CLV_ODDS_ZERO"):
        price_clv(-110, 0)


# ---------------------------------------------------------------------------
# handicap_clv
# ---------------------------------------------------------------------------
def test_handicap_clv_selected_side_convention():
    # Took +3.5, closed +2.5: one full point in our favour.
    assert handicap_clv(3.5, 2.5) == pytest.approx(1.0)
    # Favourite: laid -3.0, closed -3.5 => entry - closing = +0.5 points.
    # Laying only 3 when the closer lays 3.5 is a BETTER number, hence
    # positive under the selected-side "entry minus closing" convention.
    # (Conversely -3.0 -> -2.5 gives -0.5: the closer lays less than we did.)
    assert handicap_clv(-3.0, -3.5) == pytest.approx(0.5)
    assert handicap_clv(-3.0, -2.5) == pytest.approx(-0.5)
    assert handicap_clv(-3.5, -3.5) == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# key numbers
# ---------------------------------------------------------------------------
def test_key_number_mass_nfl():
    assert key_number_mass("NFL", 3) == pytest.approx(0.0891)
    assert key_number_mass("NFL", 4) == pytest.approx(0.0396)
    assert KEY_NUMBERS["NFL"][3] == pytest.approx(0.0891)


def test_key_number_mass_unknown_league_is_none():
    assert key_number_mass("QUIDDITCH", 3) is None


def test_key_number_mass_non_key_or_non_integer_is_none():
    assert key_number_mass("NFL", 2) is None
    assert key_number_mass("NFL", 3.5) is None


# ---------------------------------------------------------------------------
# handicap_clv_value
# ---------------------------------------------------------------------------
def test_handicap_clv_value_crossing_key_number():
    out = handicap_clv_value(1.0, league="NFL", through_margin=3)
    assert out["points"] == pytest.approx(1.0)
    assert out["value"] == pytest.approx(1.0 * (1.0 + 0.0891))
    assert out["through_key_number"] is True
    assert out["mass"] == pytest.approx(0.0891)
    assert out["basis"] == "KEY_NUMBER_WEIGHTED"


def test_handicap_clv_value_non_key_passthrough():
    out = handicap_clv_value(1.0, league="NFL", through_margin=2)
    assert out["value"] == pytest.approx(out["points"])
    assert out["through_key_number"] is False
    assert out["mass"] is None


def test_handicap_clv_value_no_margin_passthrough():
    out = handicap_clv_value(-0.5, league="NFL")
    assert out["value"] == pytest.approx(-0.5)
    assert out["through_key_number"] is False
    assert out["mass"] is None


# ---------------------------------------------------------------------------
# cross_line_price_clv
# ---------------------------------------------------------------------------
def test_cross_line_exact_handicap_is_comparable_contract():
    out = cross_line_price_clv(
        entry_handicap=3.5,
        entry_american_odds=-110,
        closing_quotes={2.5: -110, 3.0: -115, 3.5: -125},
    )
    assert out["basis"] == "COMPARABLE_CONTRACT"
    assert out["closing_handicap"] == pytest.approx(3.5)
    expected = american_to_prob(-125) - american_to_prob(-110)
    assert out["price_clv"] == pytest.approx(expected)
    assert out["price_clv"] > 0


def test_cross_line_missing_handicap_is_unavailable_acceptance():
    # Acceptance oracle: the spread moved to +2.5 and the closing alt-line
    # market has NO quote at the entry handicap of +3.5. Prices must never
    # be compared across different handicap contracts.
    out = cross_line_price_clv(
        entry_handicap=3.5,
        entry_american_odds=-110,
        closing_quotes={2.5: -110, 3.0: -115, 4.0: +105},
    )
    assert out["price_clv"] is None
    assert out["basis"] == "CLV_UNAVAILABLE"
    assert out["reason"] == "NO_COMPARABLE_CLOSING_PRICE"
    assert out["closing_handicaps"] == sorted([2.5, 3.0, 4.0])


def test_cross_line_validates_inputs():
    with pytest.raises(ValueError, match="ATS_CLV_ODDS_ZERO"):
        cross_line_price_clv(entry_handicap=3.5, entry_american_odds=0,
                             closing_quotes={3.5: -110})
    with pytest.raises(ValueError, match="ATS_CLV_ODDS_ZERO"):
        cross_line_price_clv(entry_handicap=3.5, entry_american_odds=-110,
                             closing_quotes={3.5: 0})
    with pytest.raises(ValueError, match="ATS_CLV_NO_CLOSING_QUOTES"):
        cross_line_price_clv(entry_handicap=3.5, entry_american_odds=-110,
                             closing_quotes={})


def test_cross_line_string_keys_are_handicaps():
    # Quote books often serialise handicaps as strings; they still match.
    out = cross_line_price_clv(
        entry_handicap=-3.0,
        entry_american_odds=-110,
        closing_quotes={"-3": -105, "-3.5": -110},
    )
    assert out["basis"] == "COMPARABLE_CONTRACT"
    assert out["price_clv"] == pytest.approx(american_to_prob(-105) - american_to_prob(-110))
