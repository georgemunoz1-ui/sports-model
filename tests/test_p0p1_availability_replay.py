"""Offline NBA/NHL replay tests. No fitting, inference or acquisition."""
import json

import pytest
from models.current import availability
from scripts import research_coverage_readback as rb


def trial(root, *, league="nba", player_date="2027-01-19T19:59:59Z",
          claimed="AVAILABILITY_STALE", retrieved="2027-01-20T16:00Z", tamper=False):
    stage = root / "availability"
    event = dict(event_id=league.upper()+":1", home_id="1", away_id="2",
                 home_team="H", away_team="A", start_time_utc="2027-01-20T20:00Z")
    teams = [dict(homeAway=side, team=dict(id=event[side+"_id"], displayName=event[side+"_team"]))
             for side in ("home", "away")]
    body = dict(header=dict(league=dict(abbreviation=league), id="1",
                            competitions=[dict(date=event["start_time_utc"], competitors=teams,
                                               status=dict(type=dict(state="pre")))]),
                injuries=[dict(team=t["team"], injuries=[dict(athlete=dict(id=str(i)), status="Out",
                                                               date=player_date)])
                          for i, t in enumerate(teams, 1)])
    raw = availability.put(stage, body)
    dest = stage / "raw" / (raw["sha256"]+".json")
    dest.parent.mkdir()
    (stage/raw["path"]).rename(dest)
    raw["path"] = str(dest.relative_to(stage))
    url = f"https://site.api.espn.com/apis/site/v2/sports/{availability.ROUTES[league]}/summary?event=1"
    ref = availability.put(stage, dict(url=url, final_url=url, http_status=200,
                                       retrieved_at_utc=retrieved, response=raw))
    item = dict(event=event, team_report=ref)
    if claimed:
        item["hold"] = {"reason":claimed}
    bundle = dict(league=league, events={event["event_id"]:item}, evaluated_utc="2027-01-20T17:00Z")
    (stage/"bundle.json").write_text(json.dumps(bundle))
    receipt = dict(stage=league, started_at_utc="2027-01-20T09:00Z", source_bundle="availability/bundle.json")
    if tamper:
        dest.write_text("{}")
    members = {str(p.relative_to(root)):rb.digest(p) for p in root.rglob("*") if p.is_file()}
    blockers = {event["event_id"]:dict(availability_source_hold=claimed)}
    rb.replay_availability_sources(root, receipt, members, [event], blockers)
    return blockers[event["event_id"]]


@pytest.mark.parametrize("league", ["nba", "nhl"])
def test_fresh_capture_cannot_refresh_stale_individual_dates(tmp_path, league):
    result = trial(tmp_path, league=league)
    assert result["availability_replay"] == "REFUSAL_REPRODUCED"
    assert result["availability_capture_expired"] is False
    assert result["availability_statuses_expired_at_start"] == 2
    assert result["availability_used"] is False


def test_exact_24h_boundary_is_only_source_verification(tmp_path):
    result = trial(tmp_path, player_date="2027-01-19T20:00:00Z", claimed=None)
    assert result["availability_replay"] == "SOURCE_VERIFIED_ONLY"
    assert not result["availability_used"]
    assert result["availability_statuses_expired_at_start"] == 0


def test_aged_capture_is_distinct_from_aged_status(tmp_path):
    result = trial(tmp_path, player_date="2027-01-20T09:00Z", retrieved="2027-01-20T10:59:59Z")
    assert result["availability_capture_expired"]
    assert result["availability_statuses_expired_at_start"] == 0


@pytest.mark.parametrize("args,reason", [
    (dict(claimed=None), "HOLD_REPORT_REPLAY"),
    (dict(claimed="AVAILABILITY_MISSING"), "HOLD_REPORT_REPLAY"),
    (dict(tamper=True), "HOLD_REFERENCE_HASH"),
    (dict(retrieved="2027-01-20T17:00:01Z"), "HOLD_REPORT_CLOCK"),
])
def test_misreported_source_or_unbound_body(tmp_path, args, reason):
    with pytest.raises(ValueError, match=reason):
        trial(tmp_path, **args)


def test_no_silent_deletion_of_an_entire_fixture(tmp_path):
    bundle = {"events": {}, "evaluated_utc":"2027-01-20T16:00Z"}
    p = tmp_path/"bundle.json"
    p.write_text(json.dumps(bundle))
    receipt = dict(source_bundle=p.name, started_at_utc="2027-01-20T15:00Z", stage="nhl")
    event = dict(event_id="NHL:1", start_time_utc="2027-01-20T18:00Z")
    with pytest.raises(ValueError, match="HOLD_MISSING_CAPTURE_UNREPORTED"):
        rb.replay_availability_sources(tmp_path, receipt, {p.name:rb.digest(p)}, [event], {})
