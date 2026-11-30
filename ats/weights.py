"""ATS earn-or-die: dynamic, product-specific ensemble weights.

Research-only module (wagering authority OFF). Pure functions, no I/O,
no import side effects. Does NOT import any other ``ats.*`` module.

Design doc section 8: an agent can be excellent at picking straight-up
winners and poor at margins. Moneyline, ATS and total weights are therefore
SEPARATE learned allocations, learned from CHRONOLOGICAL, MATCHED-POPULATION
predictive losses. Market performance (CLV) lives in a SEPARATE selection
layer (:func:`selection_layer_overlay`) so that CLV-based weighting never
injects market information into the market-blind native forecast. Agents are
also evaluated on coverage: an agent that only forecasts easy fixtures is not
comparable.
"""

from __future__ import annotations

import math

__all__ = [
    "PRODUCTS",
    "WEIGHTS_POLICY",
    "chronological_folds",
    "matched_population",
    "product_weights",
    "selection_layer_overlay",
]

PRODUCTS = ("ats", "moneyline", "totals")
WEIGHTS_POLICY = "SOFTMAX_NEG_LOSS_CHRONOLOGICAL_MATCHED"


# ---------------------------------------------------------------------------
# Chronological blocked folds
# ---------------------------------------------------------------------------
def chronological_folds(records: list[dict], *, n_folds: int) -> list[tuple[list[dict], list[dict]]]:
    """Expanding-window, contiguous blocked folds over time-ordered records.

    Each record MUST carry ``committed_at_utc`` (R2: the timestamp decides
    chronology, never the order the caller happened to pass records in);
    a missing or empty timestamp raises ``ATS_WEIGHTS_NO_TIMESTAMP``.

    Records are sorted by ``committed_at_utc`` and split into ``n_folds + 1``
    contiguous blocks (as equal as possible; earlier blocks get the remainder
    one record at a time). Fold k tests on block k+1 and trains on every
    record before block k+1, so every returned fold has a non-empty training
    set drawn STRICTLY EARLIER than its test block -- no look-ahead by
    construction. Folds whose train or test block is empty (possible when
    ``len(records) < n_folds + 1``) are skipped; only valid folds are
    returned.
    """
    if not isinstance(n_folds, int) or n_folds < 1:
        raise ValueError(f"ATS_WEIGHTS_BAD_FOLDS: n_folds must be a positive int, got {n_folds!r}")
    recs = list(records)
    for i, rec in enumerate(recs):
        ts = rec.get("committed_at_utc") if isinstance(rec, dict) else None
        if ts is None or (isinstance(ts, str) and not ts.strip()):
            raise ValueError(
                f"ATS_WEIGHTS_NO_TIMESTAMP: record {i} is missing 'committed_at_utc'; "
                "chronological folds require a decision-time timestamp on every record"
            )
    recs.sort(key=lambda r: r["committed_at_utc"])

    n = len(recs)
    n_blocks = n_folds + 1
    base, rem = divmod(n, n_blocks)
    blocks: list[list[dict]] = []
    start = 0
    for b in range(n_blocks):
        size = base + (1 if b < rem else 0)
        blocks.append(recs[start:start + size])
        start += size

    folds: list[tuple[list[dict], list[dict]]] = []
    for k in range(1, n_blocks):
        test = blocks[k]
        train = [r for block in blocks[:k] for r in block]
        if not train or not test:
            # skipped fold: empty train (nothing earlier to learn from) or
            # empty test (nothing to validate on) -- documented, not silent.
            continue
        folds.append((train, test))
    return folds


# ---------------------------------------------------------------------------
# Matched populations
# ---------------------------------------------------------------------------
def matched_population(records_by_agent: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """Restrict every agent to the event_ids claimed by ALL agents.

    Set-intersection (inner join) on ``event_id``. Matched populations only:
    agents must be compared on the SAME fixtures so nobody wins the weighting
    by picking easier games. An agent sharing no events with the rest maps to
    an empty list. Record order within each agent is preserved.
    """
    if not records_by_agent:
        return {}
    per_agent: dict[str, list[dict]] = {}
    event_sets: list[set] = []
    for agent, records in records_by_agent.items():
        recs = list(records)
        ids = set()
        for i, rec in enumerate(recs):
            if not isinstance(rec, dict) or "event_id" not in rec:
                raise ValueError(
                    f"ATS_WEIGHTS_NO_EVENT_ID: agent {agent!r} record {i} is missing 'event_id'"
                )
            ids.add(rec["event_id"])
        per_agent[agent] = recs
        event_sets.append(ids)
    common = set.intersection(*event_sets) if event_sets else set()
    return {agent: [r for r in recs if r["event_id"] in common]
            for agent, recs in per_agent.items()}


# ---------------------------------------------------------------------------
# Product-specific softmax weights
# ---------------------------------------------------------------------------
def product_weights(losses_by_agent: dict[str, dict[str, float | None]], *,
                    min_coverage: float = 0.90,
                    coverage_by_agent: dict[str, float] | None = None) -> dict:
    """Per-product ensemble weights from predictive losses (LOWER is better).

    ``losses_by_agent`` maps agent -> product -> mean predictive loss, or
    None when the agent is ineligible for that product. Losses must come from
    chronological, matched-population evaluation (see
    :func:`chronological_folds` / :func:`matched_population`); this function
    consumes the losses, it does not compute them.

    Weighting: softmax over NEGATIVE loss at temperature 1 among eligible
    agents, ``w_i = exp(-l_i) / sum_j exp(-l_j)`` (numerically stabilised by
    subtracting the max exponent; the maximum is harmless here since losses
    are predictive losses of comparable scale).

    Coverage: an agent whose coverage is below ``min_coverage`` is EXCLUDED
    from that product with an explicit reason. When ``coverage_by_agent`` is
    provided, an agent absent from it has UNKNOWN coverage and is excluded
    (reason ``COVERAGE_UNKNOWN``); when ``coverage_by_agent`` is None,
    coverage defaults to 1.0 (no coverage information exists to penalise).
    An agent whose loss is None is excluded from that product only.

    Returns per-product weight dicts plus ``"excluded"`` mapping
    agent -> product -> reason, the policy tag, and a note that this is a
    pilot with market performance handled in a separate selection layer.
    """
    if not 0.0 <= float(min_coverage) <= 1.0:
        raise ValueError(f"ATS_WEIGHTS_BAD_COVERAGE: min_coverage must lie in [0,1], got {min_coverage!r}")
    min_cov = float(min_coverage)

    products = list(PRODUCTS)
    for losses in losses_by_agent.values():
        for product in losses:
            if product not in products:
                products.append(product)

    excluded: dict[str, dict[str, str]] = {}
    out: dict[str, dict[str, float]] = {}

    for product in products:
        eligible: dict[str, float] = {}
        for agent, losses in losses_by_agent.items():
            loss = losses.get(product)
            if loss is None:
                excluded.setdefault(agent, {})[product] = "LOSS_UNAVAILABLE"
                continue
            loss = float(loss)
            if not math.isfinite(loss):
                excluded.setdefault(agent, {})[product] = "LOSS_NOT_FINITE"
                continue
            if coverage_by_agent is not None:
                cov = coverage_by_agent.get(agent)
                if cov is None:
                    excluded.setdefault(agent, {})[product] = "COVERAGE_UNKNOWN"
                    continue
                if float(cov) < min_cov:
                    excluded.setdefault(agent, {})[product] = (
                        f"COVERAGE_BELOW_MIN: {float(cov):.4f} < {min_cov:.4f}"
                    )
                    continue
            eligible[agent] = loss

        if not eligible:
            out[product] = {}
            continue
        # softmax over negative loss, temperature 1, max-subtracted for safety
        m = max(-l for l in eligible.values())
        exps = {a: math.exp(-l - m) for a, l in eligible.items()}
        z = sum(exps.values())
        out[product] = {a: v / z for a, v in exps.items()}

    return {
        **{product: out[product] for product in products},
        "excluded": excluded,
        "policy": WEIGHTS_POLICY,
        "note": "pilot; market performance handled in separate selection layer",
    }


# ---------------------------------------------------------------------------
# Separate selection-layer overlay (market performance)
# ---------------------------------------------------------------------------
def selection_layer_overlay(native_weights: dict[str, float],
                            market_performance: dict[str, float], *,
                            max_shift: float = 0.10) -> dict:
    """RESEARCH-ONLY overlay: tilt native weights by market-relative performance.

    This is a SEPARATE selection layer (design doc section 8). It must NEVER
    feed back into native forecast training: the native forecast is
    market-blind, and injecting CLV-derived weights into it would leak market
    information into the very predictions the CLV is scored against.

    The shift for each agent is proportional to its centred market
    performance (mean-centred across agents that have performance data, then
    scaled so the largest move equals ``max_shift`` in absolute value), hard
    capped at +/- ``max_shift`` (default 10 percentage points). Agents without
    market performance data get zero shift. Adjusted weights are floored at
    0.0; in the standard case (shifts sum to zero, no floor hit) the adjusted
    weights still sum to the native total. ``native_weights`` is not mutated.

    Returns ``{"weights": {agent: adjusted}, "overlay_applied": True,
    "max_shift": max_shift, "policy": "RESEARCH_ONLY_MARKET_OVERLAY",
    "note": ...}``.
    """
    cap = float(max_shift)
    if not 0.0 <= cap <= 1.0:
        raise ValueError(f"ATS_WEIGHTS_BAD_SHIFT: max_shift must lie in [0,1], got {max_shift!r}")
    native = {str(a): float(w) for a, w in native_weights.items()}
    if not native:
        raise ValueError("ATS_WEIGHTS_EMPTY: native_weights must not be empty")
    perf = {a: float(p) for a, p in market_performance.items()
            if a in native and p is not None and math.isfinite(float(p))}

    shifts = {a: 0.0 for a in native}
    if perf and cap > 0.0:
        centre = sum(perf.values()) / len(perf)
        centred = {a: p - centre for a, p in perf.items()}
        scale = max(abs(v) for v in centred.values())
        if scale > 0.0:
            for a, v in centred.items():
                shifts[a] = max(-cap, min(cap, cap * v / scale))

    adjusted = {a: max(native[a] + shifts[a], 0.0) for a in native}
    return {
        "weights": adjusted,
        "overlay_applied": True,
        "max_shift": cap,
        "policy": "RESEARCH_ONLY_MARKET_OVERLAY",
        "note": ("research_only overlay; must never feed back into native "
                 "forecast training (market-blind native forecast)"),
    }
