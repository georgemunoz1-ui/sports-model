"""Import-light hard-refusal checks against the source admission function.

This test extracts the unchanged Python function definition without importing
forecast/model modules or running numerical inference.
"""
import ast
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from scripts.availability_preview_gate import gate_reason

SOURCE = Path(__file__).resolve().parents[1] / "scripts/availability_fallback_preview.py"
CUTOFF = datetime(2026, 12, 9, 20, tzinfo=timezone.utc)
START = "2026-12-10T00:00:00Z"
E = dict(event_id="NHL:1", home_id="1", away_id="2", home_team="H", away_team="A", start_time_utc=START)
F = {**E, "reason": None}
REF = {"path": "availability/evidence/" + "a" * 64, "sha256": "a" * 64}


def admission():
    source = SOURCE.read_text()
    body = source[source.index("def admission("):source.index("\ndef quantiles(")]
    module = ast.parse(body)
    env = {"gate_reason": gate_reason,
           "daily": SimpleNamespace(instant=lambda s: datetime.fromisoformat(s.replace("Z", "+00:00")))}
    exec(compile(module, str(SOURCE), "exec"), env)
    return env["admission"]


def hold(**changes):
    return {**E, "evaluation_utc": (CUTOFF - timedelta(minutes=1)).isoformat(),
            "reason": "AVAILABILITY_FIT_UNENROLLED", "team_report": REF,
            "source_hold": None, **changes}


def test_valid_source_is_only_eligible_case():
    assert admission()(F, E, hold(), CUTOFF) is None


@pytest.mark.parametrize("bad, error", [
    (None, "GATE_1_2_AVAILABILITY_MISSING"),
    (hold(evaluation_utc=(CUTOFF-timedelta(hours=25)).isoformat()), "GATE_1_2_AVAILABILITY_STALE"),
    (hold(source_hold={"reason": "AVAILABILITY_STALE"}), "GATE_1_2_AVAILABILITY_SOURCE_HELD"),
    (hold(team_report=None), "GATE_1_2_AVAILABILITY_MISSING"),
    (hold(evaluation_utc=(CUTOFF+timedelta(seconds=1)).isoformat()), "GATE_1_2_AVAILABILITY_HOLD_FROM_FUTURE"),
])
def test_bad_availability_aborts_by_exception(bad, error):
    with pytest.raises(ValueError, match=error):
        admission()(F, E, bad, CUTOFF)


def test_non_availability_event_gates_remain_separate():
    assert admission()({**F, "reason": "OUTSIDE_SCOPE"}, E, None, CUTOFF) == "OUTSIDE_SCOPE"
    assert admission()(F, {**E, "home_id": "9"}, hold(), CUTOFF) == "NATIVE_PACKAGE_EVENT_IDENTITY"
