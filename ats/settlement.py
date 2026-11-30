"""ATS settlement engine: selected-side orientation, push preserved as its own outcome.

Two settlement vocabularies exist in this repo and this module keeps them
explicitly separated:

* Three-state SELECTED-SIDE vocabulary: "COVER" | "PUSH" | "LOSS".
  Margin is taken from the home perspective, M = home_score - away_score.
  For the selected side with signed handicap h (the selected-side spread:
  a home pick at home -3 has h = -3; an away pick at +3.5 has h = +3.5):

      A = M + h   (home pick)
      A = -M + h  (away pick)

  A > 0 -> COVER, A == 0 -> PUSH, A < 0 -> LOSS.  PUSH IS ITS OWN OUTCOME:
  it is never scored as half win / half loss and never silently dropped.

* Five-state CONTRACT vocabulary from
  ``models.common.discrete_research.outcome``:
  "win" | "half_win" | "push" | "half_loss" | "loss", where half states
  arise only from quarter (split) handicaps, which are MLS-only.

Interactive example from the design doc: a selected-side +3.5 pick (e.g.
away +3.5, scores 24-21) has adjusted margin A = +0.5 -> COVER, and at
American odds -110 with stake 1 the paper return is +100/110 = +0.9090u.

This module only WRAPS the existing settlement engines
(``models.common.discrete_research`` and
``models.nfl.contextual.settlement``); it does not modify their semantics.

Convention note: ``models.nfl.contextual.settlement.settle_contract`` takes a
SIDE-RELATIVE line for SPREAD markets (the AWAY leg settles
``sign((away - home) + line)``), so ``settle_realized`` passes the
selected-side ``spread_line`` through unchanged.  ``D.outcome`` instead takes
the HOME handicap with an uppercase side, so ``settle_five_state`` converts
pick/spread_line accordingly.
"""
from __future__ import annotations

import math

import numpy as np

from models.common import discrete_research as D
from models.nfl.contextual.settlement import settle_contract

PICKS = ("home", "away")
THREE_STATE = ("COVER", "PUSH", "LOSS")

_FIVE_TO_SELECTED = {
    "win": "COVER",
    "half_win": "HALF_WIN",
    "push": "PUSH",
    "half_loss": "HALF_LOSS",
    "loss": "LOSS",
}

_REALIZED_TO_SELECTED = {
    "WIN": "COVER",
    "PUSH": "PUSH",
    "LOSS": "LOSS",
    "VOID": "VOID",
}


def _score(value, name):
    """Non-negative integer score; plain ints and numpy ints accepted."""
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"SCORE_NOT_INTEGER: {name}={value!r} must be a non-negative integer")
    value = int(value)
    if value < 0:
        raise ValueError(f"SCORE_NEGATIVE: {name}={value} must be >= 0")
    return value


def _pick(pick):
    if pick not in PICKS:
        raise ValueError(f"PICK_INVALID: {pick!r} must be one of {PICKS}")
    return pick


def _spread_line(spread_line):
    if isinstance(spread_line, (bool, np.bool_)) or not isinstance(spread_line, (int, float, np.number)):
        raise ValueError(f"SPREAD_LINE_INVALID: {spread_line!r} must be a finite multiple of 0.5")
    spread_line = float(spread_line)
    if not math.isfinite(spread_line):
        raise ValueError(f"SPREAD_LINE_INVALID: {spread_line!r} must be a finite multiple of 0.5")
    if spread_line * 2 != round(spread_line * 2):
        raise ValueError(f"SPREAD_LINE_INVALID: {spread_line!r} must be a finite multiple of 0.5")
    return spread_line


def _spread_line_quarter(spread_line):
    """Quarter-point granularity for the five-state path; D enforces MLS-only."""
    if isinstance(spread_line, (bool, np.bool_)) or not isinstance(spread_line, (int, float, np.number)):
        raise ValueError(f"SPREAD_LINE_INVALID: {spread_line!r} must be a finite multiple of 0.25")
    spread_line = float(spread_line)
    if not math.isfinite(spread_line) or spread_line * 4 != round(spread_line * 4):
        raise ValueError(f"SPREAD_LINE_INVALID: {spread_line!r} must be a finite multiple of 0.25")
    return spread_line


def adjusted_margin(home_score, away_score, *, pick, spread_line):
    """Signed margin from the SELECTED side's perspective after the handicap.

    A > 0 means the selected side covered, A == 0 is a push, A < 0 a loss.
    """
    home_score = _score(home_score, "home_score")
    away_score = _score(away_score, "away_score")
    pick = _pick(pick)
    spread_line = _spread_line(spread_line)
    margin = home_score - away_score
    return float(margin + spread_line if pick == "home" else -margin + spread_line)


def settle(home_score, away_score, *, pick, spread_line):
    """Three-state selected-side result: "COVER" | "PUSH" | "LOSS" (push preserved)."""
    adjusted = adjusted_margin(home_score, away_score, pick=pick, spread_line=spread_line)
    if adjusted > 0:
        return "COVER"
    if adjusted < 0:
        return "LOSS"
    return "PUSH"


def paper_return(result, american_odds, stake=1.0):
    """Net paper profit in units for a settled three-state result.

    "COVER": stake * 100/|odds| for negative odds, stake * odds/100 for
    positive odds.  "PUSH": 0.0 (stake refunded, net zero).  "LOSS": -stake.
    Example: COVER at -110 with stake 1 -> +0.909090... units.
    """
    if result not in THREE_STATE:
        raise ValueError(f"RESULT_INVALID: {result!r} must be one of {THREE_STATE}")
    if isinstance(american_odds, (bool, np.bool_)) or not isinstance(american_odds, (int, float, np.number)):
        raise ValueError(f"AMERICAN_ODDS_INVALID: {american_odds!r} must be a finite non-zero number")
    american_odds = float(american_odds)
    if not math.isfinite(american_odds) or american_odds == 0:
        raise ValueError(f"AMERICAN_ODDS_INVALID: {american_odds!r} must be a finite non-zero number")
    if isinstance(stake, (bool, np.bool_)) or not isinstance(stake, (int, float, np.number)):
        raise ValueError(f"STAKE_INVALID: {stake!r} must be a finite non-negative number")
    stake = float(stake)
    if not math.isfinite(stake) or stake < 0:
        raise ValueError(f"STAKE_INVALID: {stake!r} must be a finite non-negative number")
    if result == "PUSH":
        return 0.0
    if result == "LOSS":
        return -stake
    if american_odds < 0:
        return stake * 100.0 / abs(american_odds)
    return stake * american_odds / 100.0


def settle_five_state(home_score, away_score, *, league, settlement, pick, spread_line):
    """Five-state result via models.common.discrete_research.outcome.

    ``D.outcome`` takes the HOME handicap and an uppercase side.  Conversion:
    pick="home" -> line=spread_line, side="HOME"; pick="away" ->
    line=-spread_line, side="AWAY".  Results are mapped to the selected-side
    vocabulary: win->COVER, push->PUSH, loss->LOSS, half_win->HALF_WIN,
    half_loss->HALF_LOSS.  Quarter (split) handicaps are MLS-only per
    ``D._line_parts``; non-MLS quarter lines raise D's own
    QUARTER_LINES_ONLY_MLS error — no special-casing here.
    """
    home_score = _score(home_score, "home_score")
    away_score = _score(away_score, "away_score")
    pick = _pick(pick)
    spread_line = _spread_line_quarter(spread_line)
    margin = home_score - away_score
    if pick == "home":
        line, side = spread_line, "HOME"
    else:
        line, side = -spread_line, "AWAY"
    raw = D.outcome(margin, league=league, product="margin", settlement=settlement,
                    line=line, side=side)
    return _FIVE_TO_SELECTED[raw]


def settle_realized(home_score, away_score, *, pick, spread_line,
                    decimal_price=None, fee_per_unit=None, void=False):
    """Decimal-exact realized settlement via models.nfl.contextual.settlement.

    Wraps ``settle_contract`` for a SPREAD market.  That engine's line is
    side-relative (the AWAY leg settles sign((away - home) + line)), so the
    selected-side ``spread_line`` is passed through unchanged with
    side=pick.upper().  The returned dict is passed through with an added
    "three_state" field mapping WIN->COVER, LOSS->LOSS, PUSH->PUSH;
    VOID stays VOID.  ``settle_contract`` only computes net_return_per_unit
    when a fee is supplied, so an unspecified fee is passed as 0.0 whenever
    a decimal_price is given (net = price profit, zero fee).
    """
    _score(home_score, "home_score")
    _score(away_score, "away_score")
    pick = _pick(pick)
    spread_line = _spread_line(spread_line)
    if decimal_price is not None and fee_per_unit is None:
        fee_per_unit = 0.0
    settled = settle_contract(home_score=int(home_score), away_score=int(away_score),
                              market_type="SPREAD", side=pick.upper(), line=spread_line,
                              decimal_price=decimal_price, fee_per_unit=fee_per_unit,
                              void=void)
    out = dict(settled)
    out["three_state"] = _REALIZED_TO_SELECTED[settled["result"]]
    return out
