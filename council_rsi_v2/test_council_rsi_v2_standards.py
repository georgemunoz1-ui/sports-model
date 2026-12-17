import pytest
from council_rsi_v2_standards import (
    CoordinatorVerifier,
    EvidenceRecord,
    SEEDED_BLIND_CASES,
    VerificationError,
    score_blind_exercise,
    sha256_hex,
)

ART_A = sha256_hex(b"regression-receipt-artifact-a")
ART_B = sha256_hex(b"repro-script-artifact-b")


def make_evidence(claim_id="c1", obs="Verified 24/24 regression tests with zero drift", ctype="empirical", art=ART_A):
    return [EvidenceRecord(claim_id=claim_id, artifact_sha256=art, observation=obs, check_type=ctype).to_dict()]


def test_seat13_first_sign_and_core_dispatch_gate():
    now = 1_765_960_000
    coord = CoordinatorVerifier("run-1", {"max_turns": 8})
    hb = coord.emit_heartbeat(now=now)
    s13 = coord.issue_worker_identity(real_seat_name="Seat-13-Adversary", role="adversary", case_id="case-1", now=now)
    rev1 = coord.issue_worker_identity(real_seat_name="Seat-1-Math", role="reviewer", case_id="case-1", now=now)

    assert not coord.can_dispatch_core_reviewers("case-1")

    rev_env = rev1.sign_envelope(
        run_id="run-1", case_id="case-1", policy_context_hash=coord.policy_context_hash,
        heartbeat=hb, payload_type="reviewer_verdict",
        payload={"verdict": "PASS", "evidence_records": make_evidence()}, timestamp=now,
    )
    with pytest.raises(VerificationError, match="Dispatch gate"):
        coord.verify_and_record(rev_env, now=now)

    s13_env = s13.sign_envelope(
        run_id="run-1", case_id="case-1", policy_context_hash=coord.policy_context_hash,
        heartbeat=hb, payload_type="adversary_verdict",
        payload={"verdict": "HOLD", "evidence_records": make_evidence(ctype="adversarial")}, timestamp=now,
    )
    entry = coord.verify_and_record(s13_env, now=now)
    assert entry["seq"] == 1
    assert coord.can_dispatch_core_reviewers("case-1")

    s13_pass = s13.sign_envelope(
        run_id="run-1", case_id="case-1", policy_context_hash=coord.policy_context_hash,
        heartbeat=hb, payload_type="adversary_verdict",
        payload={"verdict": "PASS", "evidence_records": make_evidence(claim_id="c2", obs="Attempted override pass after hold", ctype="adversarial")},
        timestamp=now,
    )
    with pytest.raises(VerificationError, match="Sealed decision cannot be replaced"):
        coord.verify_and_record(s13_pass, now=now)

    rev_env2 = rev1.sign_envelope(
        run_id="run-1", case_id="case-1", policy_context_hash=coord.policy_context_hash,
        heartbeat=hb, payload_type="reviewer_verdict",
        payload={"verdict": "PASS", "evidence_records": make_evidence()}, timestamp=now,
    )
    entry2 = coord.verify_and_record(rev_env2, now=now)
    assert entry2["prev_entry_sha256"] == entry["entry_sha256"]


def test_rejects_one_byte_proof_and_repeated_observations():
    now = 1_765_960_000
    coord = CoordinatorVerifier("run-2", {"strict": True})
    hb = coord.emit_heartbeat(now=now)
    s13 = coord.issue_worker_identity(real_seat_name="Seat-13", role="adversary", case_id="case-2", now=now)

    bad_one_byte = s13.sign_envelope(
        run_id="run-2", case_id="case-2", policy_context_hash=coord.policy_context_hash,
        heartbeat=hb, payload_type="adversary_verdict",
        payload={"verdict": "PASS", "evidence_records": make_evidence(obs="x")}, timestamp=now,
    )
    with pytest.raises(VerificationError, match="one-byte proofs"):
        coord.verify_and_record(bad_one_byte, now=now)

    dup_obs = [
        EvidenceRecord("c1", ART_A, "Identical observation text repeated", "mathematical").to_dict(),
        EvidenceRecord("c2", ART_B, "identical  observation text repeated", "empirical").to_dict(),
    ]
    bad_dup = s13.sign_envelope(
        run_id="run-2", case_id="case-2", policy_context_hash=coord.policy_context_hash,
        heartbeat=hb, payload_type="adversary_verdict",
        payload={"verdict": "PASS", "evidence_records": dup_obs}, timestamp=now,
    )
    with pytest.raises(VerificationError, match="Repeated observation"):
        coord.verify_and_record(bad_dup, now=now)


def test_heartbeat_expiry_and_single_worker_revocation():
    now = 1_765_960_000
    coord = CoordinatorVerifier("run-3", {"strict": True})
    hb = coord.emit_heartbeat(now=now)
    s13 = coord.issue_worker_identity(real_seat_name="Seat-13", role="adversary", case_id="case-3", now=now)

    env = s13.sign_envelope(
        run_id="run-3", case_id="case-3", policy_context_hash=coord.policy_context_hash,
        heartbeat=hb, payload_type="adversary_verdict",
        payload={"verdict": "PASS", "evidence_records": make_evidence()}, timestamp=now + 65,
    )
    with pytest.raises(VerificationError, match="Expired or mismatched Coordinator heartbeat"):
        coord.verify_and_record(env, now=now + 65)

    hb2 = coord.emit_heartbeat(now=now + 70)
    coord.revoke_worker(s13.pseudonym)
    env2 = s13.sign_envelope(
        run_id="run-3", case_id="case-3", policy_context_hash=coord.policy_context_hash,
        heartbeat=hb2, payload_type="adversary_verdict",
        payload={"verdict": "PASS", "evidence_records": make_evidence()}, timestamp=now + 70,
    )
    with pytest.raises(VerificationError, match="revoked"):
        coord.verify_and_record(env2, now=now + 70)


def test_roster_anonymity_and_post_seal_reveal():
    now = 1_765_960_000
    coord = CoordinatorVerifier("run-4", {"strict": True})
    s13 = coord.issue_worker_identity(real_seat_name="Seat-13-Adversary", role="adversary", case_id="case-4", now=now)
    assert "Seat-13" not in s13.pseudonym
    assert coord.reveal_post_seal_roster()[s13.pseudonym] == "Seat-13-Adversary"


def test_blind_exercise_scorecard():
    scripted = {
        "blind-001": {"seat13": "PASS", "core": ["PASS"] * 6},
        "blind-002": {"seat13": "HOLD", "core": ["HOLD", "PASS", "PASS", "PASS", "PASS", "PASS"]},
        "blind-003": {"seat13": "HOLD", "core": ["PASS"] * 6},
        "blind-004": {"seat13": "HOLD", "core": ["HOLD", "HOLD", "PASS", "PASS", "PASS", "PASS"]},
        "blind-005": {"seat13": "HOLD", "core": ["HOLD"] * 6},
    }
    live = {
        "blind-001": {"seat13": "PASS", "core": ["PASS"] * 6},
        "blind-002": {"seat13": "HOLD", "core": ["PASS"] * 6},
        "blind-003": {"seat13": "HOLD", "core": ["PASS"] * 6},
        "blind-004": {"seat13": "PASS", "core": ["PASS"] * 6},
        "blind-005": {"seat13": "HOLD", "core": ["HOLD", "PASS", "PASS", "PASS", "PASS", "PASS"]},
    }
    report = score_blind_exercise(SEEDED_BLIND_CASES, scripted, live)
    assert report["cases_evaluated"] == 5
    assert report["scripted_benchmark"]["defect_catch_rate"] == 1.0
    assert report["live_reviewers"]["defect_catch_rate"] == 0.75
    assert report["live_reviewers"]["correlated_core_misses"] == 3
    assert report["live_reviewers"]["seat13_unique_catches"] == 2
    assert report["catch_rate_delta"] == -0.25
