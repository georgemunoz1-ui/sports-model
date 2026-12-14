"""MLB run-line adapter for mlb.winner.CHAMPION_V13.

The selected MLB winner model is a Gamma-Poisson Monte Carlo producing
simulated game scores; run margins are integers, so the typical +/-1.5 run
line has zero push mass while integer lines carry real push mass. Settlement
is by DIRECT SIMULATION COUNTING only (no analytic approximation).

Other products (totals, team totals, ...) stay UNSUPPORTED_SETTLEMENT:
`mlb_totals_cover` raises UnsupportedProductError rather than inventing a
settlement.
"""
from __future__ import annotations

import numpy as np

from models.common.margins import cover_quote, margin_quote_record, simulated_margin

from ._shared import (
    UNSUPPORTED_SETTLEMENT,
    MarginAdapterError,
    UnsupportedProductError,
    finalize_record,
    require_event,
    require_source_identity,
)

SPORT = "mlb"
MODEL_ID = "mlb.winner.CHAMPION_V13"
DEFAULT_RUN_LINE = -1.5


def mlb_runline_cover(
    simulated_home_scores,
    simulated_away_scores,
    home_line: float = DEFAULT_RUN_LINE,
    *,
    event: dict,
    artifact_sha256: str,
    model_id: str = MODEL_ID,
    orientation: str = "home",
) -> dict:
    """Quote run-line cover by direct counting over simulated score draws.

    home_line follows the core convention: home covers iff M + home_line > 0
    (home -1.5 -> home_line=-1.5). Score arrays are paired draw-by-draw and
    are never mutated.
    """
    vectors = []
    for raw in (simulated_home_scores, simulated_away_scores):
        if not isinstance(raw, np.ndarray) and any(
            isinstance(v, (bool, np.bool_)) for v in np.asarray(raw, dtype=object).flat
        ):
            raise MarginAdapterError("RUN_MARGIN_DRAWS_NOT_INTEGER", "boolean score")
        x = np.asarray(raw)
        if x.ndim != 1 or x.size == 0 or (vectors and vectors[0].shape != x.shape):
            raise MarginAdapterError("SCORE_DRAW_SHAPE_MISMATCH", "expected paired 1-D score draws")
        if x.dtype.kind not in "iuf":
            raise MarginAdapterError("RUN_MARGIN_DRAWS_NOT_INTEGER", "numeric scores required")
        if not np.isfinite(x).all():
            raise MarginAdapterError("SIMULATED_MARGIN_NAN", "score draws contain non-finite values")
        if ((x < 0).any() or int(x.max()) > 2**53 - 1 or
                (x.dtype.kind == "f" and (x != np.floor(x)).any())):
            raise MarginAdapterError("RUN_MARGIN_DRAWS_NOT_INTEGER", "expected nonnegative exact integer scores")
        vectors.append(x.astype(np.float64, copy=False))
    draws = vectors[0] - vectors[1]
    model_id, artifact_sha256 = require_source_identity(model_id, artifact_sha256, SPORT)
    event = require_event(event)

    dist = simulated_margin(
        draws,
        {
            "sport": SPORT,
            "model_id": model_id,
            "generator": "GAMMA_POISSON_MONTE_CARLO",
            "unit": "run_margin_home_minus_away",
        },
    )
    quote = cover_quote(dist, float(home_line), orientation=orientation)
    record = margin_quote_record(
        dist,
        quote,
        event=event,
        source_model={"model_id": model_id, "artifact_sha256": artifact_sha256},
        sigma_provenance={
            "sport": SPORT,
            "kind": "DIRECT_SIMULATION_COUNTING",
            "n_draws": int(draws.size),
        },
    )
    return finalize_record(
        record,
        extra_warnings=["RUN_LINE_SETTLEMENT_BY_DIRECT_SIMULATION_COUNTING"],
        extra_limitations=["MONTE_CARLO_ESTIMATE_NO_INDEPENDENT_ANALYTIC_VALUE"],
    )


def mlb_totals_cover(*_args, **_kwargs):
    """Totals are not settled by this adapter (UNSUPPORTED_SETTLEMENT)."""
    raise UnsupportedProductError(
        UNSUPPORTED_SETTLEMENT,
        "MLB totals settlement is UNSUPPORTED_SETTLEMENT for the V13 simulation "
        "product; only the run line is emitted by this adapter",
    )


__all__ = [
    "mlb_runline_cover",
    "mlb_totals_cover",
    "MODEL_ID",
    "DEFAULT_RUN_LINE",
    "UNSUPPORTED_SETTLEMENT",
]
