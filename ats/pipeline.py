#!/usr/bin/env python3
"""End-to-end ATS claim adjudication pipeline (research only, wagering OFF).

Binds the earn-or-die stages into one ordered gate chain:

    claim validation (identity) -> timing gates (identity)
    -> verified-score admission (this module)
    -> settlement (settlement) -> probability scoring (scoring)
    -> optional ledger append (ledger)

Score admission implements docs/AGENT_SCORE_CONTRACT.md: a final score that is
not terminal-verified never settles a claim — the adjudication is PENDING and
must wait for a CLOSED, terminal-verified record from an admitted source.
Reconstructing a pregame forecast from postgame state is barred
(AGENTS.md R2/R3); this module only settles what was committed before kickoff
(enforced upstream by identity.check_timing) against a verified result.

Everything here is research_only with official_units 0.0 (authority OFF).
"""

MODULE_ID = "ats_pipeline"

from ats import identity
from ats import settlement
from ats import scoring
from ats import clv as clv_mod
from ats import ledger as ledger_mod
from models.common import discrete_research as D

SETTLEMENT_STATUSES = ("COMPLETE", "CLOSED")


def _admitted(score_record: dict) -> bool:
    """A score record settles a claim only when terminal and verified."""
    if not isinstance(score_record, dict):
        return False
    status = str(score_record.get("status", "")).upper()
    return status in SETTLEMENT_STATUSES and score_record.get("terminal_verified") is True


def adjudicate_claim(*, claim: dict, score_record: dict | None,
                     quote: dict | None = None,
                     closing_quotes: dict | None = None,
                     margin_pmf: dict | None = None,
                     ledger_path=None, now_utc: str) -> dict:
    """Adjudicate one sealed ATS claim against a verified final score.

    Parameters
    ----------
    claim:
        ats_claim.v1 dict. Validated first; any ValueError from the identity
        module propagates (REFUSE semantics).
    score_record:
        Admitted final-score record: {"event_id", "home_score", "away_score",
        "status", "terminal_verified", ...}. ``None`` or any record that is
        not terminal+verified yields disposition PENDING / UNVERIFIED_FINAL_SCORE
        and no settlement, no scoring, no ledger write.
    quote:
        Decision-time quote dict (ats_quote.v1) used for timing gates.
    closing_quotes:
        Optional closing alternative-line market mapping selected-side
        handicap -> american odds. When the exact entry handicap is absent,
        CLV is CLV_UNAVAILABLE (never compared across contracts).
    margin_pmf:
        Optional {margin: mass} forecast PMF (home-margin convention) for CRPS.
    ledger_path:
        Optional path to an append-only ats_agent_ledger.v1 JSONL. When given
        and settlement succeeds, the sealed record is appended.
    now_utc:
        tz-aware ISO timestamp of adjudication.

    Returns
    -------
    dict with keys: claim_sha256, event_id, agent_id, status
    ("SETTLED" | "PENDING" | "REFUSED"), disposition, settlement, scoring,
    clv, ledger (None when not appended). REFUSED carries the ValueError code.
    """
    try:
        normalized = identity.validate_claim(claim)
        identity.check_timing(
            normalized,
            quote=quote,
            quote_expires_at_utc=(quote or {}).get("expires_at_utc"),
            now_utc=now_utc,
        )
    except ValueError as exc:
        code = str(exc).split(":", 1)[0]
        return {"status": "REFUSED", "disposition": code,
                "claim_sha256": None, "event_id": (claim or {}).get("identity", {}).get("event_id"),
                "agent_id": (claim or {}).get("identity", {}).get("agent_id"),
                "settlement": None, "scoring": None, "clv": None, "ledger": None}

    market = normalized["market"]
    forecast = normalized["forecast"]
    ident = normalized["identity"]

    if not _admitted(score_record):
        return {"status": "PENDING", "disposition": "UNVERIFIED_FINAL_SCORE",
                "claim_sha256": identity.claim_sha256(normalized),
                "event_id": ident["event_id"], "agent_id": ident["agent_id"],
                "settlement": None, "scoring": None, "clv": None, "ledger": None}

    result = settlement.settle(
        int(score_record["home_score"]), int(score_record["away_score"]),
        pick=market["pick"], spread_line=market["spread_line"],
    )
    units = normalized["evaluation"]["hypothetical_stake_units"]
    roi_units = settlement.paper_return(result, market["american_odds"], stake=units)

    prob_scores = scoring.score_claim_probabilities(
        forecast["p_cover"], forecast["p_push"], forecast["p_loss"], result,
        split_handicap=(abs(market["spread_line"]) % 1 in (0.25, 0.75)),
    )
    crps = None
    if margin_pmf is not None:
        observed_margin = int(score_record["home_score"]) - int(score_record["away_score"])
        crps = scoring.distribution_crps({int(k): float(v) for k, v in margin_pmf.items()},
                                         observed_margin)

    clv_result = None
    if closing_quotes is not None:
        clv_result = clv_mod.cross_line_price_clv(
            entry_handicap=market["spread_line"],
            entry_american_odds=market["american_odds"],
            closing_quotes=closing_quotes,
        )

    record = {
        "schema": ledger_mod.LEDGER_SCHEMA,
        "agent_id": ident["agent_id"],
        "claim_id": ident["claim_id"],
        "event_id": ident["event_id"],
        "league": ident["league"],
        "committed_at_utc": normalized["timing"]["committed_at_utc"],
        "settled_at_utc": D.stamp(now_utc).isoformat(),
        "result": result,
        "unconditional_brier": prob_scores["unconditional_brier"],
        "conditional_log_loss": prob_scores["conditional"]["log_loss"],
        "conditional_basis": prob_scores["conditional"]["basis"],
        "margin_crps": crps,
        "clv": None if clv_result is None else clv_result.get("price_clv"),
        "clv_basis": None if clv_result is None else clv_result.get("basis"),
        "paper_roi_units": roi_units,
    }
    record = ledger_mod.seal_record(record)
    if ledger_path is not None:
        ledger_mod.append_record(ledger_path, record)

    return {"status": "SETTLED", "disposition": "SETTLED",
            "claim_sha256": identity.claim_sha256(normalized),
            "event_id": ident["event_id"], "agent_id": ident["agent_id"],
            "settlement": {"result": result, "paper_roi_units": roi_units,
                           "observed_margin": int(score_record["home_score"]) - int(score_record["away_score"])},
            "scoring": prob_scores, "clv": clv_result, "ledger": record}
