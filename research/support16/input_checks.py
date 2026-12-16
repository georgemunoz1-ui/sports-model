"""Offline, read-only checks for normalized pregame inputs. No model or I/O."""
import hashlib
import json
import math
import re
from datetime import datetime, timezone

# Diagnostic profiles only. These are not entries in any production registry.
SETTLEMENTS = {
    "NBA": ("FULL_GAME_INCLUDING_OVERTIME",),
    "WNBA": ("FULL_GAME_INCLUDING_OVERTIME",),
    "CBB": ("FULL_GAME_INCLUDING_OVERTIME",),
    "NFL": ("REGULAR_SEASON_WITH_TIE", "POSTSEASON_NO_TIE"),
    "FBS": ("FULL_GAME_INCLUDING_OVERTIME",),
    "FCS": ("FULL_GAME_INCLUDING_OVERTIME",),
    "NHL": ("REGULATION_THREE_WAY", "INCLUDING_OT_SHOOTOUT"),
    "MLB": ("REGULATION", "INCLUDING_EXTRA_INNINGS"),
    "MLS": ("REGULATION_90_THREE_WAY",),
}
MINUTES = {"NBA": 48, "WNBA": 40, "CBB": 40}
HEX = re.compile(r"[a-f0-9]{64}")


def _id(x):
    return isinstance(x, str) and bool(x) and x == x.strip()


def _digest(x):
    return isinstance(x, str) and HEX.fullmatch(x) is not None


def _number(x):
    return type(x) is int or (type(x) is float and math.isfinite(x))


def _instant(value):
    if not _id(value) or "T" not in value:
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else None
    except (ValueError, OverflowError):
        return None


def receipt_digest(receipt):
    """Caller must supply independently pinned digests to validate_event."""
    raw = json.dumps(receipt, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _structure(e, league, start, cutoff):
    issues = []
    if not _id(e.get("event_id")):
        issues.append("EVENT_ID")
    sides = [e.get(f"{s}_id") for s in ("home", "away")]
    if not all(map(_id, sides)) or sides[0] == sides[1]:
        issues.append("TEAM_IDS")
    if type(e.get("neutral")) is not bool:
        issues.append("NEUTRAL_FLAG")
    if e.get("status") != "SCHEDULED" or not start or not cutoff or cutoff >= start:
        issues.append("PREGAME_WINDOW")
    if e.get("settlement") not in SETTLEMENTS[league]:
        issues.append("SETTLEMENT")
    if league in ("CBB", "FBS", "FCS"):
        expected = "MENS_D1" if league == "CBB" else league
        if any(e.get(f"{s}_division") != expected for s in ("home", "away")):
            issues.append("DIVISION_PAIR")
    if league == "CBB" and (not start or _instant(e.get("ncaa_tip")) != start):
        issues.append("TIP_RECONCILIATION_REQUIRED")
    if league in ("FBS", "FCS", "NFL"):
        week, source_week = e.get("week"), e.get("schedule_week")
        if (type(week) is not int or type(source_week) is not int or
                week != source_week or week < (2 if league == "FBS" else 1)):
            issues.append("WEEK_SCOPE")
        season = e.get("season_type")
        if league == "NFL":
            expected = {"REGULAR": "REGULAR_SEASON_WITH_TIE",
                        "POSTSEASON": "POSTSEASON_NO_TIE"}
            if season not in ("REGULAR", "POSTSEASON") or e.get("settlement") != expected[season]:
                issues.append("NFL_TIE_RULE")
        elif season != "REGULAR":
            issues.append("POSTSEASON_OUTSIDE_PROFILE")
    return issues


def _personnel(team, league, seen):
    issues = []
    players = team.get("players")
    if not isinstance(players, list) or not players:
        return ["ROSTER_MISSING"]
    active = {}
    minutes = []
    for p in players:
        if not isinstance(p, dict) or not _id(p.get("id")):
            issues.append("PLAYER_ID")
            continue
        pid = p["id"]
        if pid in seen:
            issues.append("DUPLICATE_PLAYER")
        seen.add(pid)
        status = p.get("status")
        if status not in ("IN", "OUT"):
            issues.append("UNRESOLVED_STATUS")
        if status == "IN":
            active[pid] = p
        if league in MINUTES:
            m = p.get("minutes")
            if (not _number(m) or not 0 <= m <= MINUTES[league] or
                    (m > 0 and (status != "IN" or not _id(p.get("role"))))):
                issues.append("PLAYER_MINUTES_OR_ROLE")
            else:
                minutes.append(m)
    if league in MINUTES:
        if not math.isclose(math.fsum(minutes), 5 * MINUTES[league], rel_tol=0, abs_tol=1e-6):
            issues.append("ROTATION_MINUTES")
    if league in ("NFL", "FBS", "FCS", "NHL", "MLB"):
        role = "G" if league == "NHL" else "P" if league == "MLB" else "QB"
        starter = team.get("starter_id")
        if not _id(starter) or active.get(starter, {}).get("role") != role:
            issues.append("STARTER_NOT_BOUND")
        elif league == "MLB":
            pitcher = active[starter]
            quality, workload = pitcher.get("runs_per_nine"), pitcher.get("pitch_limit")
            if not _number(quality) or quality < 0 or type(workload) is not int or workload <= 0:
                issues.append("PITCHER_QUALITY_WORKLOAD")
        if league != "MLB":
            backup = team.get("backup_id")
            if not _id(backup) or backup == starter or active.get(backup, {}).get("role") != role:
                issues.append("BACKUP_NOT_BOUND")
        units = {"NHL": ("SKATER",), "NFL": ("OL", "DEF")}.get(league, ())
        if any(not any(p.get("role") == unit for p in active.values()) for unit in units):
            issues.append("POSITION_COVERAGE")
    if league in ("MLB", "MLS"):
        lineup = team.get("lineup")
        size = 9 if league == "MLB" else 11
        if (not isinstance(lineup, list) or len(lineup) != size or
                any(not _id(k) or k not in active for k in lineup) or len(set(lineup)) != size):
            issues.append("LINEUP")
        elif league == "MLS" and sum(active[k].get("role") == "GK" for k in lineup) != 1:
            issues.append("GOALKEEPER")
    return issues


def validate_event(event, *, receipt_pins=None, fit_sha256=None, max_age_seconds=None):
    """Check one JSON event against independent policy inputs. Never assert USED."""
    e = event if isinstance(event, dict) else {}
    league = e.get("league")
    if not _id(league) or league not in SETTLEMENTS:
        return _report(["UNKNOWN_LEAGUE"], ["NO_PROFILE"])
    start, cutoff = _instant(e.get("start")), _instant(e.get("cutoff"))
    structure = _structure(e, league, start, cutoff)
    availability = []
    if (not _digest(fit_sha256) or e.get("availability_fit_sha256") != fit_sha256
            or e.get("fit_league") != league):
        availability.append("AVAILABILITY_FIT_UNBOUND")
    budget_ok = _number(max_age_seconds) and max_age_seconds > 0
    if not budget_ok:
        availability.append("FRESHNESS_POLICY_MISSING")
    pins = receipt_pins if isinstance(receipt_pins, dict) else {}
    seen = set()
    for side in ("home", "away"):
        team = e.get(side)
        if not isinstance(team, dict):
            availability.append(f"{side}.RECEIPT_MISSING")
            continue
        errors = []
        try:
            valid = _digest(pins.get(side)) and receipt_digest(team) == pins[side]
        except (TypeError, ValueError, OverflowError, RecursionError):
            valid = False
        if not valid:
            errors.append("RECEIPT_DIGEST")
        if (not _id(team.get("source")) or team.get("league") != league or
                not _id(team.get("event_id")) or team.get("event_id") != e.get("event_id") or
                not _id(team.get("team_id")) or team.get("team_id") != e.get(side + "_id")):
            errors.append("RECEIPT_BINDING")
        observed = _instant(team.get("observed"))
        retrieved = _instant(team.get("retrieved"))
        if not observed or not retrieved or not cutoff or not observed <= retrieved <= cutoff:
            errors.append("RECEIPT_CHRONOLOGY")
        elif budget_ok and (cutoff - observed).total_seconds() > max_age_seconds:
            errors.append("AVAILABILITY_STALE")
        errors.extend(_personnel(team, league, seen))
        availability.extend(f"{side}.{reason}" for reason in dict.fromkeys(errors))
    return _report(structure, availability)


def _report(structure, availability):
    return {"structure": "HOLD" if structure else "CONSISTENT",
            "availability": "HOLD" if availability else "CONSISTENT",
            "structure_issues": structure, "availability_issues": availability,
            "feature_use": "UNVERIFIED", "execution": "NOT_RUN",
            "action_authority": False}
