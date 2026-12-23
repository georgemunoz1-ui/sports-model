"""Synthetic captures exercise admission and unchanged registered adapters, not accuracy."""
import datetime as dt
from hashlib import sha256
import json
from pathlib import Path

import pytest

from scripts import capture_source_schedules as capture
from scripts import generate_card_force as producer
from scripts import source_model_enrichment as gate
from tests.semantic_identity_fixtures import package

DAY = "2026-09-23"
DATE = dt.date.fromisoformat(DAY)
AT = "2026-09-23T17:00:00Z"
START = "2026-09-23T20:00:00Z"


def h(data):
    return sha256(data).hexdigest()


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(data))
    return h(path.read_bytes())


def fixture(tmp_path, monkeypatch, league="nba", *, time=AT, neutral=False, tip=START, posted=True):
    monkeypatch.setattr(gate, "_now", lambda: capture.clock(AT))
    monkeypatch.setattr(producer, "now_utc", lambda: capture.clock(AT))
    p = package(league)
    p["captured_at_utc"] = p["source_fetches"][0]["fetched_at_utc"] = AT
    e = p["events"][0]
    e["event_id"] = league.upper()+":22"
    if league == "nba":
        e.update(home_team="Phoenix Suns", away_team="LA Clippers")
        data = dict(gameId="1001", homeTeam=dict(teamId=50, teamTricode="PHX"),
                    awayTeam=dict(teamId=22, teamTricode="LAC"), gameTimeUtc=tip,
                    gameStatus=1 if posted else 2, isNeutral=neutral)
        props = dict(selectedDate=DAY, gameCardFeed=dict(modules=[dict(cards=[dict(cardData=data)])]))
        raw = ('<script id="__NEXT_DATA__">'+json.dumps(dict(props=dict(pageProps=props)))+'</script>').encode()
    elif league == "nhl":
        e.update(home_team="New York Rangers", away_team="New York Islanders")
        game = dict(id=987, homeTeam=dict(id=3, abbrev="NYR"), awayTeam=dict(id=2, abbrev="NYI"),
                    gameState="FUT", gameScheduleState="OK", startTimeUTC=tip, neutralSite=neutral)
        raw = json.dumps(dict(currentDate=DAY, games=[game])).encode()
    elif league == "wnba":
        game = dict(gameId=22, gameStatus=1, gameDateTimeUTC=tip,
                    awayTeam=dict(teamId=10, teamTricode="AWAY"), homeTeam=dict(teamId=20, teamTricode="HOME"))
        raw = json.dumps(dict(leagueSchedule=dict(seasonYear=2026, gameDates=[dict(games=[game])]))).encode()
    elif league == "mlb":
        for s in gate.SIDES:
            e[s+"_pitcher_id"] = int(e[s+"_pitcher_id"])
        game = dict(gamePk=22, gameDate=tip, status=dict(abstractGameState="Preview", detailedState="Scheduled"),
                    teams=dict(home=dict(team=dict(id=1, name="HOME"), probablePitcher=dict(id=1)),
                               away=dict(team=dict(id=2, name="AWAY"), probablePitcher=dict(id=2 if posted else 4))))
        raw = json.dumps(dict(dates=[dict(games=[game])])).encode()
    lg = league.upper()
    native, scan = tmp_path/"native", tmp_path/"scan"
    write(native/league/"package.json", p)
    path = scan/"schedule"
    path.mkdir(parents=True)
    (path/(lg+".raw")).write_bytes(raw)
    url = capture.routes(DATE)[lg]
    source = dict(url=url, final_url=url, http=200, status="PARSED", date_et=DAY, historical_only=False,
                  file=lg+".raw", retrieved_utc=time, sha256=h(raw), league=lg, events=capture.parse(raw, lg, DATE))
    report = dict(schema="research.source_schedules.v1", forecast_input=False, sources=[source],
                  parser_sha256=h(Path(capture.__file__).read_bytes()))
    stage = dict(parser_matches=True, report_sha256=write(path/"report.json",report))
    write(scan/"scan.json", dict(date_et=DAY, stages=dict(schedule=stage), forecast_input=False, action_authority=False))
    return native, scan, league, DAY


@pytest.mark.parametrize("league", ["nba", "nhl", "wnba", "mlb"])
def test_real_adapter_with_and_without_audit(tmp_path,monkeypatch, league):
    args = fixture(tmp_path, monkeypatch, league)
    native, scan, _, _ = args
    gate_report = gate.enrich(*args)
    assert gate_report["status"] == "MATCHED", gate_report
    monkeypatch.setenv("SPORTS_RESEARCH_PACKAGE_DIR",str(native))
    monkeypatch.setenv("SPORTS_INITIAL_BASELINES","1")
    monkeypatch.delenv("SPORTS_OFFICIAL_SCAN_ROOT",raising=False)
    def run(folder):
        monkeypatch.setenv("SPORTS_RESEARCH_DRAW_OUTPUT",str(tmp_path/folder))
        card = producer.generate(DAY, league, AT, 100, None, identity_semantics="market_blind_numeric.v2")
        assert card["forecast_count"] == 1, card["incidents"]
        return card
    old = run("before")
    assert "official_schedule_trace" not in old
    assert gate.verify_inference(gate_report, old)["verified_count"] == 0
    monkeypatch.setenv("SPORTS_OFFICIAL_SCAN_ROOT",str(scan))
    new = run("after")
    assert gate.verify_inference(gate_report,new)["verified_count"] == 1
    for key in ("numerical_identity", "model_input_snapshot", "model_p", "sim_p"):
        assert old["forecasts"][0][key] == new["forecasts"][0][key]
    assert h((native/league/"package.json").read_bytes()) == gate_report["package_sha256"]
    new["official_schedule_trace"]["source_sha256"]="wrong"
    with pytest.raises(ValueError,match="OFFICIAL_TRACE_BINDING"):
        gate.verify_inference(gate_report,new)


@pytest.mark.parametrize("league,kw,reason", [
    ("nba",{"neutral":True},"NEUTRAL_SITE"), ("nba",{"posted":False},"NOT_SCHEDULED"),
    ("nhl",{"tip":"2026-09-23T20:05:00Z"},"START"), ("mlb",{"posted":False},"AWAY_PROBABLE_STARTER")])
def test_conflict(tmp_path,monkeypatch,league,kw,reason):
    r=gate.enrich(*fixture(tmp_path,monkeypatch,league,**kw))
    assert r["block_inference"] and reason in r["events"][0]["reasons"]


def test_changed_raw_fails_closed(tmp_path,monkeypatch):
    args=fixture(tmp_path,monkeypatch)
    (args[1]/"schedule/NBA.raw").write_text("{}")
    r=gate.enrich(*args)
    assert r["block_inference"] and r["reason"]=="SCHEDULE_HASH"


def test_stale_and_postdate(tmp_path,monkeypatch):
    args=fixture(tmp_path,monkeypatch,time="2026-09-23T01:00:00Z")
    assert gate.enrich(*args)["status"]=="SOURCE_UNAVAILABLE"
    args=fixture(tmp_path/"future",monkeypatch,time="2026-09-23T19:00:00Z")
    assert gate.enrich(*args)["block_inference"]
    assert gate.enrich(args[0],args[1],"mls",DAY)["status"]=="HISTORICAL_ONLY"
