from datetime import date, datetime, timezone
from io import BytesIO
import time
import pandas as pd
import pytest
from scripts.stage_diagnostics import StageFailure
from scripts.prepare_cfb_current import pending_window
from scripts import cfb_slate_sources as cfb


def test_future_bowls_do_not_select_this_slates_arm():
    now = datetime(2026,12,13,9,tzinfo=timezone.utc)
    current = pd.DataFrame(dict(kick=pd.to_datetime(["2026-12-14T07:59Z","2026-12-14T08:00Z","2026-12-15T22:30Z"]),
                                completed=[False]*3,week=[15,1,1]))
    assert pending_window(current,now).week.min() == 1
    assert pending_window(current,now,now.date()).week.tolist() == [15]
    assert pending_window(current.iloc[1:],now,now.date()).empty
    with pytest.raises(ValueError):
        pending_window(current,now,date(2026,12,15))


def test_command_failure_evidence():
    e = StageFailure("prepare_cfb_current",-9,time.monotonic(),BytesIO(b"token=X\nhttps://example.org\nFailure"))
    assert e.diagnostic["signal"] == 9
    assert e.diagnostic["stderr_tail"] == "Failure"
    assert e.diagnostic["cause"] == "UNDETERMINED"


def test_cross_subdivision_membership_and_refusal():
    assert cfb.members({"id":81,"children":[{"standings":{"entries":[{"team":{"id":"4"}}]}}]},81) == {"4"}
    with pytest.raises(ValueError):
        cfb.members({"id":80},81)


def test_delivery_requires_exact_scheduled_artifact_and_time():
    from scripts.forecast_control_audit import delivery
    d = date(2026,12,13)
    t = datetime(2026,12,13,16,7,tzinfo=timezone.utc)
    r = dict(id=10, event="schedule", head_branch="main", run_attempt=2, created_at="2026-12-13T12:20Z")
    a = dict(id=9, name="daily-card-2026-12-13-10-2", size_in_bytes=12, expired=False,
             digest="sha256:"+"0"*64, created_at="2026-12-13T16:00Z")
    def check(*items):
        return delivery(d,t,[r],lambda _:items)
    assert check()["status"] == "DELIVERY_MISSING"
    assert check(a,a)["distinct_artifacts"] == 1
    assert check(a)["status"] == "ARTIFACT_ON_TIME"
    assert check(dict(a,created_at="2026-12-13T16:01Z"))["status"] == "DELIVERY_LATE"
    for invalid in [dict(a,expired=True),dict(a,name=a["name"][:-1]+"1"),dict(a,digest=None)]:
        assert check(invalid)["status"] == "DELIVERY_MISSING"
    assert delivery(d,t,[dict(r,event="workflow_dispatch")],lambda _:[a])["first"] is None


def test_snapshot_rejects_wrong_day_and_modified_member(tmp_path):
    import json
    from scripts.daily_snapshot import digest, restore
    from datetime import timedelta
    src, dest = tmp_path/"input", tmp_path/"output"
    src.mkdir()
    now = datetime(2026,12,13,9,tzinfo=timezone.utc)
    name = "mbb_schedule_2027.parquet"
    (src/name).write_bytes(b"test")
    url = "https://raw.githubusercontent.com/sportsdataverse/hoopR-mbb-data/"+"a"*40+"/mbb/schedules/parquet/"+name
    manifest = src/"manifest.json"
    manifest.write_text(json.dumps(dict(date="2026-12-13",season=2027,captured_at_utc=now.isoformat(),
        entries=[dict(kind="history",file=name,url=url,sha256=digest(src/name),retrieved_at_utc=now.isoformat())])))
    pin = digest(manifest)
    (src/"history-ref.json").write_text(json.dumps(dict(sha="a"*40,source_manifest_sha256=pin,
        url="https://github.com/sportsdataverse/hoopR-mbb-data.git",ref="refs/heads/main",observed_at_utc=now.isoformat())))
    for day,at,sha in [("2026-12-12",now,pin),("2026-12-13",now+timedelta(hours=7),pin),("2026-12-13",now,"0"*64)]:
        with pytest.raises(ValueError):
            restore(src,dest,day,sha,at)
    restore(src,dest,"2026-12-13",pin,now)
    assert (dest/name).read_bytes()==b"test"
    (src/name).write_bytes(b"edit")
    with pytest.raises(ValueError,match="MEMBER"):
        restore(src,tmp_path/"edited","2026-12-13",pin,now)


def test_nfl_sunday_denominator_and_original_weekly_pins():
    from scripts.daily_nfl_recovery import CODE_PINS
    from models.nfl.contextual.weekly_state import code_identity
    from scripts.nfl_contract_products import scheduled_ids
    assert code_identity() == CODE_PINS
    times = {"evening":"2026-12-14T01:20Z","monday":"2026-12-15T01:15Z",
             "prior":"2026-12-13T07:59Z","late":"2026-12-14T07:59Z",
             "midnight":"2026-12-14T08:00Z"}
    events = {eid:{"start_time_utc":v} for eid,v in times.items()}
    assert scheduled_ids(events, "2026-12-13") == {"evening","late"}


def test_source_paragraph_cannot_consume_next_teams_players():
    from scripts.nfl_official_status import decode
    url="https://www.nfl.com/news/nfl-week-14-injury-report-2026-season"
    issued="2026-12-12T21:31:00Z"
    html=(f'<link rel="canonical" href="{url}"><time dateTime="{issued}"></time>'
          '<h3>BENGALS</h3><p>No injury designations.</p>'
          '<h3>CHARGERS</h3><ul><li>OUT: G One Player (foot), Edge Other Player (knee)</li></ul>'
          '<h3>RAMS</h3><ul><li>QUESTIONABLE: DE <a href="/players/test-name">Test Name</a></li></ul>')
    def parse(team, body=html):
        return decode(body.encode(),team,{"week":14,"season":2026},url,issued)
    assert parse("CIN") == []
    assert [x["position"] for x in parse("LAC")] == ["G","EDGE"]
    assert parse("LA")[0]["full_name"] == "Test Name"
    with pytest.raises(ValueError, match="OFFICIAL_TEAM_SECTION"):
        parse("CIN",html.replace("No injury designations.", "TBD"))
    with pytest.raises(ValueError, match="UNPARSED_PLAYER"):
        parse("LA",html.replace("/players/", "/news/"))
