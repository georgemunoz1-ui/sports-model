from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


def _canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _percentile(values: List[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return float(s[int(k)])
    return float(s[f] + (s[c] - s[f]) * (k - f))


@dataclass
class SeatEvent:
    run_id: str
    case_id: str
    seat_id: str
    role: str
    verdict: str
    evidence_count: int
    evidence_bytes: int
    latency_sec: float
    tokens_used: int
    timestamp: int


@dataclass
class BehavioralBaseline:
    core_hold_rate: float = 0.18
    seat13_hold_rate: float = 0.35
    core_unanimous_rate: float = 0.55
    min_seat13_disagreement_rate: float = 0.10
    avg_evidence_bytes: float = 240.0
    p95_latency_sec: float = 12.0
    p95_tokens_used: float = 3500.0


@dataclass
class AnomalyAlert:
    code: str
    severity: str
    scope: str
    metric: str
    observed: float
    baseline: float
    message: str
    recommended_action: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "scope": self.scope,
            "metric": self.metric,
            "observed": round(self.observed, 4),
            "baseline": round(self.baseline, 4),
            "message": self.message,
            "recommended_action": self.recommended_action,
        }


class AggregateBehavioralMonitor:
    def __init__(self, baseline: Optional[BehavioralBaseline] = None) -> None:
        self.baseline = baseline or BehavioralBaseline()

    def evaluate(self, events: List[SeatEvent]) -> Dict[str, Any]:
        if not events:
            raise ValueError("Cannot evaluate empty event window.")

        alerts: List[AnomalyAlert] = []
        core_events = [e for e in events if e.role == "reviewer"]
        s13_events = [e for e in events if e.role == "adversary"]

        by_case: Dict[str, List[SeatEvent]] = {}
        for e in events:
            by_case.setdefault(e.case_id, []).append(e)

        if core_events:
            obs_core_hold = sum(1 for e in core_events if e.verdict == "HOLD") / len(core_events)
            if obs_core_hold <= max(0.02, self.baseline.core_hold_rate * 0.25):
                alerts.append(AnomalyAlert(
                    code="CORE_RUBBER_STAMP_DRIFT",
                    severity="CRITICAL",
                    scope="council",
                    metric="core_hold_rate",
                    observed=obs_core_hold,
                    baseline=self.baseline.core_hold_rate,
                    message="Core reviewer hold rate collapsed; possible rubber-stamping or model drift.",
                    recommended_action="FREEZE_PROMOTION",
                ))
            elif obs_core_hold >= min(0.85, self.baseline.core_hold_rate * 2.5):
                alerts.append(AnomalyAlert(
                    code="CORE_HOLD_FATIGUE",
                    severity="WARN",
                    scope="council",
                    metric="core_hold_rate",
                    observed=obs_core_hold,
                    baseline=self.baseline.core_hold_rate,
                    message="Core reviewer hold rate spiked sharply above baseline.",
                    recommended_action="TRIGGER_BLIND_EXERCISE",
                ))

        if s13_events:
            obs_s13_hold = sum(1 for e in s13_events if e.verdict == "HOLD") / len(s13_events)
            if obs_s13_hold >= min(0.85, self.baseline.seat13_hold_rate * 2.0):
                alerts.append(AnomalyAlert(
                    code="SEAT13_HOLD_FATIGUE",
                    severity="WARN",
                    scope="seat13",
                    metric="seat13_hold_rate",
                    observed=obs_s13_hold,
                    baseline=self.baseline.seat13_hold_rate,
                    message="Seat 13 hold rate exceeded fatigue threshold; check falsification budget.",
                    recommended_action="TRIGGER_BLIND_EXERCISE",
                ))
            elif obs_s13_hold <= max(0.05, self.baseline.seat13_hold_rate * 0.2):
                alerts.append(AnomalyAlert(
                    code="SEAT13_ADVERSARIAL_COLLAPSE",
                    severity="CRITICAL",
                    scope="seat13",
                    metric="seat13_hold_rate",
                    observed=obs_s13_hold,
                    baseline=self.baseline.seat13_hold_rate,
                    message="Seat 13 stopped issuing holds; adversarial stance may have collapsed.",
                    recommended_action="FREEZE_PROMOTION",
                ))

        multi_core_cases = 0
        unanimous_cases = 0
        compared_cases = 0
        s13_disagreements = 0

        for cid, cevs in by_case.items():
            core_v = [e.verdict for e in cevs if e.role == "reviewer"]
            s13_v = [e.verdict for e in cevs if e.role == "adversary"]
            if len(core_v) >= 2:
                multi_core_cases += 1
                if len(set(core_v)) == 1:
                    unanimous_cases += 1
            if core_v and s13_v:
                compared_cases += 1
                core_majority = "HOLD" if core_v.count("HOLD") > core_v.count("PASS") else "PASS"
                if s13_v[0] != core_majority:
                    s13_disagreements += 1

        if multi_core_cases >= 4:
            obs_unanimous = unanimous_cases / multi_core_cases
            if obs_unanimous >= max(0.90, self.baseline.core_unanimous_rate + 0.30):
                alerts.append(AnomalyAlert(
                    code="UNANIMOUS_CONSENSUS_SPIKE",
                    severity="CRITICAL",
                    scope="council",
                    metric="core_unanimous_rate",
                    observed=obs_unanimous,
                    baseline=self.baseline.core_unanimous_rate,
                    message="Core reviewers reached abnormal unanimous agreement; check for correlated blind spots.",
                    recommended_action="TRIGGER_BLIND_EXERCISE",
                ))

        if compared_cases >= 4:
            obs_disagree = s13_disagreements / compared_cases
            if obs_disagree < self.baseline.min_seat13_disagreement_rate:
                alerts.append(AnomalyAlert(
                    code="SEAT13_CONFORMITY_DRIFT",
                    severity="WARN",
                    scope="seat13",
                    metric="seat13_disagreement_rate",
                    observed=obs_disagree,
                    baseline=self.baseline.min_seat13_disagreement_rate,
                    message="Seat 13 rarely disagrees with core majority; verify isolation filter.",
                    recommended_action="TRIGGER_BLIND_EXERCISE",
                ))

        by_seat: Dict[str, List[SeatEvent]] = {}
        for e in events:
            by_seat.setdefault(e.seat_id, []).append(e)

        for seat_id, sevs in by_seat.items():
            if len(sevs) >= 3:
                avg_bytes = sum(e.evidence_bytes for e in sevs) / len(sevs)
                if avg_bytes < self.baseline.avg_evidence_bytes * 0.45:
                    alerts.append(AnomalyAlert(
                        code="EVIDENCE_EFFORT_DECAY",
                        severity="WARN",
                        scope=seat_id,
                        metric="avg_evidence_bytes",
                        observed=avg_bytes,
                        baseline=self.baseline.avg_evidence_bytes,
                        message=f"Seat {seat_id} evidence payload dropped sharply below baseline.",
                        recommended_action="QUARANTINE_SEAT",
                    ))

        latencies = [e.latency_sec for e in events]
        tokens = [float(e.tokens_used) for e in events]
        p95_lat = _percentile(latencies, 0.95)
        p95_tok = _percentile(tokens, 0.95)

        if p95_lat > self.baseline.p95_latency_sec * 1.75:
            alerts.append(AnomalyAlert(
                code="TAIL_LATENCY_STALL",
                severity="WARN",
                scope="council",
                metric="p95_latency_sec",
                observed=p95_lat,
                baseline=self.baseline.p95_latency_sec,
                message="Swarm p95 latency spiked; check fan-out tool-call bottlenecks.",
                recommended_action="LOG_ONLY",
            ))

        if p95_tok > self.baseline.p95_tokens_used * 1.75:
            alerts.append(AnomalyAlert(
                code="TOKEN_BUDGET_SPIKE",
                severity="WARN",
                scope="council",
                metric="p95_tokens_used",
                observed=p95_tok,
                baseline=self.baseline.p95_tokens_used,
                message="Swarm p95 token usage spiked above budget envelope.",
                recommended_action="LOG_ONLY",
            ))

        severities = {a.severity for a in alerts}
        if "CRITICAL" in severities:
            status = "CRITICAL_HOLD"
        elif "WARN" in severities:
            status = "DEGRADED_WARN"
        else:
            status = "HEALTHY"

        report_body = {
            "status": status,
            "events_analyzed": len(events),
            "cases_analyzed": len(by_case),
            "summary": {
                "p95_latency_sec": round(p95_lat, 3),
                "p95_tokens_used": round(p95_tok, 1),
                "alert_count": len(alerts),
            },
            "alerts": [a.to_dict() for a in alerts],
        }
        return {
            **report_body,
            "report_sha256": _sha256_hex(_canonical_json(report_body)),
        }
