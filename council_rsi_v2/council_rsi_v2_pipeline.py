from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from council_behavioral_monitor import (
    AggregateBehavioralMonitor,
    BehavioralBaseline,
    SeatEvent,
)
from council_rsi_v2_standards import CoordinatorVerifier


class CouncilRSIPipeline:
    def __init__(
        self,
        *,
        run_id: str,
        policy_rules: Dict[str, Any],
        state_dir: str = "./rsi_state",
        baseline: Optional[BehavioralBaseline] = None,
    ) -> None:
        self.run_id = run_id
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.audit_log_path = self.state_dir / "rsi_audit.jsonl"
        self.telemetry_log_path = self.state_dir / "behavioral_events.jsonl"

        self.coordinator = CoordinatorVerifier(run_id=run_id, policy_rules=policy_rules)
        self.monitor = AggregateBehavioralMonitor(baseline=baseline or BehavioralBaseline())
        self._events: List[SeatEvent] = []
        self._case_verdicts: Dict[str, Dict[str, Any]] = {}

    def _append_jsonl(self, path: Path, record: Dict[str, Any]) -> None:
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, sort_keys=True) + "\n")

    def record_signed_submission(
        self,
        *,
        envelope: Dict[str, Any],
        latency_sec: float,
        tokens_used: int,
        now: Optional[int] = None,
    ) -> Dict[str, Any]:
        ts = int(time.time()) if now is None else now
        entry = self.coordinator.verify_and_record(envelope, now=ts)
        self._append_jsonl(self.audit_log_path, entry)

        role = entry["role"]
        case_id = entry["case_id"]
        pseudonym = entry["pseudonym"]
        payload = envelope["payload"]

        if role in {"adversary", "reviewer"}:
            records = payload.get("evidence_records", [])
            ev_bytes = sum(len(str(r.get("observation", "")).encode("utf-8")) for r in records)
            verdict = str(payload["verdict"]).upper()

            event = SeatEvent(
                run_id=self.run_id,
                case_id=case_id,
                seat_id=pseudonym,
                role=role,
                verdict=verdict,
                evidence_count=len(records),
                evidence_bytes=ev_bytes,
                latency_sec=latency_sec,
                tokens_used=tokens_used,
                timestamp=ts,
            )
            self._events.append(event)
            self._append_jsonl(self.telemetry_log_path, event.__dict__)

            cv = self._case_verdicts.setdefault(case_id, {"seat13": None, "core": []})
            if role == "adversary":
                cv["seat13"] = verdict
            else:
                cv["core"].append(verdict)

        return entry

    def finalize_run(self, *, min_core_reviewers: int = 6) -> Dict[str, Any]:
        anomaly_report = self.monitor.evaluate(self._events)
        case_decisions: Dict[str, str] = {}

        for case_id, cv in self._case_verdicts.items():
            s13 = cv["seat13"]
            core = cv["core"]
            if s13 != "PASS" or len(core) < min_core_reviewers or any(v != "PASS" for v in core):
                case_decisions[case_id] = "HOLD"
            elif anomaly_report["status"] == "CRITICAL_HOLD":
                case_decisions[case_id] = "HOLD_BY_MONITOR"
            else:
                case_decisions[case_id] = "ELIGIBLE_FOR_SHADOW_EVAL"

        quarantined = []
        for alert in anomaly_report["alerts"]:
            if alert["recommended_action"] == "QUARANTINE_SEAT":
                self.coordinator.revoke_worker(alert["scope"])
                quarantined.append(alert["scope"])

        summary = {
            "run_id": self.run_id,
            "production_weights_frozen": True,
            "monitor_status": anomaly_report["status"],
            "monitor_report_sha256": anomaly_report["report_sha256"],
            "quarantined_seats": quarantined,
            "case_decisions": case_decisions,
            "audit_entries": len(self.coordinator.audit_ledger),
            "post_seal_roster": self.coordinator.reveal_post_seal_roster(),
            "alerts": anomaly_report["alerts"],
        }
        self._append_jsonl(self.state_dir / "run_summaries.jsonl", summary)
        return summary
