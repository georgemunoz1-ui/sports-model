"""Retry transport tests; no synthetic forecast or relaxed reconciliation policy."""
import datetime as dt
import hashlib
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

import pytest

from scripts import daily_cbb_reconciliation as retry

UTC = dt.timezone.utc
AT = dt.datetime(2026, 12, 4, 20, tzinfo=UTC)


def captured(destination, *, status="REQUIRES_REVIEW", issues=None, reason=None,
             cutoff="2026-12-04T22:00:00+00:00", stamp=AT, outside=0):
    destination.mkdir()
    (destination / "raw").mkdir()
    raw = b'{"synthetic_test_source":true}'
    pin = hashlib.sha256(raw).hexdigest()
    (destination / "raw" / (pin + ".json")).write_bytes(raw)
    coverage = {"date": "20261204", "status": status, "reason": reason,
                "issues": [{"event_id": "CBB:TEST", "issue": issue} for issue in (issues or [])],
                "events": [{"event_id": "CBB:TEST", "pregame_cutoff_utc": cutoff}] if cutoff else [],
                "outside_d1_pair_scope": outside}
    (destination / "coverage.json").write_text(json.dumps(coverage))
    manifest = {"date": "20261204", "finished_at_utc": stamp.isoformat(),
                "coverage_sha256": retry._sha(destination / "coverage.json"),
                "sources": [{"url": "https://example.test/source", "file": "raw/" + pin + ".json",
                             "sha256": pin, "retrieved_at_utc": stamp.isoformat()}]}
    (destination / "manifest.json").write_text(json.dumps(manifest))
    return 0 if status == "RECONCILED" else 2


def run(tmp_path, callback, **kwargs):
    return retry.capture_with_retries(tmp_path, "2026-12-04", tmp_path / "attempts",
                                     capture=callback, clock=lambda: AT,
                                     **({"attempt_timeout_seconds": 45,
                                         "downstream_reserve_seconds": 5} | kwargs))


def test_transient_tip_resolution_selects_newest_without_touching_original(tmp_path):
    hashes = []
    def capture(path, _timeout):
        rc = captured(path, status="RECONCILED" if hashes else "REQUIRES_REVIEW",
                      issues=[] if hashes else ["TIP_RECONCILIATION_REQUIRED"])
        hashes.append((path, retry._sha(path / "coverage.json")))
        return rc
    result = run(tmp_path, capture)
    assert len(result["attempts"]) == 2
    assert result["selected_directory"] == str(hashes[1][0])
    assert retry._sha(hashes[0][0] / "coverage.json") == hashes[0][1]
    assert result["native_admission"] == "UNCHANGED_REPLAY_REQUIRED"


def test_persistent_disagreement_stops_after_three_and_remains_unresolved(tmp_path):
    result = run(tmp_path, lambda p, _: captured(p, issues=["TIP_RECONCILIATION_REQUIRED"]))
    assert len(result["attempts"]) == 3
    assert result["stop_reason"] == "MAX_ATTEMPTS"
    assert all(a["issues"] == ["TIP_RECONCILIATION_REQUIRED"] for a in result["attempts"])
    assert "attempt-3/capture" in result["selected_directory"]


@pytest.mark.parametrize("issues", [[], ["QUOTE_SOURCE_UNAVAILABLE"]])
def test_outside_d1_and_quote_issues_do_not_trigger_forecast_retries(tmp_path, issues):
    result = run(tmp_path, lambda p, _: captured(p, status="RECONCILED" if not issues else "REQUIRES_REVIEW",
                                               issues=issues, outside=3))
    assert len(result["attempts"]) == 1


def test_failed_retry_preserves_previous_usable_capture(tmp_path):
    count = 0
    def capture(path, _timeout):
        nonlocal count
        count += 1
        if count > 1:
            raise subprocess.TimeoutExpired("capture", 45)
        return captured(path, issues=["TIP_RECONCILIATION_REQUIRED"])
    result = run(tmp_path, capture)
    assert len(result["attempts"]) == 3
    assert "attempt-1/capture" in result["selected_directory"]
    assert all(not row["usable"] for row in result["attempts"][1:])
    assert (tmp_path / "attempts/attempt-3/started.json").exists()


def test_no_retry_without_known_cutoff(tmp_path):
    result = run(tmp_path, lambda p, _: captured(p, status="BLOCKED", reason="HTTP Error 503", cutoff=None))
    assert len(result["attempts"]) == 1
    assert result["selected_directory"] is None
    assert result["stop_reason"] == "CUTOFF_UNKNOWN_NO_RETRY"


def test_known_cutoff_allows_transient_initial_capture_failure_retry(tmp_path):
    count = 0
    def capture(path, _timeout):
        nonlocal count
        count += 1
        if count == 1:
            raise OSError("connection reset")
        return captured(path, status="RECONCILED")
    result = run(tmp_path, capture, earliest_cutoff=AT + dt.timedelta(hours=1))
    assert len(result["attempts"]) == 2
    assert "attempt-2/capture" in result["selected_directory"]


def test_earliest_provider_deadline_never_moves_later(tmp_path):
    stamps = iter([AT, AT, AT + dt.timedelta(seconds=20), AT + dt.timedelta(seconds=20), AT + dt.timedelta(seconds=60)])
    count = 0
    def capture(path, _timeout):
        nonlocal count
        count += 1
        instant = AT + dt.timedelta(seconds=20 if count > 1 else 0)
        return captured(path, issues=["TIP_RECONCILIATION_REQUIRED"], stamp=instant,
                        cutoff=(AT + dt.timedelta(seconds=100 if count == 1 else 3600)).isoformat())
    result = retry.capture_with_retries(tmp_path, "2026-12-04", tmp_path / "attempts",
                                       capture=capture, clock=lambda: next(stamps),
                                       attempt_timeout_seconds=45, downstream_reserve_seconds=5)
    assert len(result["attempts"]) == 2
    assert result["stop_reason"] == "INSUFFICIENT_PRETIP_TIME"
    assert retry._instant(result["earliest_observed_cutoff_utc"]) == AT + dt.timedelta(seconds=100)


def test_does_not_begin_capture_without_room_before_known_tip(tmp_path):
    result = run(tmp_path, lambda *_: pytest.fail("must not capture"), earliest_cutoff=AT + dt.timedelta(seconds=45))
    assert result["attempts"] == []
    assert result["stop_reason"] == "INSUFFICIENT_PRETIP_TIME"


@pytest.mark.parametrize("reason", ["HTTP Error 403: Forbidden", "HTTP Error 401", "INVALID_NCAA_TIP"])
def test_permissions_or_invalid_data_do_not_trigger_retry(tmp_path, reason):
    result = run(tmp_path, lambda p, _: captured(p, status="BLOCKED", reason=reason))
    assert len(result["attempts"]) == 1
    assert result["selected_directory"] is None


@pytest.mark.parametrize("failure", ["hash", "future", "backdated", "duplicate_url", "path", "array"])
def test_invalid_retry_cannot_replace_prior_valid_capture(tmp_path, failure):
    count = 0
    def capture(path, _timeout):
        nonlocal count
        count += 1
        rc = captured(path, issues=["TIP_RECONCILIATION_REQUIRED"])
        if count == 2:
            manifest_path = path / "manifest.json"
            manifest = json.loads(manifest_path.read_text())
            if failure == "hash":
                (path / "coverage.json").write_text('{}')
            elif failure == "future":
                manifest["finished_at_utc"] = (AT + dt.timedelta(seconds=1)).isoformat()
            elif failure == "backdated":
                manifest["sources"][0]["retrieved_at_utc"] = (AT - dt.timedelta(seconds=1)).isoformat()
            elif failure == "duplicate_url":
                manifest["sources"].append(manifest["sources"][0])
            elif failure == "path":
                manifest["sources"][0]["file"] = "../escape"
            else:
                manifest = []
            manifest_path.write_text(json.dumps(manifest))
        return rc
    result = run(tmp_path, capture)
    assert len(result["attempts"]) == 2
    assert "attempt-1/capture" in result["selected_directory"]
    assert not result["attempts"][-1]["usable"]


def test_retry_root_is_exclusive(tmp_path):
    run(tmp_path, lambda p, _: captured(p, status="RECONCILED"))
    before = (tmp_path / "attempts/receipt.json").read_bytes()
    with pytest.raises(FileExistsError):
        run(tmp_path, lambda *_: pytest.fail("must not overwrite"))
    assert (tmp_path / "attempts/receipt.json").read_bytes() == before


@pytest.mark.parametrize("kwargs", [{"max_attempts": 4}, {"max_attempts": True},
                                    {"attempt_timeout_seconds": 181}, {"attempt_timeout_seconds": float('nan')},
                                    {"downstream_reserve_seconds": -1}, {"downstream_reserve_seconds": 601},
                                    {"downstream_reserve_seconds": True},
                                    {"downstream_reserve_seconds": float('inf')}])
def test_retry_budget_is_bounded(tmp_path, kwargs):
    with pytest.raises(ValueError):
        run(tmp_path, lambda *_: pytest.fail("invalid budget"), **kwargs)


def test_default_callback_only_runs_capture_with_a_120_second_budget(tmp_path):
    def fake(command, **kwargs):
        assert command[1] == str(tmp_path / "scripts/capture_cbb_daily.py")
        assert command[2:4] == ["--date", "2026-12-04"]
        assert command[4] == "--output"
        assert kwargs["timeout"] == 120
        assert kwargs["cwd"] == tmp_path
        rc = captured(Path(command[5]), status="RECONCILED")
        return subprocess.CompletedProcess(command, rc)
    with patch.object(retry.subprocess, "run", fake):
        result = retry.capture_with_retries(tmp_path, "2026-12-04", tmp_path / "attempts",
                                           clock=lambda: AT)
    assert len(result["attempts"]) == 1
    assert (tmp_path / "attempts/attempt-1/capture.log").is_file()
    assert result["downstream_reserve_seconds"] == 120
    assert result["attempts"][0]["downstream_reserve_seconds"] == 120


def test_capture_symlink_is_not_a_usable_snapshot(tmp_path):
    def capture(path, _timeout):
        rc = captured(path, status="RECONCILED")
        manifest = path / "manifest.json"
        real = path / "real-manifest.json"
        manifest.rename(real)
        manifest.symlink_to(real)
        return rc
    result = run(tmp_path, capture)
    assert result["selected_directory"] is None
    assert "CAPTURE_SYMLINK_REFUSED" in result["attempts"][0]["error"]


def scope_capture(path, *, supported_cutoff="2026-12-04T22:00:00+00:00",
                  claim_supported_outside=False, include_scope=True):
    """Actual native scope shape: flags only in schedule, not coverage rows."""
    captured(path, issues=["TIP_RECONCILIATION_REQUIRED"])
    manifest = json.loads((path / "manifest.json").read_text())
    def source(url, payload):
        raw = json.dumps(payload).encode()
        pin = hashlib.sha256(raw).hexdigest()
        (path / "raw" / (pin + ".json")).write_bytes(raw)
        receipt = {"url": url, "file": "raw/" + pin + ".json", "sha256": pin,
                   "retrieved_at_utc": AT.isoformat()}
        manifest["sources"].append(receipt)
        return receipt
    directory = source("https://site.api.espn.com/apis/v2/sports/basketball/mens-college-basketball/standings?season=2027&level=3", {"season": {"year": 2027},
                       "children": [{"standings": {"entries": [
                           {"team": {"id": str(i)}} for i in range(1, 303)]}}]})
    scoreboard = source("https://example.test/scoreboard", {"events": [
        {"id": "OUT", "competitions": [{"competitors": [
            {"id": "1", "homeAway": "home"}, {"id": "999", "homeAway": "away"}]}]},
        {"id": "IN", "competitions": [{"competitors": [
            {"id": "2", "homeAway": "home"}, {"id": "3", "homeAway": "away"}]}]},
    ]})
    base = {"espn_scoreboard_url": scoreboard["url"],
            "espn_scoreboard_sha256": scoreboard["sha256"]}
    rows = [{**base, "event_id": "CBB:OUT", "home_id": "1", "away_id": "999",
             "start_time_utc": "2026-12-04T19:00:00+00:00", "pregame_cutoff_utc": "2026-12-04T19:00:00+00:00"},
            {**base, "event_id": "CBB:IN", "home_id": "2", "away_id": "3",
             "start_time_utc": supported_cutoff, "pregame_cutoff_utc": supported_cutoff}]
    coverage = {"date": "20261204", "status": "REQUIRES_REVIEW", "events": rows,
                "outside_d1_pair_scope": 1, "issues": [
                    {"event_id": "CBB:IN", "issue": "TIP_RECONCILIATION_REQUIRED"}]}
    (path / "coverage.json").write_text(json.dumps(coverage))
    manifest["coverage_sha256"] = retry._sha(path / "coverage.json")
    (path / "manifest.json").write_text(json.dumps(manifest))
    if include_scope:
        schedule = {"date": "20261204", "division_source": directory,
                    "events": [{**rows[0], "both_d1": False, "home_d1": True, "away_d1": False},
                               {**rows[1], "both_d1": not claim_supported_outside,
                                "home_d1": True, "away_d1": not claim_supported_outside}]}
        (path / "schedule-20261204.json").write_text(json.dumps(schedule))
    return 2


def test_verified_unsupported_early_game_does_not_block_required_later_retry(tmp_path):
    result = run(tmp_path, lambda p, _: scope_capture(p))
    assert len(result["attempts"]) == 3
    assert result["earliest_observed_cutoff_utc"] == "2026-12-04T22:00:00+00:00"
    assert all(row["verified_outside_d1_event_ids"] == ["CBB:OUT"] for row in result["attempts"])


def test_missing_scope_evidence_keeps_early_event_required(tmp_path):
    result = run(tmp_path, lambda p, _: scope_capture(p, include_scope=False))
    assert len(result["attempts"]) == 1
    assert result["stop_reason"] == "INSUFFICIENT_PRETIP_TIME"
    assert result["earliest_observed_cutoff_utc"] == "2026-12-04T19:00:00+00:00"


def test_already_started_supported_game_still_stops_retry(tmp_path):
    result = run(tmp_path, lambda p, _: scope_capture(p, supported_cutoff="2026-12-04T19:30:00+00:00"))
    assert len(result["attempts"]) == 1
    assert result["stop_reason"] == "INSUFFICIENT_PRETIP_TIME"
    assert result["earliest_observed_cutoff_utc"] == "2026-12-04T19:30:00+00:00"


def test_cannot_remove_supported_game_by_editing_scope_flag(tmp_path):
    result = run(tmp_path, lambda p, _: scope_capture(p, claim_supported_outside=True))
    assert result["selected_directory"] is None
    assert "SCOPE_DIVISION_MISMATCH" in result["attempts"][0]["error"]


@pytest.mark.parametrize("seconds,expected_attempts", [(239, 0), (240, 0), (241, 1)])
def test_default_downstream_reserve_boundary(tmp_path, seconds, expected_attempts):
    calls = []
    def capture(path, timeout):
        calls.append(timeout)
        return captured(path, status="RECONCILED")
    result = retry.capture_with_retries(tmp_path, "2026-12-04", tmp_path / "attempts",
                                       capture=capture, clock=lambda: AT,
                                       earliest_cutoff=AT + dt.timedelta(seconds=seconds))
    assert len(calls) == expected_attempts
    assert result["downstream_reserve_seconds"] == 120


def test_downstream_reserve_prevents_extra_attempt_that_would_consume_inference_budget(tmp_path):
    result = run(tmp_path, lambda p, _: captured(
        p, issues=["TIP_RECONCILIATION_REQUIRED"],
        cutoff=(AT + dt.timedelta(seconds=200)).isoformat()),
        attempt_timeout_seconds=120, downstream_reserve_seconds=120)
    assert len(result["attempts"]) == 1
    assert result["stop_reason"] == "INSUFFICIENT_PRETIP_TIME"


def test_zero_downstream_reserve_is_explicit_and_recorded(tmp_path):
    result = run(tmp_path, lambda p, _: captured(p, status="RECONCILED"),
                 earliest_cutoff=AT + dt.timedelta(seconds=46), downstream_reserve_seconds=0)
    assert len(result["attempts"]) == 1
    assert result["attempts"][0]["downstream_reserve_seconds"] == 0


def test_compatible_shape_from_noncanonical_directory_cannot_exclude_fixture(tmp_path):
    def capture(path, _timeout):
        rc = scope_capture(path)
        schedule_path = path / "schedule-20261204.json"
        schedule = json.loads(schedule_path.read_text())
        original_url = schedule["division_source"]["url"]
        schedule["division_source"]["url"] = "https://example.test/unreviewed-directory"
        schedule_path.write_text(json.dumps(schedule))
        manifest_path = path / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        for source in manifest["sources"]:
            if source["url"] == original_url:
                source["url"] = schedule["division_source"]["url"]
        manifest_path.write_text(json.dumps(manifest))
        return rc
    result = run(tmp_path, capture)
    assert result["selected_directory"] is None
    assert "SCOPE_DIRECTORY_SOURCE" in result["attempts"][0]["error"]
