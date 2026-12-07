"""Research slate accounting. These decisions never create a forecast."""
import datetime as dt
import re
from zoneinfo import ZoneInfo

from scripts.nhl_history_applicability import receipt, timestamp

PACIFIC = ZoneInfo("America/Los_Angeles")
NBA_SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event="


def status_type(event):
    comp = event["competitions"][0]
    return (comp.get("status") or event["status"])["type"]


def stale_nba_schedule(event, captured, date):
    # A malformed scoreboard must not take down acquisition for other leagues.
    # The NBA stage will validate its complete raw census independently.
    try:
        start = timestamp(event["date"])
        provider_state = status_type(event).get("state")
    except (KeyError, TypeError, ValueError, IndexError):
        return False
    return (start.astimezone(PACIFIC).date() == date and timestamp(captured) >= start
            and provider_state == "pre")


def team_pair(comp):
    sides = {side["homeAway"]: side["team"] for side in comp["competitors"]}
    if (len(comp["competitors"]) != 2 or set(sides) != {"home", "away"}
            or sides["home"]["id"] == sides["away"]["id"]):
        raise ValueError("FIXTURE_TEAM_IDENTITY")
    return sides


def nba_status_readback(root, reports, event, cutoff, captured):
    url = NBA_SUMMARY + event["id"]
    matches = [r for r in reports if r["league"] == "nba"
               and r["kind"] == "elapsed_schedule_recheck" and r["url"] == url]
    if not matches:
        return {"status": "UNACQUIRED"}
    if len(matches) != 1:
        raise ValueError("AMBIGUOUS_NBA_STATUS_RECHECK")
    source = matches[0]
    if source["status"] != "CAPTURED":
        return {"status": "CAPTURE_FAILED", "url": url}
    header = receipt(root, source, cutoff)["header"]
    comp, = header["competitions"]
    teams = team_pair(comp)
    expected = team_pair(event["competitions"][0])
    if (str(header["id"]) != event["id"] or str(comp["id"]) != event["id"]
            or any(str(teams[s]["id"]) != str(expected[s]["id"]) for s in teams)
            or timestamp(source["retrieved_at_utc"]) < timestamp(captured)):
        raise ValueError("NBA_STATUS_RECHECK_EVENT_OR_CLOCK_MISMATCH")
    return {"status": comp["status"]["type"]["name"], "state": comp["status"]["type"]["state"],
            "reported_start_utc": comp["date"], "url": url, "source_sha256": source["raw_sha256"],
            "retrieved_at_utc": source["retrieved_at_utc"]}


def fixture_disposition(league, rec, day, cutoff, *, root=None, sources=()):
    """Classify verified provider bytes at the real package cutoff, scope first."""
    event = rec["event"]
    start = timestamp(event["date"])
    if start.astimezone(PACIFIC).date().isoformat() != day:
        return None
    if (not re.fullmatch(r"[0-9]+", str(event["id"])) or len(event["competitions"]) != 1
            or not re.fullmatch(r"[a-f0-9]{64}", rec["source_sha256"])
            or timestamp(rec["retrieved_at_utc"]) > cutoff):
        raise ValueError("FIXTURE_SOURCE_IDENTITY_OR_CLOCK")
    comp = event["competitions"][0]
    if str(comp["id"]) != str(event["id"]) or timestamp(comp["date"]) != start:
        raise ValueError("FIXTURE_COMPETITION_IDENTITY")
    teams = team_pair(comp)
    status = status_type(event)
    phase = event["season"].get("slug")
    reason = None
    if phase != "regular-season":
        reason = "OUTSIDE_REGULAR_SEASON_MODEL_SCOPE" if phase else "UNVERIFIED_COMPETITION_PHASE"
    elif league == "nba" and comp.get("type", {}).get("id") == "39":
        reason = "OUTSIDE_REGULAR_SEASON_MODEL_SCOPE"
    elif status.get("state") != "pre" or status.get("name") != "STATUS_SCHEDULED" or status.get("completed") is not False:
        reason = "PROVIDER_STATUS_NOT_SCHEDULED"
    elif cutoff >= start:
        reason = ("PROVIDER_SCHEDULED_AFTER_START" if timestamp(rec["retrieved_at_utc"]) >= start
                  else "START_REACHED_BEFORE_PACKAGE")
    row = {"event_id": league.upper() + ":" + str(event["id"]), "slate_date": day,
           "home_team": teams["home"]["displayName"], "away_team": teams["away"]["displayName"],
           "home_id": str(teams["home"]["id"]), "away_id": str(teams["away"]["id"]),
           "start_time_utc": event["date"], "provider_status": status["name"], "season_phase": phase,
           "source_sha256": rec["source_sha256"], "retrieved_at_utc": rec["retrieved_at_utc"],
           "evaluated_at_utc": cutoff.isoformat(), "reason": reason}
    if league == "nba" and reason == "PROVIDER_SCHEDULED_AFTER_START":
        try:
            row["status_recheck"] = nba_status_readback(root, sources, event, cutoff, rec["retrieved_at_utc"])
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            # The stale primary remains held. Unusable supplemental evidence
            # for this event cannot invalidate another game's source package.
            row["status_recheck"] = {"status": "RECHECK_REFUSED", "url": NBA_SUMMARY + str(event["id"]),
                                     "reason": f"{type(exc).__name__}: {exc}"}
    return row


def held_rows(league, day, schedule, holds):
    """Retain observed fixtures separately from the inputs eligible for inference."""
    ids = {e["event_id"] for e in schedule}
    rows = []
    for hold in holds:
        if hold["slate_date"] != day:
            continue
        event_id = hold["event_id"]
        if (event_id in ids or not event_id.startswith(league.upper() + ":") or not hold["reason"]):
            raise ValueError("HELD_FIXTURE_IDENTITY")
        ids.add(event_id)
        rows.append({**hold, "forecast_status": "UNAVAILABLE", "action_authority": False,
                     "action_status": "SHADOW_ONLY", "qualification": "NO_PICK"})
    return rows


def observed_coverage(schedule, held, generated, cutoff):
    """Compute coverage from the observed fixture denominator, including scope holds."""
    rows = [*schedule, *held]
    future = {r["event_id"] for r in rows if timestamp(r["start_time_utc"]) > cutoff}
    return {"observed_fixture_count": len(rows), "schedule_hold_count": len(held),
            "eligible_schedule_count": len(schedule),
            "observed_forecast_coverage": len(generated) / len(rows) if rows else None,
            "pregame_coverage": len(future & generated) / len(future) if future else None,
            "coverage_breach_event_ids": sorted(future - generated)}


def cbb_dispositions(slate, native, day, division_members, issued_at, *, coverage_rows=None):
    """Account for native holds against the verified Division I directory and schedule."""
    if (slate["date"] != day.replace("-", "") or slate["timezone"] != PACIFIC.key):
        raise ValueError("CBB_FIXTURE_SCOPE")
    capture = {r["event_id"]: r for r in slate["events"]}
    by_id = {r["event_id"]: r for r in native}
    if len(capture) != len(slate["events"]) or len(native) != len(by_id):
        raise ValueError("DUPLICATE_CBB_FIXTURE")
    evidence = {row["event_id"]: row for row in coverage_rows or []}
    if coverage_rows is not None and (len(evidence) != len(coverage_rows) or set(evidence) != set(capture)):
        raise ValueError("CBB_RECONCILIATION_EVENT_CENSUS")
    results = []
    for eid in sorted(capture.keys() | by_id.keys()):
        source = capture.get(eid)
        row = by_id.get(eid)
        reason = row.get("reason") if row else None
        deadline = min((timestamp(source[key]) for key in ("start_time_utc", "pregame_cutoff_utc")
                        if source and source.get(key)), default=None)
        if source and row and (timestamp(row["start_time_utc"]) != timestamp(source["start_time_utc"])
                or (row["home_team"], row["away_team"]) != (source["home_team"], source["away_team"])):
            raise ValueError("CBB_FIXTURE_IDENTITY")
        if not source:
            disposition = "ABSENT_FROM_RECONCILED_SCHEDULE"
        elif source["both_d1"] is not (source["home_id"] in division_members and source["away_id"] in division_members):
            raise ValueError("CBB_DIVISION_SCOPE_UNVERIFIED")
        elif not source["both_d1"] or source["season_type"] not in (2, 3):
            disposition = "OUTSIDE_VERIFIED_D1_PAIR"
        elif not row:
            disposition = "MISSING_FROM_NATIVE"
        elif reason == "NOT_SCHEDULED_PRE_START":
            disposition = ("MISSED_PREGAME_WINDOW" if issued_at >= deadline
                           else "PROVIDER_STATUS_NOT_SCHEDULED")
        else:
            disposition = reason or row["forecast_status"]
        if row and row["forecast_status"] == "FORECAST_GENERATED" and disposition != "FORECAST_GENERATED":
            raise ValueError("CBB_FORECAST_OUTSIDE_RECONCILED_SCOPE")
        fixture = source or row
        identity = evidence.get(eid, {})
        results.append({"event_id": eid, "disposition": disposition, "native_reason": reason,
                        "home_team": fixture["home_team"], "away_team": fixture["away_team"],
                        "home_id": fixture.get("home_id"), "away_id": fixture.get("away_id"),
                        "ncaa_contest_id": identity.get("ncaa_contest_id"),
                        "candidate_contest_ids": identity.get("candidate_contest_ids"),
                        "identity_hold_reason": identity.get("identity_hold_reason"),
                        "start_time_utc": fixture["start_time_utc"],
                        "pregame_cutoff_utc": deadline.isoformat() if deadline else None})
    return results
