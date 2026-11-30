"""Tests for ats.coverage — agent coverage accountability (earn-or-die)."""
from __future__ import annotations

import pytest

from ats.coverage import (
    ABSTAIN_REASONS,
    DISPOSITIONS,
    WITHHOLDING_FLAG_FRACTION,
    coverage_report,
    withholding_metric,
)

AS_OF = "2026-09-01T00:00:00+00:00"
AGENT = "agent-alpha"


def _events(n, prefix="E"):
    return [
        {"event_id": f"{prefix}{i}", "scheduled_start_utc": AS_OF, "league": "nba"}
        for i in range(n)
    ]


def _claims_for(event_ids, agent=AGENT):
    return [{"event_id": e, "agent_id": agent, "claim_id": f"c-{e}"} for e in event_ids]


def test_constants_match_spec():
    assert DISPOSITIONS == ("CLAIMED", "ABSTAINED", "INELIGIBLE", "EXCLUDED")
    assert ABSTAIN_REASONS == ("NO_DISTRIBUTION", "LOW_CONFIDENCE",
                               "MODEL_UNAVAILABLE", "OTHER")
    assert WITHHOLDING_FLAG_FRACTION == 0.10


def test_ten_events_claim_seven_abstain_one_two_silent():
    events = _events(10)
    claims = _claims_for([f"E{i}" for i in range(7)])
    claims.append({"event_id": "E7", "agent_id": AGENT,
                   "disposition": "ABSTAINED", "reason": "NO_DISTRIBUTION"})
    report = coverage_report(events, claims, agent_id=AGENT, as_of_utc=AS_OF)

    assert report["eligible"] == 10
    assert report["claimed"] == 7
    assert report["abstained"] == 1
    assert report["excluded"] == 2
    assert report["ineligible"] == 0
    assert report["coverage_rate"] == pytest.approx(0.7)
    assert len(report["incidents"]) == 2
    assert {i["code"] for i in report["incidents"]} == {"SILENT_NON_PREDICTION"}
    assert {i["event_id"] for i in report["incidents"]} == {"E8", "E9"}
    assert report["dispositions"]["E7"] == {
        "event_id": "E7", "disposition": "ABSTAINED", "reason": "NO_DISTRIBUTION"}
    assert report["dispositions"]["E0"]["disposition"] == "CLAIMED"
    assert report["dispositions"]["E0"]["claim_id"] == "c-E0"


def test_ineligible_event_flagged_by_event_record():
    events = _events(3)
    events[2] = {**events[2], "ineligible": True, "ineligible_reason": "FRIENDLY"}
    claims = _claims_for(["E0", "E1"])
    report = coverage_report(events, claims, agent_id=AGENT, as_of_utc=AS_OF)

    assert report["dispositions"]["E2"]["disposition"] == "INELIGIBLE"
    assert report["dispositions"]["E2"]["reason"] == "FRIENDLY"
    # Ineligible events leave the coverage denominator entirely.
    assert report["eligible"] == 2
    assert report["ineligible"] == 1
    assert report["claimed"] == 2
    assert report["coverage_rate"] == pytest.approx(1.0)


def test_claims_from_other_agents_are_ignored():
    events = _events(4)
    claims = _claims_for(["E0", "E1"], agent="agent-beta")  # wrong agent
    claims += _claims_for(["E0"])  # right agent, one event
    report = coverage_report(events, claims, agent_id=AGENT, as_of_utc=AS_OF)

    assert report["claimed"] == 1
    assert report["excluded"] == 3
    assert report["dispositions"]["E1"]["disposition"] == "EXCLUDED"


def test_withholding_metric_flag_threshold():
    flagged = withholding_metric({"eligible": 10, "excluded": 2, "claimed": 8})
    assert flagged["excluded_fraction"] == pytest.approx(0.2)
    assert flagged["claims_per_eligible"] == pytest.approx(0.8)
    assert flagged["flag"] is True

    clean = withholding_metric({"eligible": 10, "excluded": 0, "claimed": 10})
    assert clean["excluded_fraction"] == pytest.approx(0.0)
    assert clean["flag"] is False

    # Boundary: the comparison is strictly greater-than, so exactly the
    # threshold fraction does NOT flag.
    boundary = withholding_metric({"eligible": 10, "excluded": 1, "claimed": 9})
    assert boundary["excluded_fraction"] == pytest.approx(0.10)
    assert boundary["flag"] is False

    empty = withholding_metric({"eligible": 0, "excluded": 0, "claimed": 0})
    assert empty["excluded_fraction"] == 0.0
    assert empty["claims_per_eligible"] == 0.0
    assert empty["flag"] is False


@pytest.mark.parametrize("bad_reason", [None, "VIBES", "", 42])
def test_abstain_without_valid_reason_is_silent_exclusion(bad_reason):
    events = _events(1)
    claims = [{"event_id": "E0", "agent_id": AGENT,
               "disposition": "ABSTAINED", "reason": bad_reason}]
    report = coverage_report(events, claims, agent_id=AGENT, as_of_utc=AS_OF)

    assert report["abstained"] == 0
    assert report["excluded"] == 1
    assert report["dispositions"]["E0"]["disposition"] == "EXCLUDED"
    assert len(report["incidents"]) == 1
    assert report["incidents"][0]["code"] == "SILENT_NON_PREDICTION"


def test_every_eligible_event_has_exactly_one_disposition():
    events = _events(12)
    events[11] = {**events[11], "ineligible": True, "ineligible_reason": "X"}
    claims = _claims_for([f"E{i}" for i in range(5)])
    claims.append({"event_id": "E5", "agent_id": AGENT,
                   "disposition": "ABSTAINED", "reason": "LOW_CONFIDENCE"})
    report = coverage_report(events, claims, agent_id=AGENT, as_of_utc=AS_OF)

    event_ids = {e["event_id"] for e in events}
    assert set(report["dispositions"]) == event_ids  # exactly one each
    counts = (report["claimed"] + report["abstained"]
              + report["excluded"] + report["ineligible"])
    assert counts == len(events)
    assert report["eligible"] == report["claimed"] + report["abstained"] + report["excluded"]


def test_zero_eligible_events_coverage_rate_zero():
    report = coverage_report([], [], agent_id=AGENT, as_of_utc=AS_OF)
    assert report["eligible"] == 0
    assert report["coverage_rate"] == 0.0
    assert report["incidents"] == []
