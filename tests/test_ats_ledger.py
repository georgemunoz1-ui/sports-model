"""Tests for ats.ledger — ATS agent performance ledger with uncertainty."""
from __future__ import annotations

import json
import math

import pytest

from ats.ledger import (
    BAND_NOTE,
    LEDGER_SCHEMA,
    PILOT_WEIGHTS,
    agent_summary,
    append_record,
    compare_to_benchmark,
    sample_band,
    seal_record,
    verify_ledger,
)

T0 = "2026-08-31T12:00:00+00:00"
T1 = "2026-09-01T00:00:00+00:00"


def _record(i, result="COVER", brier=0.20, log_loss=0.40, crps=None, clv=None,
            roi=0.90, settled=T1):
    return {
        "schema": LEDGER_SCHEMA,
        "agent_id": "agent-alpha",
        "claim_id": f"claim-{i}",
        "event_id": f"event-{i}",
        "league": "nba",
        "committed_at_utc": T0,
        "settled_at_utc": settled,
        "result": result,
        "unconditional_brier": brier,
        "conditional_log_loss": log_loss,
        "conditional_basis": "conditional on the claim line",
        "margin_crps": crps,
        "clv": clv,
        "clv_basis": None if clv is None else "pinnacle_close",
        "paper_roi_units": roi,
    }


def _wilson_oracle(covers, n, z=1.959963984540054):
    """Independent first-principles Wilson score interval."""
    p = covers / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return center - half, center + half


# --- seal / append / verify round trip -------------------------------------

def test_seal_append_verify_round_trip(tmp_path):
    path = tmp_path / "ledger.jsonl"
    for i in range(3):
        append_record(path, _record(i))
    out = verify_ledger(path)
    assert out == {"rows": 3, "valid": 3, "corrupt": []}

    lines = path.read_text().splitlines()
    assert len(lines) == 3
    for line in lines:
        row = json.loads(line)
        assert row["schema"] == LEDGER_SCHEMA
        assert isinstance(row["record_sha256"], str) and len(row["record_sha256"]) == 64


def test_seal_record_refuses_reseal():
    sealed = seal_record(_record(0))
    with pytest.raises(ValueError, match="ATS_LEDGER_ALREADY_SEALED"):
        seal_record(sealed)


def test_verify_detects_tampered_line(tmp_path):
    path = tmp_path / "ledger.jsonl"
    for i in range(3):
        append_record(path, _record(i))

    # Hand-edit the middle line: change its content without resealing.
    lines = path.read_text().splitlines()
    row = json.loads(lines[1])
    row["unconditional_brier"] = 0.9  # altered after sealing
    lines[1] = json.dumps(row, sort_keys=True, separators=(",", ":"))
    path.write_text("\n".join(lines) + "\n")

    out = verify_ledger(path)
    assert out["rows"] == 3
    assert out["valid"] == 2
    assert out["corrupt"] == [2]


def test_verify_missing_file_is_empty(tmp_path):
    assert verify_ledger(tmp_path / "absent.jsonl") == {"rows": 0, "valid": 0, "corrupt": []}


def test_append_refuses_directory(tmp_path):
    with pytest.raises(ValueError, match="ATS_LEDGER_NOT_JSONL"):
        append_record(tmp_path, _record(0))


def test_append_refuses_non_jsonl_existing_file(tmp_path):
    path = tmp_path / "ledger.jsonl"
    path.write_text("this is not json\n")
    with pytest.raises(ValueError, match="ATS_LEDGER_NOT_JSONL"):
        append_record(path, _record(0))
    # File untouched by the refusal.
    assert path.read_text() == "this is not json\n"


def test_append_refuses_foreign_jsonl(tmp_path):
    path = tmp_path / "ledger.jsonl"
    path.write_text(json.dumps({"schema": "other.schema.v9"}) + "\n")
    with pytest.raises(ValueError, match="ATS_LEDGER_NOT_JSONL"):
        append_record(path, _record(0))


# --- sample bands -----------------------------------------------------------

@pytest.mark.parametrize("n,band", [
    (0, "LEARNING"),
    (99, "LEARNING"),
    (100, "PROVISIONAL"),
    (249, "PROVISIONAL"),
    (250, "DEGRADATION_REVIEW"),
    (499, "DEGRADATION_REVIEW"),
    (500, "RETIREMENT_OR_PROMOTION_REVIEW"),
    (999, "RETIREMENT_OR_PROMOTION_REVIEW"),
    (1000, "STABILITY_ASSESSMENT"),
    (1500, "STABILITY_ASSESSMENT"),
])
def test_sample_band_boundaries(n, band):
    assert sample_band(n) == band


# --- agent_summary ----------------------------------------------------------

def test_agent_summary_composite_and_record():
    records = [
        _record(0, result="COVER", brier=0.20, log_loss=0.40, roi=0.90),
        _record(1, result="LOSS", brier=0.30, log_loss=0.60, roi=-1.00),
        _record(2, result="PUSH", brier=0.25, log_loss=0.50, roi=0.0),
    ]
    s = agent_summary(records)

    assert s["n_settled"] == 3
    assert s["n_decisions"] == 2
    assert s["n_pushes"] == 1
    assert s["record"] == "1-1-1"
    assert s["cover_rate_ex_push"] == pytest.approx(0.5)

    assert s["mean_unconditional_brier"] == pytest.approx((0.20 + 0.30 + 0.25) / 3)
    assert s["mean_conditional_log_loss"] == pytest.approx(0.50)
    assert s["mean_margin_crps"] is None
    assert s["mean_clv"] is None

    # Only brier + log_loss present: weights .35/.30 renormalize over .65.
    expected = (s["mean_unconditional_brier"] * 0.35 + 0.50 * 0.30) / 0.65
    assert s["composite"] == pytest.approx(expected)
    assert s["composite_basis"]["renormalized"] is True
    assert s["composite_basis"]["missing"] == ["margin_crps", "clv"]
    assert s["composite_basis"]["used"] == {
        "settlement_brier": 0.35, "settlement_log_loss": 0.30}

    # Pushes net 0 units; ROI % is over decision stakes (2 units).
    assert s["paper_roi_units"] == pytest.approx(-0.10)
    assert s["paper_roi_pct"] == pytest.approx(-5.0)

    assert s["sample_band"] == "LEARNING"
    assert "PROVISIONAL" in s["band_note"]
    assert s["band_note"] == BAND_NOTE
    assert "Wilson" in s["interval_note"]


def test_agent_summary_wilson_hand_check():
    # n=100, covers=55: doc calculator gives 45.2%-64.4%.
    records = ([_record(i, result="COVER") for i in range(55)]
               + [_record(100 + i, result="LOSS") for i in range(45)])
    s = agent_summary(records)
    low, high = _wilson_oracle(55, 100)
    assert s["wilson_95"]["low"] == pytest.approx(low, abs=1e-12)
    assert s["wilson_95"]["high"] == pytest.approx(high, abs=1e-12)
    assert s["wilson_95"]["low"] == pytest.approx(0.452, abs=1e-3)
    assert s["wilson_95"]["high"] == pytest.approx(0.644, abs=1e-3)


def test_agent_summary_wilson_single_decision():
    s = agent_summary([_record(0, result="COVER")])
    low, high = s["wilson_95"]["low"], s["wilson_95"]["high"]
    assert math.isfinite(low) and math.isfinite(high)
    assert 0.0 < low < high < 1.0


def test_agent_summary_all_metrics_present_no_renormalize():
    records = [_record(0, result="COVER", brier=0.20, log_loss=0.40,
                      crps=3.0, clv=1.5)]
    s = agent_summary(records)
    expected = (0.20 * 0.35 + 0.40 * 0.30 + 3.0 * 0.20 + 1.5 * 0.15)
    assert s["composite"] == pytest.approx(expected)
    assert s["composite_basis"]["renormalized"] is False
    assert s["composite_basis"]["missing"] == []


def test_agent_summary_empty():
    s = agent_summary([])
    assert s["n_settled"] == 0
    assert s["record"] == "0-0-0"
    assert s["cover_rate_ex_push"] is None
    assert s["wilson_95"] == {"low": None, "high": None}
    assert s["composite"] is None
    assert s["paper_roi_pct"] is None
    assert s["sample_band"] == "LEARNING"


def test_pilot_weights_constant():
    assert PILOT_WEIGHTS == {"settlement_brier": 0.35, "settlement_log_loss": 0.30,
                             "margin_crps": 0.20, "clv": 0.15}
    assert sum(PILOT_WEIGHTS.values()) == pytest.approx(1.0)


# --- compare_to_benchmark ---------------------------------------------------

def test_compare_to_benchmark_positive_reward():
    records = [_record(i, result="COVER", log_loss=0.5) for i in range(4)]
    out = compare_to_benchmark(records)
    assert out["n"] == 4
    # ln(2) - 0.5 = 0.1931...
    assert out["mean_reward"] == pytest.approx(0.1931, abs=1e-4)
    assert out["positive"] is True
    # Constant reward => zero-width interval at the mean.
    assert out["ci95"]["low"] == pytest.approx(out["mean_reward"])
    assert out["ci95"]["high"] == pytest.approx(out["mean_reward"])


def test_compare_to_benchmark_skips_pushes_and_none():
    records = [
        _record(0, result="PUSH", log_loss=0.5),
        _record(1, result="COVER", log_loss=None),
    ]
    out = compare_to_benchmark(records)
    assert out["n"] == 0
    assert out["mean_reward"] is None
    assert out["positive"] is False
