"""Tests for ats.gates -- survival gates and integrity quarantine."""

import json

import pytest

from ats.gates import (
    DEFAULT_CRITERIA,
    INTEGRITY_VIOLATIONS,
    QUARANTINED,
    STATES,
    decision_log_append,
    digest,
    evaluate_survival,
    research_only_continuation,
    sample_band,
    seal_decision,
    verify_decisions,
)

NOW = "2026-02-01T00:00:00Z"
POLICY = "ats-gates-v1"


def _gate(**kw):
    args = dict(
        agent_id="agent-7",
        current_state="NEW",
        summary={"n": 0, "mean_brier": None},
        integrity_flags=[],
        criteria={},
        now_utc=NOW,
        policy_version=POLICY,
    )
    args.update(kw)
    return evaluate_survival(**args)


# ---------------------------------------------------------------------------
# integrity quarantine: separate pathway, bypasses performance
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("flag", INTEGRITY_VIOLATIONS)
@pytest.mark.parametrize("state", STATES)
def test_any_integrity_violation_quarantines_regardless_of_performance(flag, state):
    d = _gate(current_state=state,
              summary={"n": 1000, "mean_brier": 0.10, "out_of_sample": True},
              integrity_flags=[flag])
    assert d["to_state"] == QUARANTINED
    assert d["from_state"] == state
    assert any(flag in r for r in d["reasons"])


def test_perfect_performance_does_not_block_quarantine():
    d = _gate(current_state="ACTIVE",
              summary={"n": 5000, "mean_brier": 0.0, "out_of_sample": True},
              integrity_flags=["FABRICATED_QUOTE"])
    assert d["to_state"] == QUARANTINED


def test_unrecognised_flag_does_not_quarantine():
    d = _gate(current_state="ACTIVE",
              summary={"n": 120, "mean_brier": 0.20},
              integrity_flags=["SUSPICIOUS_VIBES"])
    assert d["to_state"] != QUARANTINED
    assert any("SUSPICIOUS_VIBES" in e for e in d["evidence"])


# ---------------------------------------------------------------------------
# performance transitions
# ---------------------------------------------------------------------------
def test_new_agent_small_sample_stays_learning_shadow():
    d = _gate(current_state="NEW", summary={"n": 50, "mean_brier": 0.20})
    assert d["to_state"] == "LEARNING"
    assert any("shadow" in r.lower() for r in d["reasons"])
    assert any("min_n_active" in r for r in d["reasons"])


def test_sufficient_sample_good_brier_promotes_active():
    d = _gate(current_state="NEW", summary={"n": 120, "mean_brier": 0.20})
    assert d["to_state"] == "ACTIVE"


def test_warning_band():
    d = _gate(current_state="ACTIVE", summary={"n": 120, "mean_brier": 0.26})
    assert d["to_state"] == "WARNING"
    assert any("warning_brier" in r for r in d["reasons"])


def test_probation_band_sustained():
    d = _gate(current_state="WARNING", summary={"n": 300, "mean_brier": 0.29})
    assert d["to_state"] == "PROBATION"
    assert any("probation_brier" in r for r in d["reasons"])


def test_missing_brier_is_insufficient_evidence_not_punishment():
    d = _gate(current_state="ACTIVE", summary={"n": 400, "mean_brier": None})
    assert d["to_state"] == "ACTIVE"
    assert any("INSUFFICIENT_EVIDENCE" in r for r in d["reasons"])


# ---------------------------------------------------------------------------
# retirement requires demonstrated out-of-sample underperformance
# ---------------------------------------------------------------------------
def test_retirement_with_out_of_sample_underperformance():
    d = _gate(current_state="PROBATION",
              summary={"n": 600, "mean_brier": 0.31, "out_of_sample": True})
    assert d["to_state"] == "RETIRED"


def test_same_numbers_without_out_of_sample_never_retire():
    d = _gate(current_state="PROBATION",
              summary={"n": 600, "mean_brier": 0.31, "out_of_sample": False})
    assert d["to_state"] != "RETIRED"
    assert d["to_state"] in ("PROBATION", "WARNING")
    assert any("RETIREMENT_BARRED" in r for r in d["reasons"])


def test_retirement_also_requires_min_sample():
    d = _gate(current_state="PROBATION",
              summary={"n": 300, "mean_brier": 0.31, "out_of_sample": True})
    assert d["to_state"] != "RETIRED"


def test_criteria_defaults_documented_and_overridable():
    assert DEFAULT_CRITERIA["min_n_active"] == 100
    assert DEFAULT_CRITERIA["retire_brier"] == 0.30
    d = _gate(summary={"n": 60, "mean_brier": 0.20}, criteria={"min_n_active": 50})
    assert d["to_state"] == "ACTIVE"
    with pytest.raises(ValueError, match="ATS_GATES_UNKNOWN_CRITERIA"):
        _gate(criteria={"made_up_key": 1})


# ---------------------------------------------------------------------------
# research-only continuation
# ---------------------------------------------------------------------------
def test_retired_continues_research_only():
    cont = research_only_continuation("RETIRED")
    assert cont["research_only"] is True
    assert cont["shadow_execution"] is True
    assert cont["official_units"] == 0.0


def test_quarantined_shadow_but_no_official_claims():
    cont = research_only_continuation(QUARANTINED)
    assert cont["shadow_execution"] is True
    assert cont["official_units"] == 0.0
    assert cont["official_claims"] == "BARRED"


def test_active_executes_normally():
    cont = research_only_continuation("ACTIVE")
    assert cont["research_only"] is False
    assert cont["shadow_execution"] is False


# ---------------------------------------------------------------------------
# sealing + append-only decision log
# ---------------------------------------------------------------------------
def test_seal_decision_digest_roundtrip_and_no_mutation():
    d = _gate(summary={"n": 10})
    assert "decision_sha256" in d
    body = {k: v for k, v in d.items() if k != "decision_sha256"}
    assert d["decision_sha256"] == digest(body)
    # criteria frozen into evidence via digest
    assert any(e.startswith("criteria_sha256:") for e in d["evidence"])
    assert d["decided_at_utc"] == NOW
    assert d["policy_version"] == POLICY
    # sealing again is idempotent and does not mutate the input
    again = seal_decision(d)
    assert again == d


def test_decision_log_append_and_verify(tmp_path):
    path = tmp_path / "decisions.jsonl"
    d1 = _gate(agent_id="a1", summary={"n": 10})
    d2 = _gate(agent_id="a2", summary={"n": 700, "mean_brier": 0.31,
                                       "out_of_sample": True})
    decision_log_append(path, d1)
    decision_log_append(path, d2)
    result = verify_decisions(path)
    assert result["ok"] is True
    assert result["n"] == 2
    assert result["failures"] == []


def test_verify_decisions_detects_tampering(tmp_path):
    path = tmp_path / "decisions.jsonl"
    decision_log_append(path, _gate(agent_id="a1", summary={"n": 10}))
    decision_log_append(path, _gate(agent_id="a2", summary={"n": 10}))

    lines = path.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[1])
    tampered["to_state"] = "ACTIVE"  # retro-doctored verdict
    lines[1] = json.dumps(tampered, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    result = verify_decisions(path)
    assert result["ok"] is False
    assert result["n"] == 2
    assert result["failures"] == [{"line": 2, "reason": "DIGEST_MISMATCH"}]


def test_verify_decisions_missing_file_is_empty_ok(tmp_path):
    result = verify_decisions(tmp_path / "nope.jsonl")
    assert result == {"ok": True, "n": 0, "failures": []}


# ---------------------------------------------------------------------------
# sample bands
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("n,expected", [
    (0, "LEARNING"),
    (99, "LEARNING"),
    (100, "PROVISIONAL"),
    (249, "PROVISIONAL"),
    (250, "DEGRADATION_REVIEW"),
    (499, "DEGRADATION_REVIEW"),
    (500, "RETIREMENT_OR_PROMOTION_REVIEW"),
    (999, "RETIREMENT_OR_PROMOTION_REVIEW"),
    (1000, "STABILITY_ASSESSMENT"),
    (10_000, "STABILITY_ASSESSMENT"),
])
def test_sample_band_boundaries(n, expected):
    assert sample_band(n) == expected


def test_sample_band_negative_raises():
    with pytest.raises(ValueError, match="ATS_GATES_BAD_N"):
        sample_band(-1)
