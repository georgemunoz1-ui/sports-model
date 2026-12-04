"""Bounded acquisition retries; unchanged CBB reconciliation remains authoritative.

This module never issues a forecast or admits an unresolved event. Each retry is
a new capture, and the native runner must replay the selected raw evidence using
its existing gates. A later failed attempt cannot erase a usable earlier capture.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys

UTC = dt.timezone.utc
RECOVERABLE_EVENT_ISSUES = frozenset({
    "TIP_RECONCILIATION_REQUIRED", "IDENTITY_NOT_CROSS_CHECKED",
    "FINAL_RECONCILIATION_REQUIRED",
})


def _instant(value):
    stamp = value if isinstance(value, dt.datetime) else dt.datetime.fromisoformat(
        str(value).replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return stamp.astimezone(UTC)


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _write(path, value):
    with Path(path).open("x") as handle:
        json.dump(value, handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())


def _read(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("DUPLICATE_JSON_KEY")
            result[key] = value
        return result
    def reject(_value):
        raise ValueError("NONFINITE_JSON")
    return json.loads(Path(path).read_bytes(), object_pairs_hook=unique,
                      parse_constant=reject)


def _transient(reason):
    reason = str(reason).lower()
    # Access denials and invalid source data are not transient retry authority.
    if any(word in reason for word in ("401", "403", "forbidden", "unauthorized",
                                       "permission", "access denied")):
        return False
    return any(word in reason for word in (
        "timed out", "timeout", "temporarily unavailable", "temporary failure",
        "connection reset", "connection aborted", "connection refused",
        "remote end closed", "http error 408", "http error 429", "http error 500",
        "http error 502", "http error 503", "http error 504",
    ))


def _verified_scope_exclusions(root, day, coverage, manifest):
    """Exclude only explicit native non-D1 rows bound to division/source bytes.

    The real coverage rows have no scope field. Scope lives in the native
    schedule, so absent scope evidence is never an exclusion. This only chooses
    a retry deadline; it cannot admit an event or override native replay.
    """
    schedule_path = root / ("schedule-" + day.replace("-", "") + ".json")
    if not schedule_path.exists():
        return set(), None
    if schedule_path.is_symlink():
        raise ValueError("SCOPE_SCHEDULE_SYMLINK")
    schedule = _read(schedule_path)
    if not isinstance(schedule, dict) or schedule.get("date") != day.replace("-", ""):
        raise ValueError("SCOPE_SCHEDULE_SLATE")
    directory = schedule.get("division_source")
    if not isinstance(directory, dict) or directory not in manifest["sources"]:
        raise ValueError("SCOPE_DIRECTORY_UNBOUND")
    standings = _read(root / directory["file"])
    expected_season = dt.date.fromisoformat(day).year + int(dt.date.fromisoformat(day).month >= 7)
    expected_url = ("https://site.api.espn.com/apis/v2/sports/basketball/mens-college-basketball/"
                    f"standings?season={expected_season}&level=3")
    if directory.get("url") != expected_url:
        raise ValueError("SCOPE_DIRECTORY_SOURCE")
    if standings["season"]["year"] != expected_season:
        raise ValueError("SCOPE_DIRECTORY_SEASON")
    members = {entry["team"]["id"] for child in standings["children"]
               for entry in child["standings"]["entries"]}
    if len(members) < 300:
        raise ValueError("SCOPE_DIRECTORY_INCOMPLETE")
    records = coverage.get("events", [])
    events = schedule.get("events")
    if not isinstance(events, list) or any(not isinstance(row, dict) for row in events):
        raise ValueError("SCOPE_EVENTS_INVALID")
    by_id = {row["event_id"]: row for row in records}
    if len(by_id) != len(records) or len({row.get("event_id") for row in events}) != len(events):
        raise ValueError("SCOPE_DUPLICATE_EVENT")
    exclusions = set()
    for row in events:
        if row.get("both_d1") is not False:
            continue
        evidence = by_id.get(row.get("event_id"))
        if evidence is None:
            raise ValueError("SCOPE_EVENT_UNBOUND")
        if any(row.get(key) != evidence.get(key) for key in ("home_id", "away_id", "start_time_utc")):
            raise ValueError("SCOPE_EVENT_IDENTITY")
        if any(type(row.get(key)) is not bool for key in ("home_d1", "away_d1")):
            continue
        expected = (row["home_id"] in members, row["away_id"] in members)
        if (row["home_d1"], row["away_d1"]) != expected or all(expected):
            raise ValueError("SCOPE_DIVISION_MISMATCH")
        source = [item for item in manifest["sources"]
                  if item["url"] == evidence.get("espn_scoreboard_url")
                  and item["sha256"] == evidence.get("espn_scoreboard_sha256")]
        if len(source) != 1:
            raise ValueError("SCOPE_SCOREBOARD_UNBOUND")
        raw_events = _read(root / source[0]["file"])["events"]
        if not isinstance(raw_events, list) or any(not isinstance(event, dict) for event in raw_events):
            raise ValueError("SCOPE_SOURCE_EVENTS_INVALID")
        matched = [event for event in raw_events if "CBB:" + str(event.get("id")) == row["event_id"]]
        if len(matched) != 1 or len(matched[0]["competitions"]) != 1:
            raise ValueError("SCOPE_SOURCE_EVENT_IDENTITY")
        competitors = matched[0]["competitions"][0]["competitors"]
        sides = {team["homeAway"]: team["id"] for team in competitors}
        if len(competitors) != 2 or sides != {"home": row["home_id"], "away": row["away_id"]}:
            raise ValueError("SCOPE_SOURCE_TEAM_IDENTITY")
        exclusions.add(row["event_id"])
    return exclusions, _sha(schedule_path)


def inspect_capture(root, day, started, observed):
    """Check capture transport/clock integrity, not native event admissibility."""
    root = Path(root)
    if root.is_symlink():
        raise ValueError("CAPTURE_SYMLINK_REFUSED")
    root = root.resolve()
    if any((root / name).is_symlink() for name in ("manifest.json", "coverage.json", "raw")):
        raise ValueError("CAPTURE_SYMLINK_REFUSED")
    manifest = _read(root / "manifest.json")
    coverage = _read(root / "coverage.json")
    if not isinstance(manifest, dict) or not isinstance(coverage, dict):
        raise ValueError("CAPTURE_OBJECT_REQUIRED")
    expected_day = dt.date.fromisoformat(day).strftime("%Y%m%d")
    if manifest.get("date") != expected_day or coverage.get("date") != expected_day:
        raise ValueError("CAPTURE_SLATE_MISMATCH")
    if manifest.get("coverage_sha256") != _sha(root / "coverage.json"):
        raise ValueError("COVERAGE_HASH_MISMATCH")
    finished = _instant(manifest["finished_at_utc"])
    if not started <= finished <= observed:
        raise ValueError("CAPTURE_CLOCK_MISMATCH")
    sources = manifest.get("sources")
    if not isinstance(sources, list):
        raise ValueError("CAPTURE_SOURCES_REQUIRED")
    urls = set()
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError("SOURCE_OBJECT_REQUIRED")
        pin = source.get("sha256")
        if not isinstance(pin, str) or len(pin) != 64 or any(c not in "0123456789abcdef" for c in pin):
            raise ValueError("SOURCE_SHA256_REQUIRED")
        if source.get("file") != "raw/" + pin + ".json":
            raise ValueError("SOURCE_PATH_MISMATCH")
        path = root / source["file"]
        if path.is_symlink() or path.resolve().parent != root / "raw" or _sha(path) != pin:
            raise ValueError("SOURCE_HASH_MISMATCH")
        _read(path)
        if not started <= _instant(source["retrieved_at_utc"]) <= finished:
            raise ValueError("SOURCE_CAPTURE_CLOCK_MISMATCH")
        if not isinstance(source.get("url"), str) or source["url"] in urls:
            raise ValueError("DUPLICATE_OR_MISSING_SOURCE_URL")
        urls.add(source["url"])
    status = coverage.get("status")
    if status not in {"BLOCKED", "RECONCILED", "REQUIRES_REVIEW"}:
        raise ValueError("CAPTURE_STATUS_INVALID")
    usable = status != "BLOCKED" and bool(sources)
    if status != "BLOCKED" and not isinstance(coverage.get("events"), list):
        raise ValueError("CAPTURE_EVENTS_REQUIRED")
    events = coverage.get("events", [])
    if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
        raise ValueError("CAPTURE_EVENTS_INVALID")
    exclusions, scope_hash = _verified_scope_exclusions(root, day, coverage, manifest)
    cutoffs = []
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("CAPTURE_EVENT_OBJECT_REQUIRED")
        if event.get("event_id") in exclusions:
            continue
        for key in ("start_time_utc", "ncaa_start_time_utc", "pregame_cutoff_utc"):
            if event.get(key) is not None:
                cutoffs.append(_instant(event[key]))
    issue_rows = coverage.get("issues", [])
    if not isinstance(issue_rows, list) or any(not isinstance(row, dict) for row in issue_rows):
        raise ValueError("CAPTURE_ISSUES_INVALID")
    issues = [row.get("issue") for row in issue_rows]
    recoverable = (any(row.get("issue") in RECOVERABLE_EVENT_ISSUES
                       and row.get("event_id") not in exclusions for row in issue_rows)
                   if usable else _transient(coverage.get("reason", "")))
    return {"usable": usable, "coverage_status": status,
            "reason": coverage.get("reason"), "recoverable": recoverable,
            "issues": issues, "earliest_cutoff": min(cutoffs) if cutoffs else None,
            "verified_outside_d1_event_ids": sorted(exclusions),
            "scope_schedule_sha256": scope_hash,
            "manifest_sha256": _sha(root / "manifest.json"),
            "coverage_sha256": _sha(root / "coverage.json")}


def capture_with_retries(checkout, day, output, *, max_attempts=3,
                         attempt_timeout_seconds=120, downstream_reserve_seconds=120,
                         earliest_cutoff=None,
                         capture=None, clock=None):
    """Capture at most three times, returning the newest usable immutable directory.

    ``capture(destination, timeout_seconds) -> exit_code`` is injectable for tests.
    Its contract is acquisition only, exclusive creation and respecting the timeout.
    The production callback runs only the pinned checkout's capture_cbb_daily.py.
    No retry sleeps occur. Unknown deadlines prevent extra attempts; any earlier
    provider deadline observed remains binding even if a later feed moves it later.
    A downstream time reserve is a budget, not a guarantee of pregame issuance;
    the native writer's actual-clock deadline remains authoritative.
    """
    if type(max_attempts) is not int or not 1 <= max_attempts <= 3:
        raise ValueError("ATTEMPTS_MUST_BE_ONE_TO_THREE")
    if (type(attempt_timeout_seconds) not in (int, float)
            or not math.isfinite(attempt_timeout_seconds)
            or not 0 < attempt_timeout_seconds <= 180):
        raise ValueError("ATTEMPT_TIMEOUT_MUST_BE_AT_MOST_180_SECONDS")
    if (type(downstream_reserve_seconds) not in (int, float)
            or not math.isfinite(downstream_reserve_seconds)
            or not 0 <= downstream_reserve_seconds <= 600):
        raise ValueError("DOWNSTREAM_RESERVE_MUST_BE_ZERO_TO_600_SECONDS")
    if dt.date.fromisoformat(day).isoformat() != day:
        raise ValueError("EXACT_ISO_DATE_REQUIRED")
    clock = clock or (lambda: dt.datetime.now(UTC))
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    checkout = Path(checkout).resolve()
    deadline = _instant(earliest_cutoff) if earliest_cutoff is not None else None
    selected = None
    attempts = []
    stop_reason = "MAX_ATTEMPTS"
    for number in range(1, max_attempts + 1):
        started = _instant(clock())
        if number > 1 and deadline is None:
            stop_reason = "CUTOFF_UNKNOWN_NO_RETRY"
            break
        if deadline is not None and (deadline - started).total_seconds() <= attempt_timeout_seconds + downstream_reserve_seconds:
            stop_reason = "INSUFFICIENT_PRETIP_TIME"
            break
        attempt_root = output / ("attempt-" + str(number))
        attempt_root.mkdir(exist_ok=False)
        destination = attempt_root / "capture"
        receipt = {"attempt": number, "directory": str(destination),
                   "started_at_utc": started.isoformat(),
                   "timeout_seconds": attempt_timeout_seconds,
                   "downstream_reserve_seconds": downstream_reserve_seconds,
                   "deadline_utc": deadline.isoformat() if deadline else None}
        _write(attempt_root / "started.json", receipt)
        try:
            if capture is None:
                command = [sys.executable, str(checkout / "scripts/capture_cbb_daily.py"),
                           "--date", day, "--output", str(destination)]
                with (attempt_root / "capture.log").open("x") as log:
                    rc = subprocess.run(command, cwd=checkout, stdout=log,
                                        stderr=subprocess.STDOUT, check=False,
                                        timeout=attempt_timeout_seconds).returncode
            else:
                rc = capture(destination, attempt_timeout_seconds)
            receipt["exit_code"] = rc
            if type(rc) is not int or rc not in (0, 2):
                raise ValueError("CAPTURE_EXIT_CODE_REFUSED:" + str(rc))
            observed = _instant(clock())
            inspection = inspect_capture(destination, day, started, observed)
            cutoff = inspection.pop("earliest_cutoff")
            if cutoff is not None:
                deadline = min(deadline, cutoff) if deadline is not None else cutoff
            receipt.update(inspection)
            receipt["finished_at_utc"] = observed.isoformat()
            if inspection["usable"]:
                selected = dict(directory=str(destination), exit_code=rc,
                                manifest_sha256=inspection["manifest_sha256"],
                                coverage_sha256=inspection["coverage_sha256"])
        except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
            receipt.update(usable=False, recoverable=_transient(str(exc)),
                           error=type(exc).__name__ + ":" + str(exc),
                           finished_at_utc=_instant(clock()).isoformat())
        _write(attempt_root / "receipt.json", receipt)
        attempts.append(receipt)
        if not receipt.get("recoverable"):
            stop_reason = "NO_RECOVERABLE_CAPTURE_ISSUE"
            break
    result = {"schema": "sports.cbb_reconciliation_retries.v1", "date": day,
              "selected_directory": selected["directory"] if selected else None,
              "selected_exit_code": selected["exit_code"] if selected else None,
              "selected_manifest_sha256": selected["manifest_sha256"] if selected else None,
              "selected_coverage_sha256": selected["coverage_sha256"] if selected else None,
              "attempts": attempts, "stop_reason": stop_reason,
              "downstream_reserve_seconds": downstream_reserve_seconds,
              "earliest_observed_cutoff_utc": deadline.isoformat() if deadline else None,
              "action_authority": False, "native_admission": "UNCHANGED_REPLAY_REQUIRED"}
    _write(output / "receipt.json", result)
    return result
