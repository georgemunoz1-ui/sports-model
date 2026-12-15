"""Validate a private, externally pinned Dunks & Threes EPM comparison.

The caller retains the original authorized bytes and pins outside the input.
The normalized JSON schema is demonstrated by tests/test_epm_snapshot.py.
For a separately reviewed transcript of an image or export, also pin the
canonical transcript (transcript_sha256) and include source_sha256 in it.
A hash verifies integrity, not provider authenticity or transcription accuracy.
No network, credentials, prices, training, selection or registry access.
"""
import hashlib
import json
import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def transcript_sha256(snapshot):
    return _hash(json.dumps(snapshot, sort_keys=True, allow_nan=False,
                            separators=(",", ":")).encode())


def _require(ok, reason):
    if not ok:
        raise ValueError("EPM_" + reason)


def _utc(value):
    _require(isinstance(value, str) and "T" in value, "TIMESTAMP")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    _require(parsed.utcoffset() is not None, "TIMEZONE")
    return parsed.astimezone(timezone.utc)


def _stamp(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _number(v):
    return type(v) in (int, float) and math.isfinite(v)


def _unique(pairs):
    result = dict(pairs)
    _require(len(result) == len(pairs), "DUPLICATE_JSON_KEY")
    return result


def _team(team):
    _require(isinstance(team, str) and team.isalpha() and team.isupper(), "TEAM")
    return {"SAS": "SA", "GSW": "GS", "WAS": "WSH", "UTA": "UTAH",
            "NYK": "NY", "NOP": "NO"}.get(team, team)


def _match(game, events, now, day):
    ident = game["event_id"]
    _require(type(ident) is str and ident.isdigit(), "EVENT_ID")
    event, = [e for e in events if e["id"] == ident]
    competition, = event["competitions"]
    _require(competition["id"] == ident, "COMPETITION_ID")
    for item in (event, competition):
        status = item["status"]["type"]
        _require(status["state"] == "pre" and status.get("completed", False) is False
                 and status.get("name", "STATUS_SCHEDULED") == "STATUS_SCHEDULED",
                 "NOT_PREGAME")
    start = _utc(event["date"])
    _require(start == _utc(competition["date"]) == _utc(game["start_utc"]), "TIP")
    _require(start.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat() == day,
             "SLATE")
    _require(now < start, "POST_START")
    teams = competition["competitors"]
    sides = {t["homeAway"]: t["team"]["abbreviation"] for t in teams}
    _require(len(teams) == 2 and sides["home"] != sides["away"] and
             sides == {k: _team(game[k]) for k in ("home", "away")}, "ORIENTATION")
    return start, sides


def _parse(snapshot, source, expected_sha256, schedule, now, transcript_pin):
    _require(type(source) is bytes and source.strip() and _hash(source) == expected_sha256,
             "SOURCE_PIN")
    digest = transcript_sha256(snapshot)
    if transcript_pin is None:
        raw = json.loads(source, object_pairs_hook=_unique)
        _require(transcript_sha256(raw) == digest, "SOURCE_BINDING")
        mode = "PINNED_JSON"
    else:
        _require(digest == transcript_pin and snapshot["source_sha256"] == expected_sha256,
                 "TRANSCRIPT_BINDING")
        mode = "PINNED_REVIEWED_TRANSCRIPT"
    _require(snapshot["schema"] == "nba.epm.external.v1", "SCHEMA")
    _require(snapshot.get("source_sha256", expected_sha256) == expected_sha256,
             "CONFLICTING_SOURCE_PIN")
    day = snapshot["date_pt"]
    _require(snapshot["source_url"] == "https://dunksandthrees.com/games?date=" + day,
             "PROVIDER")
    leagues = schedule["leagues"]
    _require(len(leagues) == 1 and leagues[0]["slug"] == "nba", "SCHEDULE")
    _require(isinstance(now, datetime) and now.utcoffset() is not None, "WRITER_CLOCK")
    published = _utc(snapshot["published_utc"])
    captured = _utc(snapshot["captured_utc"])
    _require(published <= captured <= now, "CLOCK_ORDER")
    _require(type(snapshot["games"]) is list and snapshot["games"], "NO_VALUES")
    seen = set()
    result = []
    for game in snapshot["games"]:
        eid = game["event_id"]
        _require(eid not in seen, "DUPLICATE_EVENT")
        seen.add(eid)
        start, sides = _match(game, schedule["events"], now, day)
        p, margin = game["home_p"], game["home_margin"]
        _require(_number(p) and 0 <= p <= 1 and _number(margin), "ML_OR_MARGIN")
        rounded = game["rounded_scores"]
        _require(type(rounded) is bool, "ROUNDING")
        total = game.get("total")
        if rounded:
            h, a = game["home_score"], game["away_score"]
            _require(all(type(t) is int and t > 0 for t in (h, a)), "DISPLAY_SCORES")
            _require(total is None or total == h + a, "DISPLAY_TOTAL")
            # Allow independent point rounding and a margin displayed to 0.1.
            _require(abs(h - a - margin) <= 1.051, "DISPLAY_MARGIN")
            total = h + a
        _require(_number(total) and total > abs(margin), "TOTAL")
        result.append(dict(
            league="NBA", event_id=eid, start_utc=_stamp(start), **sides,
            home_p=p, home_margin=margin, total=total, rounded_scores=rounded,
            source_sha256=expected_sha256, transcript_sha256=digest,
            captured_utc=_stamp(captured), published_utc=_stamp(published),
            verified_utc=_stamp(now), source_url=snapshot["source_url"],
            evidence_mode=mode, benchmark="DUNKS_AND_THREES_EPM",
            disposition="DIAGNOSTIC", action="OFF"))
    return result


def verify(snapshot, source, expected_sha256, schedule, *, now=None,
           expected_transcript_sha256=None):
    """Return only matched EPM observations. The caller must retain coverage gaps.

    schedule is the trusted raw ESPN NBA scoreboard. Use the writer clock in
    operation. The injectable clock is for deterministic tests only.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    try:
        return _parse(snapshot, source, expected_sha256, schedule, now,
                      expected_transcript_sha256)
    except (KeyError, TypeError, OverflowError, AttributeError) as exc:
        raise ValueError("EPM_MALFORMED_EVIDENCE") from exc
