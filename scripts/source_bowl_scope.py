"""Classify an existing CFB producer veto. Never skip replay or authorize a forecast."""
from datetime import timedelta
from pathlib import Path

from pipelines.cards import selection
from scripts import daily_card_workflow as daily
from scripts import daily_cfb_scope as scope

_SEASON = 2026
_HOLDS = {
    "CFB_POSTSEASON_WEEK_RESET_HOLD: no approved bowl arm",
    "CFB_POSTSEASON_HOLD: regular-season weekly state cannot score bowls",
}
_PROFILES = {
    "cfb:winner": (2, "FBS_VS_FBS_WEEK2_PLUS", "cfb.fbs.elo_form_logit_ridge.v1_0.shadow"),
    "cfb:winner:week1": (1, "FBS_VS_FBS_WEEK1", "cfb.fbs.elo_context_logit.v1_0.week1_shadow"),
}


def _policy():
    catalog = daily.read(selection.CATALOG)
    if {k for k in catalog["profiles"] if k.startswith("cfb:")} != set(_PROFILES):
        return None
    for key, (week, expected, model) in _PROFILES.items():
        profile = selection.select("cfb", week=week, division="FBS_VS_FBS", catalog=catalog)
        if (profile["profile"], profile["scope"], profile["default_model_id"]) != (key, expected, model):
            return None
    return {"catalog_sha256": daily.digest(selection.CATALOG),
            "registered_profiles": {k: v[2] for k, v in _PROFILES.items()}}


def _slate(records, day, now):
    """Mirror the producer's open seven-day interval, checking the whole PT slate too."""
    scheduled, pending, ids, pairings = [], [], set(), set()
    for row in records:
        start = daily.instant(row["start_date"])
        eid = row["game_id"]
        pair = (row["home_id"], row["away_id"], start)
        if (row["season"] != _SEASON or type(row["week"]) is not int or row["week"] < 1
                or not all(type(i) is int and i > 0 for i in (eid, *pair[:2]))
                or pair[0] == pair[1] or eid in ids or pair in pairings
                or row["start_time_tbd"] is not False or type(row["completed"]) is not bool
                or (row["completed"] and start >= now)):
            return None
        ids.add(eid)
        pairings.add(pair)
        today = start.astimezone(daily.PACIFIC).date().isoformat() == day
        upcoming = not row["completed"] and now < start < now + timedelta(days=7)
        if not (today or upcoming):
            continue
        if (row["season_type"] != "postseason" or row["home_division"] != "fbs"
                or row["away_division"] != "fbs"
                or not all(isinstance(row[k], str) and row[k].strip() for k in ("home_team", "away_team"))):
            return None
        if today:
            scheduled.append(dict(event_id="CFB:" + str(eid), home=row["home_team"], away=row["away_team"],
                                  start_time_utc=start.isoformat(), week=row["week"],
                                  prestart=now < start))
        if upcoming:
            pending.append(eid)
    if not pending:
        return None
    return {"season": _SEASON, "slate_date_pt": day, "evaluated_at_utc": now.isoformat(),
            "source_rows": len(ids), "slate_events": scheduled, "slate_event_count": len(scheduled),
            "slate_prestart_count": sum(event["prestart"] for event in scheduled),
            "pending_7d_event_ids": pending, "pending_7d_count": len(pending)}


def diagnose(recovery: Path, day: str, exc: ValueError, *, clock=None):
    """Called only from except ValueError around prepare(recovery, packages).

    Return None to re-raise the original veto. A recognized hold remains a failed
    stage. Invalid original evidence raises a distinct producer validation error.
    """
    if type(exc) is not ValueError or str(exc) not in _HOLDS:
        return None
    from scripts import cfb_event_pins, prepare_cfb_current

    # In particular, a subprocess EXIT_1 or a string copied into a receipt is
    # insufficient. The original historical feature replay must reach this gate.
    tb = exc.__traceback__
    expected = prepare_cfb_current.prepare.__code__
    while tb:
        frame = tb.tb_frame
        code = frame.f_code
        if code is expected or (frame.f_globals.get("__name__") == "__main__"
                                and frame.f_globals.get("prepare") is not None
                                and getattr(frame.f_globals["prepare"], "__code__", None) is code
                                and Path(code.co_filename).resolve() == Path(expected.co_filename).resolve()
                                and code.co_code == expected.co_code):
            break
        tb = tb.tb_next
    if not tb or not tb.tb_next or tb.tb_next.tb_next or (
            tb.tb_next.tb_frame.f_code is not cfb_event_pins.check_week_scope.__code__):
        return None
    local = tb.tb_frame.f_locals
    recovery = Path(recovery)
    now = local["now"]
    clock = daily.instant(clock or daily.now())
    if (local["source"] != recovery or not now <= clock <= now + scope.TTL
            or scope.season(daily.validate_date(day, clock)) != _SEASON):
        return None
    daily.validate_date(day, now)
    context = scope._context()
    report, start, created, binding = scope._bundle(recovery, "recovery", day, now, context)
    sources = [s for s in report["binary_sources"] if s["name"] == "cfb_current.parquet"]
    scope._require(len(sources) == 1, "ONE_CURRENT_SEASON_SOURCE_REQUIRED")
    source = sources[0]
    path = daily.inside(recovery, "binary/cfb_current.parquet")
    url = ("https://raw.githubusercontent.com/sportsdataverse/cfbfastR-data/main/"
           f"schedules/parquet/cfb_schedules_{_SEASON}.parquet")
    scope._require(source["status"] == "CAPTURED" and source["url"] == url
                   and source["path"] == "binary/cfb_current.parquet" and source["sha256"] == daily.digest(path)
                   and source.get("expected_sha256") in (None, source["sha256"])
                   and start <= scope._fresh(source["retrieved_at_utc"], now) <= created, "BOWL_SOURCE")
    import pandas as pd

    frame = pd.read_parquet(path)
    if not frame.equals(local["current"].drop(columns=["kick"])):
        return None
    slate = _slate(frame.to_dict("records"), day, now)
    if not slate or slate["pending_7d_event_ids"] != local["pending"].game_id.tolist():
        return None
    policy = _policy()
    if not policy:
        return None
    detail = dict(slate, **policy, source=source, recovery_artifact_binding=binding,
                  historical_feature_rows_replayed=len(local["recovered"]),
                  check_sha256=daily.digest(Path(cfb_event_pins.__file__)),
                  producer_sha256=daily.digest(Path(prepare_cfb_current.__file__)),
                  original_gate=str(exc), independent_full_slate_census_verified=False)
    return dict(status="BLOCKED_OR_FAILED", reason="MODEL_NOT_APPROVED:" + str(exc).split(":")[0],
                absence_class="MODEL_NOT_APPROVED", scope="CFB_FBS_POSTSEASON", bowl_scope=detail,
                native_forecast_count=0, verified_event_ids=[], qualification="NO_PICK",
                publication_eligible=False, registration_eligible=False, official_release=False,
                action_authority=False, official_units=0)


def _priors(records, team, captured):
    """Trace unadjusted regular-season PF/PA from this capture only."""
    import math
    scores = []
    for row in records:
        if row["season_type"] != "regular" or team not in (row["home_id"], row["away_id"]):
            continue
        points = row["home_points"], row["away_points"]
        if (row["completed"] is not True or daily.instant(row["start_date"]) >= captured
                or any(type(x) not in (float, int) or not math.isfinite(x) or not 0 <= x <= 999
                       or x != int(x) for x in points) or points[0] == points[1]):
            return None
        pf, pa = points if team == row["home_id"] else points[::-1]
        scores.append((row["game_id"], int(pf), int(pa)))
    if not scores:
        return None
    return dict(game_ids=[s[0] for s in scores], games=len(scores),
                points_for=sum(s[1] for s in scores) / len(scores),
                points_allowed=sum(s[2] for s in scores) / len(scores))


def _matches(row, rec):
    """A single scoreboard row cannot override team orientation or venue."""
    if not rec:
        return False
    try:
        event = rec["event"]
        comp, = event["competitions"]
        teams = comp["competitors"]
        start = daily.instant(row["start_date"])
        return (str(row["game_id"]) == event["id"] == comp["id"]
                and event["season"]["year"] == _SEASON and event["season"]["type"] == 3
                and daily.instant(event["date"]) == daily.instant(comp["date"]) == start
                and daily.instant(rec["retrieved_at_utc"]) < start
                and comp["timeValid"] is True and comp["dateValid"] is True
                and all(x["status"]["type"]["name"] == "STATUS_SCHEDULED"
                        and x["status"]["type"]["state"] == "pre"
                        and x["status"]["type"]["completed"] is False for x in (event, comp))
                and len(teams) == 2
                and {t["homeAway"]: t["id"] for t in teams} ==
                    {"home": str(row["home_id"]), "away": str(row["away_id"])}
                and type(row["neutral_site"]) is bool and row["neutral_site"] is comp["neutralSite"]
                and type(row["venue_id"]) is int and row["venue_id"] > 0
                and str(row["venue_id"]) == comp["venue"]["id"])
    except (KeyError, TypeError, ValueError):
        return False


def _readiness(recovery, operational, detail):
    """Offline input inventory, never a training row, model output or authority."""
    import pandas as pd
    from scripts import cfb_bowl_research as experiment

    day, clock = detail["slate_date_pt"], daily.instant(detail["evaluated_at_utc"])
    source = detail["source"]
    path = daily.inside(recovery, "binary/cfb_current.parquet")
    scope._require(daily.digest(path) == source["sha256"], "BOWL_SOURCE_DRIFT")
    records = pd.read_parquet(path).to_dict("records")
    slate = _slate(records, day, clock)
    scope._require(slate and all(v == detail[k] for k, v in slate.items()), "BOWL_SLATE_DRIFT")
    by_id = {"CFB:" + str(r["game_id"]): r for r in records}
    captured = daily.instant(source["retrieved_at_utc"])
    _, start, created, binding = scope._bundle(operational, "operational", day, clock, scope._context())
    requests, events = daily.captured_schedule(operational, "cfb", day, clock)
    for r in requests:
        scope._require(r["url"] == r["final_url"] and r["parse_status"] == "JSON_PARSED"
                       and start <= daily.instant(r["requested_at_utc"]) <= daily.instant(r["retrieved_at_utc"]) <= created
                       and r["raw_path"] == "raw/" + r["raw_sha256"] + ".json", "BOWL_SCOREBOARD")
    rows = []
    for event in detail["slate_events"]:
        row = by_id[event["event_id"]]
        rec = events.get(str(row["game_id"]))
        item = dict(event, home_id=row["home_id"], away_id=row["away_id"],
                    venue_id=row.get("venue_id"), neutral_site=row.get("neutral_site"),
                    scoreboard_sha256=rec and rec["source_sha256"],
                    scoreboard_retrieved_utc=rec and rec["retrieved_at_utc"],
                    regular_season_priors=None)
        rows.append(item)
        if not event["prestart"]:
            item["status"] = "ELAPSED"
        elif not _matches(row, rec):
            item["status"] = "SCHEDULE_CONFLICT" if rec else "MISSING_SCOREBOARD_EVENT"
        elif row["neutral_site"] is not True:
            item["status"] = "NON_NEUTRAL_UNSUPPORTED"
        elif not isinstance(row.get("notes"), str) or "bowl" not in row["notes"].casefold():
            item["status"] = "BOWL_IDENTITY_UNCONFIRMED"
        else:
            item["bowl_label"] = row["notes"]
            priors = {str(t): _priors(records, t, captured) for t in (row["home_id"], row["away_id"])}
            if all(priors.values()):
                item.update(status="SCORING_PRIORS_ONLY", regular_season_priors=priors)
            else:
                item["status"] = "REGULAR_SEASON_PRIORS_INCOMPLETE"
    from scripts import source_bowl_personnel
    personnel = source_bowl_personnel.inventory(recovery, detail, rows)
    return dict(events=rows, personnel_inventory=personnel, operational_binding=binding, schedule_sha256=source["sha256"],
                schedule_retrieved_utc=source["retrieved_at_utc"], evaluated_utc=clock.isoformat(),
                scoreboard_sources=[{k: r[k] for k in ("url", "raw_sha256", "retrieved_at_utc")} for r in requests],
                scoreboard_only_ids=sorted(i for i, rec in events.items()
                    if daily.instant(rec["event"]["date"]).astimezone(daily.PACIFIC).date().isoformat() == day
                    and "CFB:" + i not in by_id),
                research_model=experiment.MODEL, prior_bowl_fit_floor=experiment.MIN_TRAIN,
                required_unbound_inputs=["verified_optouts", "verified_portal", "verified_starting_qb",
                                         "absent_snap_shares", "historical_pregame_bowl_training_packets"],
                numerical_model_use=False, model_approval=False)


def retain_readiness(recovery, operational, packages, hold):
    """An auxiliary source failure must not overwrite the producer's verified veto."""
    path = packages / "bowl-readiness.json"
    try:
        detail = _readiness(recovery, operational, hold["bowl_scope"])
        detail["status"] = "INVENTORIED"
    except (ValueError, KeyError, TypeError, OSError, AttributeError) as exc:
        detail = dict(status="INPUTS_UNVERIFIED", reason=str(exc)[:160])
    detail.update(schema="research.cfb_bowl_readiness.v1", gate=hold["reason"],
                  hold_sha256=daily.digest(packages / "bowl-hold.json"),
                  forecast_count=0, registration_eligible=False, action_authority=False)
    daily.write(path, detail)
    return dict(status=detail["status"], sha256=daily.digest(path),
                scoring_priors_only=sum(e["status"] == "SCORING_PRIORS_ONLY" for e in detail.get("events", [])))
