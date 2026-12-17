import pytest
from council_behavioral_monitor import (
    AggregateBehavioralMonitor,
    BehavioralBaseline,
    SeatEvent,
)


def make_healthy_window():
    events = []
    patterns = [
        ("HOLD", ["PASS", "PASS", "PASS", "PASS", "PASS", "PASS"]),
        ("PASS", ["HOLD", "PASS", "PASS", "PASS", "PASS", "PASS"]),
        ("HOLD", ["HOLD", "HOLD", "PASS", "PASS", "PASS", "PASS"]),
        ("PASS", ["PASS", "PASS", "PASS", "PASS", "PASS", "PASS"]),
        ("PASS", ["HOLD", "PASS", "PASS", "PASS", "PASS", "PASS"]),
    ]
    ts = 1_765_960_000
    for idx, (s13_v, core_vs) in enumerate(patterns, start=1):
        cid = f"case-{idx}"
        events.append(SeatEvent("run-1", cid, "seat-13", "adversary", s13_v, 3, 280, 7.5, 2200, ts + idx))
        for j, cv in enumerate(core_vs, start=1):
            events.append(SeatEvent("run-1", cid, f"seat-{j}", "reviewer", cv, 2, 250, 6.0, 1900, ts + idx))
    return events


def test_healthy_baseline_emits_zero_alerts():
    mon = AggregateBehavioralMonitor(BehavioralBaseline())
    report = mon.evaluate(make_healthy_window())
    assert report["status"] == "HEALTHY"
    assert report["summary"]["alert_count"] == 0
    assert len(report["report_sha256"]) == 64


def test_detects_rubber_stamp_and_unanimous_consensus():
    events = []
    for i in range(1, 6):
        cid = f"case-{i}"
        events.append(SeatEvent("run-2", cid, "seat-13", "adversary", "PASS", 2, 240, 6.0, 1800, 100 + i))
        for j in range(1, 7):
            events.append(SeatEvent("run-2", cid, f"seat-{j}", "reviewer", "PASS", 2, 240, 5.5, 1700, 100 + i))
    report = AggregateBehavioralMonitor().evaluate(events)
    codes = {a["code"] for a in report["alerts"]}
    assert report["status"] == "CRITICAL_HOLD"
    assert "CORE_RUBBER_STAMP_DRIFT" in codes
    assert "SEAT13_ADVERSARIAL_COLLAPSE" in codes
    assert "UNANIMOUS_CONSENSUS_SPIKE" in codes


def test_detects_seat13_hold_fatigue_and_evidence_decay():
    events = make_healthy_window()
    for e in events:
        if e.role == "adversary":
            e.verdict = "HOLD"
        if e.seat_id == "seat-2":
            e.evidence_bytes = 60
    report = AggregateBehavioralMonitor().evaluate(events)
    codes = {a["code"] for a in report["alerts"]}
    assert "SEAT13_HOLD_FATIGUE" in codes
    assert "EVIDENCE_EFFORT_DECAY" in codes
    decay_alert = next(a for a in report["alerts"] if a["code"] == "EVIDENCE_EFFORT_DECAY")
    assert decay_alert["scope"] == "seat-2"
    assert decay_alert["recommended_action"] == "QUARANTINE_SEAT"


def test_detects_p95_tail_latency_and_token_spike():
    events = make_healthy_window()
    for e in events[-3:]:
        e.latency_sec = 28.0
        e.tokens_used = 8200
    report = AggregateBehavioralMonitor().evaluate(events)
    codes = {a["code"] for a in report["alerts"]}
    assert "TAIL_LATENCY_STALL" in codes
    assert "TOKEN_BUDGET_SPIKE" in codes
