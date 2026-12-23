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
            or daily.validate_date(day, clock).year != _SEASON):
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
