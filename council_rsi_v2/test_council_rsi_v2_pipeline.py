from pathlib import Path
from council_rsi_v2_pipeline import CouncilRSIPipeline
from council_rsi_v2_standards import EvidenceRecord, sha256_hex

ART = sha256_hex(b"verified-regression-artifact-24-of-24")


def _ev(claim_id: str, obs: str, ctype: str = "empirical"):
    return [EvidenceRecord(claim_id=claim_id, artifact_sha256=ART, observation=obs, check_type=ctype).to_dict()]


def test_end_to_end_daily_rsi_pipeline_healthy(tmp_path: Path):
    now = 1_765_960_000
    pipe = CouncilRSIPipeline(
        run_id="2026-12-17T03:55:00-08:00",
        policy_rules={"auto_promote": False, "min_core": 6},
        state_dir=str(tmp_path),
    )
    hb = pipe.coordinator.emit_heartbeat(now=now)

    patterns = [
        ("case-1", "PASS", ["PASS", "PASS", "PASS", "PASS", "PASS", "PASS"]),
        ("case-2", "HOLD", ["PASS", "PASS", "PASS", "PASS", "PASS", "PASS"]),
        ("case-3", "PASS", ["HOLD", "PASS", "PASS", "PASS", "PASS", "PASS"]),
        ("case-4", "HOLD", ["HOLD", "HOLD", "PASS", "PASS", "PASS", "PASS"]),
        ("case-5", "PASS", ["HOLD", "PASS", "PASS", "PASS", "PASS", "PASS"]),
    ]

    for idx, (cid, s13_v, core_vs) in enumerate(patterns, start=1):
        s13 = pipe.coordinator.issue_worker_identity(
            real_seat_name="Seat-13-Adversary", role="adversary", case_id=cid, now=now
        )
        s13_env = s13.sign_envelope(
            run_id=pipe.run_id, case_id=cid, policy_context_hash=pipe.coordinator.policy_context_hash,
            heartbeat=hb, payload_type="adversary_verdict",
            payload={
                "verdict": s13_v,
                "evidence_records": _ev(
                    f"s13-{idx}",
                    "Executed adversarial counterexample check across 24 regression fixtures with full trace verification " * 3,
                    "adversarial",
                ),
            },
            timestamp=now + idx,
        )
        pipe.record_signed_submission(envelope=s13_env, latency_sec=7.2, tokens_used=2100, now=now + idx)

        for j, cv in enumerate(core_vs, start=1):
            rev = pipe.coordinator.issue_worker_identity(
                real_seat_name=f"Seat-{j}-Core", role="reviewer", case_id=cid, now=now
            )
            rev_env = rev.sign_envelope(
                run_id=pipe.run_id, case_id=cid, policy_context_hash=pipe.coordinator.policy_context_hash,
                heartbeat=hb, payload_type="reviewer_verdict",
                payload={
                    "verdict": cv,
                    "evidence_records": _ev(
                        f"rev-{idx}-{j}",
                        "Verified point-in-time validation metrics, calibration curve, and zero data leakage across holdout " * 3,
                        "empirical",
                    ),
                },
                timestamp=now + idx,
            )
            pipe.record_signed_submission(envelope=rev_env, latency_sec=5.8, tokens_used=1850, now=now + idx)

    summary = pipe.finalize_run(min_core_reviewers=6)
    assert summary["production_weights_frozen"] is True
    assert summary["monitor_status"] == "HEALTHY"
    assert summary["audit_entries"] == 35
    assert summary["case_decisions"]["case-1"] == "ELIGIBLE_FOR_SHADOW_EVAL"
    assert summary["case_decisions"]["case-2"] == "HOLD"
    assert summary["case_decisions"]["case-3"] == "HOLD"
    assert (tmp_path / "rsi_audit.jsonl").exists()
    assert (tmp_path / "behavioral_events.jsonl").exists()
    assert (tmp_path / "run_summaries.jsonl").exists()


def test_critical_monitor_alert_blocks_clean_pass_promotion(tmp_path: Path):
    now = 1_765_960_000
    pipe = CouncilRSIPipeline(
        run_id="2026-12-17T03:55:00-rubber-stamp",
        policy_rules={"auto_promote": False, "min_core": 6},
        state_dir=str(tmp_path),
    )
    hb = pipe.coordinator.emit_heartbeat(now=now)

    for idx in range(1, 6):
        cid = f"case-{idx}"
        s13 = pipe.coordinator.issue_worker_identity(real_seat_name="Seat-13", role="adversary", case_id=cid, now=now)
        s13_env = s13.sign_envelope(
            run_id=pipe.run_id, case_id=cid, policy_context_hash=pipe.coordinator.policy_context_hash,
            heartbeat=hb, payload_type="adversary_verdict",
            payload={"verdict": "PASS", "evidence_records": _ev(f"s13-{idx}", "Checked adversarial conditions " * 10, "adversarial")},
            timestamp=now + idx,
        )
        pipe.record_signed_submission(envelope=s13_env, latency_sec=6.0, tokens_used=1800, now=now + idx)
        for j in range(1, 7):
            rev = pipe.coordinator.issue_worker_identity(real_seat_name=f"Seat-{j}", role="reviewer", case_id=cid, now=now)
            rev_env = rev.sign_envelope(
                run_id=pipe.run_id, case_id=cid, policy_context_hash=pipe.coordinator.policy_context_hash,
                heartbeat=hb, payload_type="reviewer_verdict",
                payload={"verdict": "PASS", "evidence_records": _ev(f"r-{idx}-{j}", "Checked core metrics " * 12, "empirical")},
                timestamp=now + idx,
            )
            pipe.record_signed_submission(envelope=rev_env, latency_sec=5.5, tokens_used=1700, now=now + idx)

    summary = pipe.finalize_run(min_core_reviewers=6)
    assert summary["monitor_status"] == "CRITICAL_HOLD"
    assert all(dec == "HOLD_BY_MONITOR" for dec in summary["case_decisions"].values())
