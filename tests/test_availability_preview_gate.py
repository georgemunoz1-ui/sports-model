"""Offline Gate 1/2 regressions; no live data, fitting, or forecast generation."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts.availability_preview_gate import gate_reason, require_verified_source

NOW = datetime(2026, 12, 9, 20, tzinfo=timezone.utc)
SHA = "a" * 64
REF = {"sha256": SHA, "path": "availability/evidence/" + SHA}
EVENT = {"event_id": "NBA:1", "start_time_utc": "2026-12-10T02:00:00Z"}


def hold(*, age=timedelta(minutes=1), report=REF, source_hold=None):
    return {"evaluation_utc": (NOW - age).isoformat(), "team_report": report, "source_hold": source_hold}


@pytest.mark.parametrize("input_hold, expected", [
    (None, "GATE_1_2_AVAILABILITY_MISSING"),
    ({}, "GATE_1_2_AVAILABILITY_CLOCK_INVALID"),
    (hold(report=None), "GATE_1_2_AVAILABILITY_MISSING"),
    (hold(report={"path": "../../tmp", "sha256": SHA}), "GATE_1_2_AVAILABILITY_PROVENANCE_INVALID"),
    (hold(age=timedelta(hours=24, seconds=1)), "GATE_1_2_AVAILABILITY_STALE"),
    (hold(age=-timedelta(seconds=1)), "GATE_1_2_AVAILABILITY_HOLD_FROM_FUTURE"),
    (hold(source_hold={"reason": "AVAILABILITY_STALE"}), "GATE_1_2_AVAILABILITY_SOURCE_HELD:AVAILABILITY_STALE"),
    (hold(source_hold={"reason": "AVAILABILITY_MISSING"}), "GATE_1_2_AVAILABILITY_SOURCE_HELD:AVAILABILITY_MISSING"),
])
def test_fail_closed(input_hold, expected):
    assert gate_reason(input_hold, NOW) == expected


def test_exact_24h_boundary_only_passes_preliminary_gate():
    assert gate_reason(hold(age=timedelta(hours=24)), NOW) is None


def test_primary_source_revalidated_before_any_preview(tmp_path):
    verifier = Mock(return_value=({"home_out": 1}, [{"team_id": "1", "observed": NOW.isoformat()}]))
    assert require_verified_source("nba", EVENT, hold(), NOW, tmp_path, verifier=verifier)
    args, _ = verifier.call_args
    assert args[0] == tmp_path
    assert args[1] == {"league": "nba", "event": EVENT, "team_report": REF}
    assert args[2] == NOW.isoformat()


@pytest.mark.parametrize("failure", ["AVAILABILITY_STALE", "AVAILABILITY_MISSING", "AVAILABILITY_TEAM_IDENTITY"])
def test_primary_source_failure_is_hard_gate(tmp_path, failure):
    verifier = Mock(side_effect=ValueError(failure))
    with pytest.raises(ValueError, match="GATE_1_2_AVAILABILITY_SOURCE_UNVERIFIED:ValueError:" + failure):
        require_verified_source("nba", EVENT, hold(), NOW, tmp_path, verifier=verifier)
    assert verifier.call_count == 1


def test_missing_status_observations_are_hard_gate(tmp_path):
    with pytest.raises(ValueError, match="GATE_1_2_AVAILABILITY_MISSING_VERIFIED_OBSERVATIONS"):
        require_verified_source("nba", EVENT, hold(), NOW, tmp_path, verifier=lambda *a: ({}, []))


def test_source_is_never_touched_for_missing_or_stale_preflight(tmp_path):
    verifier = Mock()
    for input_hold in (None, hold(age=timedelta(hours=24, seconds=1)), hold(report=None), hold(source_hold={"reason":"AVAILABILITY_STALE"})):
        with pytest.raises(ValueError, match="GATE_1_2"):
            require_verified_source("nhl", EVENT, input_hold, NOW, tmp_path, verifier=verifier)
    verifier.assert_not_called()


def test_rejects_naive_or_malformed_clocks():
    assert gate_reason({**hold(), "evaluation_utc": "2026-12-09T20:00:00"}, NOW) == "GATE_1_2_AVAILABILITY_CLOCK_INVALID"
    assert gate_reason({**hold(), "evaluation_utc": "not-a-clock"}, NOW) == "GATE_1_2_AVAILABILITY_CLOCK_INVALID"
