import datetime as dt
import json
from urllib.error import HTTPError

import pytest
from scripts import source_wnba_pregame as live

CLOCK=dt.datetime(2026,8,25,17,48,tzinfo=dt.timezone.utc)
GAME=dict(gameId="1",gameDateTimeUTC="2026-08-25T23:00Z",
          homeTeam=dict(teamId=2,teamTricode="WAS",teamCity="Washington",teamName="Mystics"),
          awayTeam=dict(teamId=1,teamTricode="NYL",teamCity="New York",teamName="Liberty"))
TEXT="08/25/2026 07:00 (ET) NYL@WAS New York Liberty Player A Out illness\nWashington Mystics NOT YET SUBMITTED"
BINDING=dict(schedule_sha256="a"*64,producer="test",date_pt="2026-08-25")


def pdf(monkeypatch):
    monkeypatch.setattr(live.w,"_pdf_text",lambda raw,slot:(TEXT,slot.astimezone(dt.timezone.utc).isoformat()))


def test_clock_and_omissions(monkeypatch):
    pdf(monkeypatch)
    first,previous=live.editions(CLOCK)
    assert previous < first < CLOCK and first.minute==45
    morning=live.editions(CLOCK.replace(hour=9))[0]
    assert morning.day==24 and morning.hour==21
    with pytest.raises(ValueError,match="UTC_REQUIRED"):
        live.editions(CLOCK.replace(tzinfo=None))
    rows=live.sections(b"a",first,CLOCK,GAME)
    assert [r["section_status"] for r in rows]==["NAMED_SECTION_REVIEW_REQUIRED","NOT_SUBMITTED"]
    with pytest.raises(ValueError,match="WINDOW"):
        live.sections(b"a",first,live.w._start(GAME),GAME)
    with pytest.raises(ValueError,match="MATCHUP_CLOCK"):
        live.sections(b"a",first,CLOCK,dict(GAME,gameDateTimeUTC="2026-08-25T23:15Z"))
    with pytest.raises(ValueError,match="WINDOW"):
        live.sections(b"a",first-dt.timedelta(days=1),CLOCK,GAME)


def test_replay_bytes_and_binding(tmp_path,monkeypatch):
    pdf(monkeypatch)
    path=tmp_path/"evidence"
    first,previous=live.editions(CLOCK)
    name=first.strftime(live.FORMAT)
    path.mkdir()
    raw=b"test"
    (path/name).write_bytes(raw)
    expected=dict(schema="research.wnba_prospective_reports.v1",at_utc=CLOCK.isoformat(),binding=BINDING,
        events={"1":live.sections(raw,first,CLOCK,GAME)},
        documents=[dict(name=name,url=live.w._ARCHIVE+name,sha256=live.sha256(raw).hexdigest(),
                        retrieved_utc=CLOCK.isoformat())],
        team_sections={"NAMED_SECTION_REVIEW_REQUIRED":1,"NOT_SUBMITTED":1},
        historical_slots=[],credited_units=0,numerical_model_use=False,action_authority=False)
    assert live.collect(path,[GAME],CLOCK,BINDING,saved=expected)==expected
    with pytest.raises(ValueError,match="REPORT_REPLAY"):
        live.collect(path,[GAME],CLOCK,{},saved=expected)
    (path/name).write_bytes(b"changed")
    with pytest.raises(ValueError,match="REPORT_REPLAY"):
        live.collect(path,[GAME],CLOCK,BINDING,saved=expected)


@pytest.mark.parametrize("code,count",[(403,1),(404,2)])
def test_only_missing_edition_allows_previous(tmp_path,monkeypatch,code,count):
    def missing(url):
        raise HTTPError(url,code,"unavailable",None,None)
    monkeypatch.setattr(live.w,"_download",missing)
    path=tmp_path/"capture"
    report=live.collect(path,[GAME],CLOCK,BINDING)
    assert len(report["documents"])==count and report["events"]["1"]["hold"]=="NO_REPORT"
    saved=json.loads((path/"report.json").read_bytes())
    assert live.collect(path,[GAME],CLOCK,BINDING,saved=saved)==report
    assert not report["historical_slots"] and not report["credited_units"]
    assert not live.collect(tmp_path/"elapsed",[GAME],live.w._start(GAME),BINDING)["documents"]
