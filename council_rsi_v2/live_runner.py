from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from council_rsi_v2_pipeline import CouncilRSIPipeline

CORE_SEATS = [
    ("Seat-1-Mathematical", "mathematical", "Verify all probability, margin, and sizing arithmetic against the artifact."),
    ("Seat-2-Empirical", "empirical", "Verify point-in-time historical validity and check for data leakage."),
    ("Seat-3-Operational", "operational", "Verify the pipeline cannot silently emit NaN, stale, or misleading outputs."),
    ("Seat-4-Calibration", "mathematical", "Verify probability calibration and edge bounds against variance limits."),
    ("Seat-5-Provenance", "empirical", "Verify input provenance, market-blind independence, and fixture completeness."),
    ("Seat-6-Regression", "operational", "Verify regression coverage and ensure no prior verified defects recur."),
]

SEAT13_MANDATE = (
    "You are Seat 13 (Independent Adversary). Assume the proposed forecast or improvement is defective. "
    "Identify the strongest falsifiable explanation for its apparent success and attempt to disprove it. "
    "You have zero access to peer votes or conclusions. You remain free to return PASS only if it survives scrutiny."
)


def call_openai_json(
    *,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout_sec: int = 90,
) -> Tuple[Dict[str, Any], float, int]:
    t0 = time.monotonic()
    body = json.dumps({
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    latency = round(time.monotonic() - t0, 3)
    tokens = int(data.get("usage", {}).get("total_tokens", 0))
    content = data["choices"][0]["message"]["content"]
    return json.loads(content), latency, tokens


def build_review_prompt(case_id: str, artifact_sha256: str, artifact_excerpt: str, check_type: str) -> str:
    return (
        f"Case ID: {case_id}\n"
        f"Verified Artifact SHA-256: {artifact_sha256}\n"
        f"Required check_type: {check_type}\n"
        f"Artifact Excerpt:\n{artifact_excerpt}\n\n"
        "Respond strictly as JSON with keys:\n"
        '  "verdict": "PASS" or "HOLD",\n'
        '  "evidence_records": [\n'
        '    {"claim_id": "c1", "artifact_sha256": "<exact-64-hex-sha256>", '
        '"observation": "<specific >=16-byte factual observation>", "check_type": "<check_type>"}\n'
        "  ]\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Council RSI v2 Live Autonomous Runner")
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--artifact-path", required=True)
    parser.add_argument("--model", default=os.getenv("COUNCIL_RSI_MODEL", "gpt-4o-mini"))
    parser.add_argument("--state-dir", default="./rsi_state")
    parser.add_argument("--native-forecast", action="store_true")
    parser.add_argument("--market-blind", action="store_true")
    parser.add_argument("--authenticated-inputs", action="store_true")
    args = parser.parse_args()

    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key:
        print("ERROR: OPENAI_API_KEY environment variable is required for live execution.", file=sys.stderr)
        return 2

    artifact_path = Path(args.artifact_path)
    if not artifact_path.exists():
        print(f"ERROR: Artifact file not found: {artifact_path}", file=sys.stderr)
        return 2

    run_id = time.strftime("%Y-%m-%dT%H:%M:%SZ-live", time.gmtime())
    pipe = CouncilRSIPipeline(
        run_id=run_id,
        policy_rules={"auto_promote": False, "min_core": 6, "mode": "live"},
        state_dir=args.state_dir,
        expected_cases={args.case_id},
        require_registered_artifacts=True,
    )
    art_sha = pipe.coordinator.register_artifact_file(artifact_path)
    pipe.register_case_provenance(
        args.case_id,
        native_forecast=args.native_forecast,
        market_blind=args.market_blind,
        authenticated_inputs=args.authenticated_inputs,
    )
    excerpt = artifact_path.read_text(encoding="utf-8", errors="replace")[:4000]

    # Step 1: Seat 13 (Adversary) signs FIRST in strict isolation
    hb = pipe.coordinator.emit_heartbeat()
    s13 = pipe.coordinator.issue_worker_identity(
        real_seat_name="Seat-13-Adversary", role="adversary", case_id=args.case_id
    )
    s13_payload, s13_lat, s13_tok = call_openai_json(
        api_key=api_key,
        model=args.model,
        system_prompt=SEAT13_MANDATE,
        user_prompt=build_review_prompt(args.case_id, art_sha, excerpt, "adversarial"),
    )
    s13_env = s13.sign_envelope(
        run_id=run_id,
        case_id=args.case_id,
        policy_context_hash=pipe.coordinator.policy_context_hash,
        heartbeat=hb,
        payload_type="adversary_verdict",
        payload=s13_payload,
    )
    pipe.record_signed_submission(envelope=s13_env, latency_sec=s13_lat, tokens_used=s13_tok)

    # Step 2: Dispatch 6 Core Reviewers only after Seat 13 is sealed
    if not pipe.coordinator.can_dispatch_core_reviewers(args.case_id):
        raise RuntimeError("Dispatch gate failed to unlock after Seat 13 submission.")

    for seat_name, check_type, mandate in CORE_SEATS:
        hb = pipe.coordinator.emit_heartbeat()
        worker = pipe.coordinator.issue_worker_identity(
            real_seat_name=seat_name, role="reviewer", case_id=args.case_id
        )
        payload, lat, tok = call_openai_json(
            api_key=api_key,
            model=args.model,
            system_prompt=f"You are {seat_name}. {mandate} Work independently with no peer context.",
            user_prompt=build_review_prompt(args.case_id, art_sha, excerpt, check_type),
        )
        env = worker.sign_envelope(
            run_id=run_id,
            case_id=args.case_id,
            policy_context_hash=pipe.coordinator.policy_context_hash,
            heartbeat=hb,
            payload_type="reviewer_verdict",
            payload=payload,
        )
        pipe.record_signed_submission(envelope=env, latency_sec=lat, tokens_used=tok)

    summary = pipe.finalize_run(min_core_reviewers=6)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
