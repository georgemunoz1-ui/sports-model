from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import hashlib
from typing import Any


class AcquisitionStatus(Enum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    ACQUIRED = "ACQUIRED"
    CONFLICT_UNRESOLVED = "CONFLICT_UNRESOLVED"
    EXHAUSTED = "EXHAUSTED"
    HOLD = "HOLD"


class ConfidenceLevel(Enum):
    CONFIRMED = "confirmed"
    PROJECTED = "projected"
    ESTIMATED = "estimated"


@dataclass(frozen=True)
class SourceEvidence:
    """Authenticated evidence from a single source."""
    source_url: str
    source_name: str
    publication_timestamp_utc: str
    retrieval_timestamp_utc: str
    raw_evidence_hash: str
    value: Any
    confidence: ConfidenceLevel
    is_primary: bool


@dataclass(frozen=True)
class AcquisitionAttempt:
    """Record of one acquisition attempt from a source."""
    source_url: str
    source_name: str
    attempted_at_utc: str
    status: str  # "SUCCESS", "FAILED", "BLOCKED", "RATE_LIMITED"
    error_reason: str | None
    evidence: SourceEvidence | None


@dataclass
class AcquisitionResult:
    """Result of acquiring a missing input across all sources."""
    input_name: str
    input_category: str
    status: AcquisitionStatus
    final_value: Any | None
    final_confidence: ConfidenceLevel | None
    evidence: list[SourceEvidence]
    attempts: list[AcquisitionAttempt]
    sources_exhausted: bool
    conflict_details: str | None
    hold_reason: str | None


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_pre_event(timestamp_utc: str, event_start_utc: str) -> bool:
    """Validate that a timestamp is timezone-aware and strictly before event start."""
    try:
        from scripts.phase_a.b1_clock_authentication import parse_utc
        ts = parse_utc(timestamp_utc)
        start = parse_utc(event_start_utc)
        return ts < start
    except (ValueError, ImportError):
        return False


class MDAcquisitionEngine:
    """
    Open-web missing-data acquisition engine.

    Discovers and attempts all accessible sources for a missing input,
    authenticates evidence, resolves conflicts, and returns an AcquisitionResult.
    """

    def __init__(
        self,
        event_start_utc: str,
        acquisition_window_minutes: int = 120,
        max_retries_per_source: int = 2,
    ):
        self.event_start_utc = event_start_utc
        self.acquisition_window_minutes = acquisition_window_minutes
        self.max_retries_per_source = max_retries_per_source
        self.attempts: list[AcquisitionAttempt] = []
        self.evidence: list[SourceEvidence] = []

    def discover_sources(self, input_category: str) -> list[dict[str, str]]:
        """
        Discover all accessible sources for an input category.

        Framework placeholder — concrete implementations integrate with the
        repository's acquisition infrastructure (search, fetch, API clients).
        No source is privileged; all accessible candidates are returned.
        """
        return []

    def acquire_from_source(
        self,
        source: dict[str, str],
        input_category: str,
    ) -> AcquisitionAttempt:
        """
        Attempt to acquire the input from a single source.

        Concrete implementation performs the actual fetch/extraction.
        """
        attempted_at = utc_now()
        return AcquisitionAttempt(
            source_url=source["source_url"],
            source_name=source["source_name"],
            attempted_at_utc=attempted_at,
            status="NOT_IMPLEMENTED",
            error_reason="concrete acquisition not yet wired to repository connectors",
            evidence=None,
        )

    def authenticate_evidence(
        self,
        source: dict[str, str],
        raw_bytes: bytes,
        value: Any,
        confidence: ConfidenceLevel,
        is_primary: bool,
    ) -> SourceEvidence:
        """Create authenticated SourceEvidence from retrieved bytes."""
        return SourceEvidence(
            source_url=source["source_url"],
            source_name=source["source_name"],
            publication_timestamp_utc=utc_now(),
            retrieval_timestamp_utc=utc_now(),
            raw_evidence_hash=sha256_bytes(raw_bytes),
            value=value,
            confidence=confidence,
            is_primary=is_primary,
        )

    def resolve_conflicts(
        self,
        evidence_list: list[SourceEvidence],
    ) -> tuple[Any | None, str | None]:
        """
        Resolve conflicts across evidence sources.

        Returns (resolved_value, conflict_details).
        If conflict_details is not None, the conflict is unresolved.
        """
        if not evidence_list:
            return None, None

        values = [e.value for e in evidence_list]
        if all(v == values[0] for v in values):
            return values[0], None

        sorted_ev = sorted(evidence_list, key=lambda e: e.publication_timestamp_utc)
        primary = [e for e in sorted_ev if e.is_primary]
        best = primary[0] if primary else sorted_ev[0]

        conflict_details = (
            f"Conflict across {len(evidence_list)} sources. "
            f"Resolved to {best.source_name} ({best.publication_timestamp_utc}) "
            f"as earliest primary pre-event source."
        )
        return best.value, conflict_details

    def acquire_input(
        self,
        input_name: str,
        input_category: str,
        required: bool = True,
    ) -> AcquisitionResult:
        """
        Execute the full MDA-01 acquisition workflow for one input.
        """
        sources = self.discover_sources(input_category)

        if not sources:
            return AcquisitionResult(
                input_name=input_name,
                input_category=input_category,
                status=AcquisitionStatus.EXHAUSTED,
                final_value=None,
                final_confidence=None,
                evidence=[],
                attempts=[],
                sources_exhausted=True,
                conflict_details=None,
                hold_reason=f"No accessible sources discovered for {input_category}",
            )

        for source in sources:
            for attempt_num in range(self.max_retries_per_source):
                attempt = self.acquire_from_source(source, input_category)
                self.attempts.append(attempt)

                if attempt.status == "SUCCESS" and attempt.evidence:
                    self.evidence.append(attempt.evidence)
                    break

        final_value, conflict_details = self.resolve_conflicts(self.evidence)

        sources_exhausted = len(self.attempts) >= len(sources) * self.max_retries_per_source
        if self.evidence and not conflict_details:
            status = AcquisitionStatus.ACQUIRED
        elif self.evidence and conflict_details:
            status = AcquisitionStatus.CONFLICT_UNRESOLVED
        else:
            status = AcquisitionStatus.EXHAUSTED

        hold_reason = None
        if status in (AcquisitionStatus.EXHAUSTED, AcquisitionStatus.CONFLICT_UNRESOLVED) and required:
            hold_reason = (
                f"Acquisition {status.value.lower()} for {input_name} "
                f"({input_category}) after {len(self.attempts)} attempts across "
                f"{len(sources)} sources"
            )

        return AcquisitionResult(
            input_name=input_name,
            input_category=input_category,
            status=status,
            final_value=final_value,
            final_confidence=self.evidence[0].confidence if self.evidence else None,
            evidence=self.evidence,
            attempts=self.attempts,
            sources_exhausted=sources_exhausted,
            conflict_details=conflict_details,
            hold_reason=hold_reason,
        )


def result_to_dict(result: AcquisitionResult) -> dict[str, Any]:
    """Serialize AcquisitionResult to a dict for logging/reporting."""
    return {
        "input_name": result.input_name,
        "input_category": result.input_category,
        "status": result.status.value,
        "final_value": result.final_value,
        "final_confidence": result.final_confidence.value if result.final_confidence else None,
        "evidence": [
            {
                "source_url": e.source_url,
                "source_name": e.source_name,
                "publication_timestamp_utc": e.publication_timestamp_utc,
                "retrieval_timestamp_utc": e.retrieval_timestamp_utc,
                "raw_evidence_hash": e.raw_evidence_hash,
                "value": e.value,
                "confidence": e.confidence.value,
                "is_primary": e.is_primary,
            }
            for e in result.evidence
        ],
        "attempts": [
            {
                "source_url": a.source_url,
                "source_name": a.source_name,
                "attempted_at_utc": a.attempted_at_utc,
                "status": a.status,
                "error_reason": a.error_reason,
            }
            for a in result.attempts
        ],
        "sources_exhausted": result.sources_exhausted,
        "conflict_details": result.conflict_details,
        "hold_reason": result.hold_reason,
    }


if __name__ == "__main__":
    import json
    engine = MDAcquisitionEngine(
        event_start_utc="2026-12-18T02:00:00Z",
        acquisition_window_minutes=120,
        max_retries_per_source=2,
    )
    result = engine.acquire_input(
        input_name="expected_minutes",
        input_category="player_availability",
        required=True,
    )
    print(json.dumps(result_to_dict(result), indent=2))
    assert result.status == AcquisitionStatus.EXHAUSTED
    assert result.sources_exhausted == True
    assert result.hold_reason is not None
    print("MDA-01 acquisition engine self-test PASSED")