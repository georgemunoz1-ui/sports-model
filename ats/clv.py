"""ATS earn-or-die: handicap-adjusted closing line value (CLV).

Research-only module (wagering authority OFF). Pure functions, no I/O,
no import side effects.

Design doc section 5: handicap CLV (points) and price CLV (implied-probability
movement) are DISTINCT quantities. One point of line movement is not equally
valuable everywhere on the spread number line -- in the NFL, moving through 3
is far more consequential than moving through 4, because NFL victory margins
cluster on key numbers (3 and 7 above all).

Conventions
-----------
* Handicaps use the SELECTED-SIDE convention: the number is the handicap
  applied to the side the agent selected. Taking +3.5 and seeing the line
  close +2.5 means the market moved one full point in your favour.
* Positive CLV always means "beat the close".
* Decision-time (entry) prices/handicaps and closing prices/handicaps are
  separate inputs (R2: no look-ahead). The caller supplies both; nothing here
  mixes them.
"""

from __future__ import annotations

from sportsim.core.market import american_to_prob, closing_line_value

__all__ = [
    "KEY_NUMBERS",
    "KEY_NUMBERS_BASIS",
    "price_clv",
    "handicap_clv",
    "key_number_mass",
    "handicap_clv_value",
    "cross_line_price_clv",
]


# ---------------------------------------------------------------------------
# Key numbers
# ---------------------------------------------------------------------------
# MARKET_IMPLIED_APPROXIMATE: rough probability masses for NFL victory margins,
# taken from the design doc's Carolina example (margin 3 => 0.0891, margin 4
# => 0.0396). Margin 7 mass is a commonly cited historical estimate (~5.5%).
# PROVISIONAL: these masses are not re-estimated from the repo's own data and
# must be replaced by a documented empirical estimate before any weighting
# derived from them influences selection.
KEY_NUMBERS_BASIS = "MARKET_IMPLIED_APPROXIMATE"

KEY_NUMBERS: dict[str, dict[int, float]] = {
    "NFL": {
        3: 0.0891,   # MARKET_IMPLIED_APPROXIMATE (design doc, Carolina example)
        7: 0.0550,   # MARKET_IMPLIED_APPROXIMATE (historical estimate, provisional)
        4: 0.0396,   # MARKET_IMPLIED_APPROXIMATE (design doc, Carolina example)
    },
}


def _require_nonzero_odds(odds: float, *, label: str) -> float:
    odds = float(odds)
    if odds == 0.0:
        raise ValueError(f"ATS_CLV_ODDS_ZERO: {label} american odds cannot be 0")
    return odds


def _as_handicap(value, *, label: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"ATS_CLV_BAD_HANDICAP: {label} handicap {value!r} is not numeric") from exc


# ---------------------------------------------------------------------------
# Price CLV (probability space)
# ---------------------------------------------------------------------------
def price_clv(entry_american_odds: float, closing_american_odds: float) -> float:
    """CLV in implied-probability terms. Positive == beat the close.

    Wraps ``sportsim.core.market.closing_line_value`` semantics:
    ``american_to_prob(closing) - american_to_prob(entry)``.

    IMPORTANT (design doc section 5): the implied probabilities INCLUDE the
    vig on both sides, and the comparison is only meaningful for the SAME
    handicap contract. Comparing the price of +3.5 at entry against the price
    of +2.5 at close mixes line movement with price movement and is NOT CLV;
    use :func:`cross_line_price_clv`, which refuses to do that comparison.
    """
    entry = _require_nonzero_odds(entry_american_odds, label="entry")
    closing = _require_nonzero_odds(closing_american_odds, label="closing")
    return float(closing_line_value(entry, closing))


# ---------------------------------------------------------------------------
# Handicap CLV (points)
# ---------------------------------------------------------------------------
def handicap_clv(entry_handicap: float, closing_handicap: float) -> float:
    """CLV in points, selected-side convention. Positive == line moved for you.

    ``entry_handicap - closing_handicap``. Example: took +3.5, closed +2.5
    => +1.0 point of CLV. For a favourite, laid -3.0 and the line closed
    -3.5 => +0.5 points (the closer lays more than you did -- a better
    number); laid -3.0, closed -2.5 => -0.5 points (the market moved away).
    """
    entry = _as_handicap(entry_handicap, label="entry")
    closing = _as_handicap(closing_handicap, label="closing")
    return float(entry - closing)


def key_number_mass(league: str, margin) -> float | None:
    """Approximate probability mass of an integer victory margin, or None.

    Returns None for unknown leagues or margins with no recorded key-number
    mass. Non-integral margins have no key-number interpretation and return
    None. Masses are MARKET_IMPLIED_APPROXIMATE and provisional (see
    :data:`KEY_NUMBERS`).
    """
    table = KEY_NUMBERS.get(str(league).upper())
    if table is None:
        return None
    try:
        m = float(margin)
    except (TypeError, ValueError):
        return None
    if not m.is_integer():
        return None
    return table.get(abs(int(m)))


def handicap_clv_value(points_clv: float, *, league: str, through_margin=None) -> dict:
    """Context-weighted value of raw points CLV.

    PROVISIONAL HEURISTIC (design doc section 5): a point that crosses a key
    number is worth more than a point that does not. When ``through_margin``
    (the integer victory margin the line move crossed) carries key-number mass,
    the raw points are scaled by ``1 + mass``; otherwise the value equals the
    raw points. This is a rough, documented weighting -- NOT a calibrated
    price -- and must be replaced by an empirically estimated margin
    distribution before it feeds any selection decision.

    Returns ``{"points", "value", "through_key_number", "mass",
    "basis": "KEY_NUMBER_WEIGHTED"}``.
    """
    points = float(points_clv)
    mass = key_number_mass(league, through_margin) if through_margin is not None else None
    through_key = mass is not None
    value = points * (1.0 + mass) if through_key else points
    return {
        "points": points,
        "value": float(value),
        "through_key_number": through_key,
        "mass": mass,
        "basis": "KEY_NUMBER_WEIGHTED",
    }


# ---------------------------------------------------------------------------
# Cross-line CLV via the closing alternative-line market
# ---------------------------------------------------------------------------
def cross_line_price_clv(*, entry_handicap: float, entry_american_odds: float,
                         closing_quotes: dict) -> dict:
    """Price CLV when the closing main line differs from the entry handicap.

    Design doc section 5: when the spread moved between entry and close, the
    honest price comparison recovers the CLOSING PRICE AT THE ORIGINAL
    HANDICAP from the closing alternative-line market. ``closing_quotes`` maps
    handicap (selected-side convention) -> closing American odds for that
    handicap.

    * If ``closing_quotes`` contains the exact entry handicap, the contracts
      are comparable: returns ``{"price_clv": float, "basis":
      "COMPARABLE_CONTRACT", "entry_handicap", "closing_handicap"}``.
    * Otherwise there is NO comparable closing price and prices must NEVER be
      compared across different handicap contracts: returns
      ``{"price_clv": None, "basis": "CLV_UNAVAILABLE",
      "reason": "NO_COMPARABLE_CLOSING_PRICE", "closing_handicaps": sorted}``.
    """
    if not isinstance(closing_quotes, dict) or not closing_quotes:
        raise ValueError("ATS_CLV_NO_CLOSING_QUOTES: closing_quotes must be a non-empty dict")
    entry_h = _as_handicap(entry_handicap, label="entry")
    entry_odds = _require_nonzero_odds(entry_american_odds, label="entry")

    quotes: dict[float, float] = {}
    for h, o in closing_quotes.items():
        hf = _as_handicap(h, label="closing")
        quotes[hf] = _require_nonzero_odds(o, label=f"closing@{hf}")

    if entry_h in quotes:
        return {
            "price_clv": price_clv(entry_odds, quotes[entry_h]),
            "basis": "COMPARABLE_CONTRACT",
            "entry_handicap": entry_h,
            "closing_handicap": entry_h,
        }
    return {
        "price_clv": None,
        "basis": "CLV_UNAVAILABLE",
        "reason": "NO_COMPARABLE_CLOSING_PRICE",
        "closing_handicaps": sorted(quotes),
    }
