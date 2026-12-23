"""Independent schedule and retrospective availability inventory tests."""
import datetime as dt
import json
from pathlib import Path
import shutil

import pytest

from scripts import source_wnba_recovery as w


def _season(year=2026):
    # Two synthetic games per date, balanced over 15 clubs.
    clubs = [dict(teamId=100+i, teamTricode="AA"+chr(65+i), teamCity="City",
                  teamName=str(i)) for i in range(15)]
    blocks = []
    for i in range(330 if year==2026 else 375):
        date = dt.date(year, 1, 1) + dt.timedelta(days=i//2)
        start = dt.datetime.combine(date, dt.time(22), w.ET)
        road, home = clubs[i%15], clubs[(i+2)%15]
        game = dict(gameId=f"102{year%100:02d}{i:05d}",
                    gameCode=f"{date:%Y%m%d}/{road['teamTricode']}{home['teamTricode']}",
                    homeTeam=home, awayTeam=road, gameStatus=3, gameStatusText="Final",
                    postponedStatus="N", seasonType="Regular Season",
                    gameDateTimeUTC=start.astimezone(w.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    gameDateTimeEst=start.strftime("%Y-%m-%dT%H:%M:%SZ"))
        if i%2==0:
            blocks.append(dict(gameDate=f"{date:%m/%d/%Y} 00:00:00", games=[]))
        blocks[-1]["games"].append(game)
    return {"leagueSchedule":dict(seasonYear=str(year),leagueId="10",gameDates=blocks)}


def _raw(data):
    return json.dumps(data).encode()


@pytest.mark.parametrize("year,count", [(2026,330),(2027,375)])
def test_season_census_and_eastern_day(year,count):
    assert w.schedule_url(year) == f"https://www.wnba.com/api/schedule?season={year}&regionId=1"
    data = _season(year)
    blocks = data["leagueSchedule"]["gameDates"]
    blocks[0]["games"][0]["postponedStatus"] = "Y"
    assert sum(len(b["games"]) for b in w.parse_schedule(_raw(data),year)["gameDates"]) == count
    for day, hour in ((dt.date(year,1,1),3),(dt.date(year,5,1),2)):
        events = list(w.schedule_events(_raw(data),day))
        assert len(events)==2
        assert events[0][3] == dt.datetime.combine(day+dt.timedelta(days=1),dt.time(hour),w.UTC)
    blocks[-1]["games"].pop()
    with pytest.raises(ValueError,match="REGULAR_CENSUS"):
        w.parse_schedule(_raw(data),year)


@pytest.mark.parametrize("field,value,error", [
    ("gameDateTimeUTC","2026-01-02T03:00:00","UTC_CLOCK"),
    ("gameDateTimeEst","2026-01-02T03:00:00Z","DATE_OR_CLOCK"),
    ("gameCode","20260101/AAZAAA","MATCHUP"),
    ("gameId","1022600001","GAME_ID"),
    ("seasonType","Preseason","COMPETITION"),
    ("gameStatusText","TBD","UNCONFIRMED_START"),
])
def test_drift_held(field,value,error):
    data = _season()
    data["leagueSchedule"]["gameDates"][0]["games"][0][field] = value
    with pytest.raises(ValueError,match=error):
        list(w.schedule_events(_raw(data),dt.date(2026,1,1)))


def test_season_and_league_identity():
    data = _season()
    with pytest.raises(ValueError,match="LEAGUE_OR_SEASON"):
        w.parse_schedule(_raw(data),2027)
    data["leagueSchedule"]["leagueId"]="00"
    with pytest.raises(ValueError,match="LEAGUE_OR_SEASON"):
        w.parse_schedule(_raw(data),2026)
    with pytest.raises(ValueError,match="UNREVIEWED"):
        w.parse_schedule(_raw(data),2028)


GAME = dict(gameId="1022600286", gameDateTimeUTC="2026-08-26T02:00:00Z",
            seasonType="Regular Season",
            awayTeam=dict(teamId=1611661322,teamCity="Washington",teamName="Mystics",teamTricode="WAS"),
            homeTeam=dict(teamId=1611661317,teamCity="Phoenix",teamName="Mercury",teamTricode="PHX"))


def test_omission_never_carries_another_days_team():
    text = ("08/25/2026  10:00 (ET) WAS@PHX Phoenix Mercury  Player, Test  Out  Injury\n"
            "08/26/2026  10:00 (ET) WAS@PHX Washington Mystics  Player, Test  Available  -")
    rows = list(w._sections(text,GAME))
    assert [r["status"] for r in rows] == ["TEAM_OMITTED","ARCHIVE_SECTION_ONLY"]
    with pytest.raises(ValueError,match="MATCHUP_CLOCK"):
        list(w._sections(text.replace("10:00","09:30"),GAME))


@pytest.mark.skipif(not shutil.which("pdfinfo") or not shutil.which("pdftotext"),reason="Poppler required")
def test_real_retained_incident_replay(tmp_path,monkeypatch):
    base = Path(__file__).resolve().parents[1]/"docs/releases/2026-12-21-recovery"
    pdf = base/"Injury-Report_2026-08-25_09_45PM.pdf"
    monkeypatch.setattr(w,"parse_schedule",lambda raw, year: {"gameDates":[{"games":[GAME]}]})
    monkeypatch.setattr(w,"_download",lambda url: pdf.read_bytes() if url.endswith(".pdf") else b"schedule")
    folder = tmp_path/"evidence"
    report = w.archive(folder)
    assert report["counts"] == {"ARCHIVE_SECTION_ONLY":1,"TEAM_OMITTED":1}
    assert not report["ordinal_bindings"] and report["credited_units"] == 0
    assert not any(report[k] for k in ("grading_eligible","forecast_input","action_authority"))
    monkeypatch.setattr(w,"_download",lambda _: pytest.fail("network on replay"))
    assert w.archive(folder,verify=True)==report
    (folder/pdf.name).write_bytes(pdf.read_bytes()+b"altered")
    with pytest.raises(ValueError,match="SOURCE_RECEIPT"):
        w.archive(folder,verify=True)
