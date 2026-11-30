"""ATS earn-or-die: agent coverage accountability.

Agents must not improve reported performance by silently withholding difficult
predictions. Every eligible fixture gets exactly one disposition:

  CLAIMED    - the agent registered a claim for the event.
  ABSTAINED  - the agent filed an explicit abstention with a declared reason.
  INELIGIBLE - the event record itself is flagged ineligible (not the agent's
               decision; excluded from the coverage denominator).
  EXCLUDED   - none of the above: a SILENT non-prediction. Always an incident.

This module is pure (no I/O, no clock). It is implemented standalone rather
than layered on harness/forecast_coverage_governance.validate_forecast_coverage
because that primitive governs forecast-PRODUCTION obligations per (event,
market) with a capability matrix, while this module governs per-AGENT claim
accountability; the schemas and semantics differ.
"""
from __future__ import annotations

from models.common import discrete_research as D

DISPOSITIONS = ("CLAIMED", "ABSTAINED", "INELIGIBLE", "EXCLUDED")
ABSTAIN_REASONS = ("NO_DISTRIBUTION", "LOW_CONFIDENCE", "MODEL_UNAVAILABLE", "OTHER")

# PROVISIONAL threshold: an agent silently excluding more than this fraction of
# eligible fixtures (no claim, no declared abstention) is flagged for review.
# 0.10 is a pilot value, not validated; tightening/relaxing is a policy decision.
WITHHOLDING_FLAG_FRACTION = 0.10

SILENT_NON_PREDICTION = "SILENT_NON_PREDICTION"


def _require_str(value, code: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{code}: expected a non-empty string, got {value!r}")
    return value


def coverage_report(eligible_events: list[dict], claims: list[dict], *,
                    agent_id: str, as_of_utc: str) -> dict:
    """Assign exactly one disposition to every eligible event for one agent.

    eligible_events: [{"event_id", "scheduled_start_utc", "league", ...}]; an
      event carrying {"ineligible": true, "ineligible_reason": ...} is
      dispositioned INELIGIBLE and removed from the coverage denominator.
    claims: this agent's claim rows {"event_id", "agent_id", "claim_id"?...}
      and/or abstention rows {"event_id", "agent_id", "disposition": "ABSTAINED",
      "reason": ...}. Rows for other agents are ignored.
    """
    agent_id = _require_str(agent_id, "ATS_COVERAGE_AGENT_ID")
    D.stamp(as_of_utc)  # validates a tz-aware ISO timestamp; keep original string

    claims_by_event: dict[str, dict] = {}
    abstentions_by_event: dict[str, dict] = {}
    for row in claims or []:
        if not isinstance(row, dict) or row.get("agent_id") != agent_id:
            continue
        event_id = row.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            raise ValueError(f"ATS_COVERAGE_EVENT_ID: claim row missing event_id: {row!r}")
        if row.get("disposition") == "ABSTAINED":
            abstentions_by_event.setdefault(event_id, row)
        else:
            claims_by_event.setdefault(event_id, row)

    dispositions: dict[str, dict] = {}
    incidents: list[dict] = []
    n_eligible = n_claimed = n_abstained = n_excluded = n_ineligible = 0

    for event in eligible_events or []:
        if not isinstance(event, dict):
            raise ValueError(f"ATS_COVERAGE_EVENT_ROW: expected dict, got {event!r}")
        event_id = _require_str(event.get("event_id"), "ATS_COVERAGE_EVENT_ID")

        if event.get("ineligible"):
            n_ineligible += 1
            dispositions[event_id] = {
                "event_id": event_id,
                "disposition": "INELIGIBLE",
                "reason": event.get("ineligible_reason"),
            }
            continue

        n_eligible += 1
        claim = claims_by_event.get(event_id)
        if claim is not None:
            n_claimed += 1
            entry = {"event_id": event_id, "disposition": "CLAIMED"}
            if claim.get("claim_id") is not None:
                entry["claim_id"] = claim["claim_id"]
            dispositions[event_id] = entry
            continue

        abstention = abstentions_by_event.get(event_id)
        if abstention is not None and abstention.get("reason") in ABSTAIN_REASONS:
            n_abstained += 1
            dispositions[event_id] = {
                "event_id": event_id,
                "disposition": "ABSTAINED",
                "reason": abstention["reason"],
            }
            continue

        # No claim, and no VALID declared abstention: silent non-prediction.
        n_excluded += 1
        entry = {"event_id": event_id, "disposition": "EXCLUDED"}
        if abstention is not None:
            entry["invalid_abstain_reason"] = abstention.get("reason")
        dispositions[event_id] = entry
        incidents.append({
            "event_id": event_id,
            "code": SILENT_NON_PREDICTION,
            "detail": "eligible fixture with no claim and no valid declared abstention",
        })

    return {
        "agent_id": agent_id,
        "as_of_utc": as_of_utc,
        "eligible": n_eligible,
        "claimed": n_claimed,
        "abstained": n_abstained,
        "excluded": n_excluded,
        "ineligible": n_ineligible,
        "coverage_rate": (n_claimed / n_eligible) if n_eligible else 0.0,
        "incidents": incidents,
        "dispositions": dispositions,
    }


def withholding_metric(report: dict) -> dict:
    """Silent-withholding detector over a coverage_report result.

    flag is True when the silently-excluded fraction strictly exceeds
    WITHHOLDING_FLAG_FRACTION (provisional 0.10): the agent is withholding
    eligible fixtures without declared abstentions.
    """
    eligible = int(report.get("eligible", 0))
    excluded = int(report.get("excluded", 0))
    claimed = int(report.get("claimed", 0))
    excluded_fraction = (excluded / eligible) if eligible else 0.0
    claims_per_eligible = (claimed / eligible) if eligible else 0.0
    return {
        "excluded_fraction": excluded_fraction,
        "claims_per_eligible": claims_per_eligible,
        "flag": excluded_fraction > WITHHOLDING_FLAG_FRACTION,
    }
