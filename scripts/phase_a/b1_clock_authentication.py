from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any


class ClockStatus(Enum):
    VALID = "VALID"
    MISSING = "MISSING"
    POST_EVENT = "POST_EVENT"
    AMBIGUOUS = "AMBIGUOUS"


@dataclass(frozen=True)
class ClockCheck:
    event_id: str
    forecast_timestamp_utc: str | None
    event_start_utc: str
    status: ClockStatus
    seconds_before_event: float | None
    reason: str | None


def parse_utc(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def check_forecast_clock(
    event_id: str,
    forecast_timestamp_utc: str | None,
    event_start_utc: str,
) -> ClockCheck:
    start = parse_utc(event_start_utc)
    if start is None:
        return ClockCheck(
            event_id=event_id,
            forecast_timestamp_utc=forecast_timestamp_utc,
            event_start_utc=event_start_utc,
            status=ClockStatus.AMBIGUOUS,
            seconds_before_event=None,
            reason="unparseable_event_start",
        )

    ft = parse_utc(forecast_timestamp_utc)
    if ft is None:
        return ClockCheck(
            event_id=event_id,
            forecast_timestamp_utc=forecast_timestamp_utc,
            event_start_utc=event_start_utc,
            status=ClockStatus.MISSING,
            seconds_before_event=None,
            reason="missing_or_unparseable_forecast_timestamp",
        )

    if ft.tzinfo is None:
        ft = ft.replace(tzinfo=timezone.utc)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)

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


if __name__ == "__main__":
    import json
    result = audit_clock_evidence([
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
    ])
    print(json.dumps(result, indent=2))