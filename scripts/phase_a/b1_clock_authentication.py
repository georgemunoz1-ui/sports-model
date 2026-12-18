from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
import json
from typing import Any


class ClockStatus(Enum):
    VALID = "VALID"
    MISSING = "MISSING"
    POST_EVENT = "POST_EVENT"
    AMBIGUOUS = "AMBIGUOUS"
    NAIVE_TIMESTAMP = "NAIVE_TIMESTAMP"


@dataclass(frozen=True)
class ClockCheck:
    event_id: str
    forecast_timestamp_utc: str | None
    event_start_utc: str
    status: ClockStatus
    seconds_before_event: float | None
    reason: str | None


def parse_utc(value: Any) -> datetime:
    if not isinstance(value, str) or not value:
        raise ValueError("TIMESTAMP_REQUIRED")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError) as exc:
        raise ValueError("TIMESTAMP_UNPARSEABLE") from exc
    if stamp.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return stamp.astimezone(timezone.utc)


def check_forecast_clock(
    event_id: str,
    forecast_timestamp_utc: str | None,
    event_start_utc: str,
) -> ClockCheck:
    try:
        start = parse_utc(event_start_utc)
    except ValueError:
        return ClockCheck(
            event_id=event_id,
            forecast_timestamp_utc=forecast_timestamp_utc,
            event_start_utc=event_start_utc,
            status=ClockStatus.AMBIGUOUS,
            seconds_before_event=None,
            reason="unparseable_event_start",
        )

    if forecast_timestamp_utc is None or not isinstance(forecast_timestamp_utc, str) or not forecast_timestamp_utc:
        return ClockCheck(
            event_id=event_id,
            forecast_timestamp_utc=forecast_timestamp_utc,
            event_start_utc=event_start_utc,
            status=ClockStatus.MISSING,
            seconds_before_event=None,
            reason="missing_or_unparseable_forecast_timestamp",
        )

    try:
        ft = parse_utc(forecast_timestamp_utc)
    except ValueError as exc:
        if "TIMEZONE_REQUIRED" in str(exc):
            return ClockCheck(
                event_id=event_id,
                forecast_timestamp_utc=forecast_timestamp_utc,
                event_start_utc=event_start_utc,
                status=ClockStatus.NAIVE_TIMESTAMP,
                seconds_before_event=None,
                reason="timezone_naive_forecast_timestamp",
            )
        return ClockCheck(
            event_id=event_id,
            forecast_timestamp_utc=forecast_timestamp_utc,
            event_start_utc=event_start_utc,
            status=ClockStatus.MISSING,
            seconds_before_event=None,
            reason="unparseable_forecast_timestamp",
        )

    delta = (start - ft).total_seconds()
    if delta <= 0:
        return ClockCheck(
            event_id=event_id,
            forecast_timestamp_utc=forecast_timestamp_utc,
            event_start_utc=event_start_utc,
            status=ClockStatus.POST_EVENT,
            seconds_before_event=delta,
            reason="forecast_at_or_after_event_start",
        )

    return ClockCheck(
        event_id=event_id,
        forecast_timestamp_utc=forecast_timestamp_utc,
        event_start_utc=event_start_utc,
        status=ClockStatus.VALID,
        seconds_before_event=delta,
        reason=None,
    )


def audit_clock_evidence(forecasts: list[dict[str, Any]]) -> dict[str, Any]:
    if not forecasts:
        return {
            "total_forecasts": 0,
            "valid": 0,
            "violations": [],
            "all_valid": False,
            "reason": "empty_forecast_population",
            "checks": [],
        }

    checks = []
    violations = []
    for f in forecasts:
        c = check_forecast_clock(
            event_id=f["event_id"],
            forecast_timestamp_utc=f.get("forecast_timestamp_utc"),
            event_start_utc=f["event_start_utc"],
        )
        checks.append(c)
        if c.status != ClockStatus.VALID:
            violations.append({
                "event_id": c.event_id,
                "status": c.status.value,
                "reason": c.reason,
                "forecast_timestamp_utc": c.forecast_timestamp_utc,
                "event_start_utc": c.event_start_utc,
            })

    return {
        "total_forecasts": len(checks),
        "valid": sum(1 for c in checks if c.status == ClockStatus.VALID),
        "violations": violations,
        "all_valid": len(violations) == 0,
        "checks": [
            {
                "event_id": c.event_id,
                "status": c.status.value,
                "seconds_before_event": c.seconds_before_event,
                "reason": c.reason,
            }
            for c in checks
        ],
    }


def validate_complete_chronology(
    publication_utc: str | None,
    acquisition_utc: str | None,
    cutoff_utc: str | None,
    execution_start_utc: str | None,
    execution_end_utc: str | None,
    issuance_utc: str | None,
    event_start_utc: str,
) -> dict[str, Any]:
    clocks = {
        "source_publication": publication_utc,
        "source_acquisition": acquisition_utc,
        "input_cutoff": cutoff_utc,
        "model_execution_start": execution_start_utc,
        "model_execution_end": execution_end_utc,
        "forecast_issuance": issuance_utc,
        "event_start": event_start_utc,
    }

    parsed = {}
    for name, value in clocks.items():
        if value is None or not isinstance(value, str) or not value:
            return {
                "valid": False,
                "reason": f"missing_clock:{name}",
                "clock": name,
            }
        try:
            parsed[name] = parse_utc(value)
        except ValueError:
            return {
                "valid": False,
                "reason": f"unparseable_clock:{name}",
                "clock": name,
            }

    order = [
        ("source_publication", "source_acquisition"),
        ("source_acquisition", "input_cutoff"),
        ("input_cutoff", "model_execution_start"),
        ("model_execution_start", "model_execution_end"),
        ("model_execution_end", "forecast_issuance"),
        ("forecast_issuance", "event_start"),
    ]

    for earlier, later in order:
        if parsed[earlier] > parsed[later]:
            return {
                "valid": False,
                "reason": f"chronology_violation:{earlier}_after_{later}",
                "earlier": earlier,
                "later": later,
            }

    if parsed["forecast_issuance"] >= parsed["event_start"]:
        return {
            "valid": False,
            "reason": "forecast_not_strictly_before_event",
        }

    return {"valid": True, "reason": None}


if __name__ == "__main__":
    print(json.dumps(audit_clock_evidence([
        {
            "event_id": "CBB:12345",
            "forecast_timestamp_utc": "2026-12-18T00:00:00Z",
            "event_start_utc": "2026-12-18T02:00:00Z",
        },
        {
            "event_id": "CBB:12346",
            "forecast_timestamp_utc": None,
            "event_start_utc": "2026-12-18T02:00:00Z",
        },
        {
            "event_id": "CBB:12347",
            "forecast_timestamp_utc": "2026-12-18T03:00:00Z",
            "event_start_utc": "2026-12-18T02:00:00Z",
        },
        {
            "event_id": "CBB:12348",
            "forecast_timestamp_utc": "2026-12-18T01:00:00-05:00",
            "event_start_utc": "2026-12-18T02:00:00Z",
        },
    ]), indent=2))

    print(json.dumps(audit_clock_evidence([]), indent=2))

    print(json.dumps(validate_complete_chronology(
        "2026-12-17T20:00:00Z",
        "2026-12-17T21:00:00Z",
        "2026-12-17T23:00:00Z",
        "2026-12-18T00:00:00Z",
        "2026-12-18T00:30:00Z",
        "2026-12-18T01:00:00Z",
        "2026-12-18T02:00:00Z",
    ), indent=2))