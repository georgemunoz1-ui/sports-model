import numpy as np
import pytest

from scripts import source_workflow as sw, daily_card_workflow as daily

DAY = "2026-12-22"


def test_legacy_scoreboard_never_enters_scheduled_pricing():
    from scripts.slate_sources import extract
    from datetime import date
    game = dict(id="9", date="2026-12-23T01:00Z", status=dict(type=dict(name="STATUS_SCHEDULED",state="pre")),
                competitions=[dict(neutralSite=False,competitors=[
                    dict(homeAway=s,team=dict(id=str(i),displayName=s)) for i,s in enumerate(["home","away"])],
                    odds=[dict(provider=dict(name="Legacy"),moneyline=dict(
                            home=dict(close=dict(odds="-105")),away=dict(close=dict(odds="-105"))))])])
    row = extract(game,dict(captured="2026-12-22T23:00Z",league="NBA",file="raw"),date.fromisoformat(DAY))
    assert row["quote"]=={}
    assert sw.board_dates(DAY,[dict(start="2026-12-23T05:01Z")])==[DAY,"2026-12-23"]


def test_display_rejects_conflicts_timing_and_mixed_clocks():
    row = dict(event_id="1",operator="one",kind="REPORTED_OPEN",timing="CAPTURED_BY_CUTOFF",
               captured_at="2026-12-22T00:00Z",period="FG",provider="SportsLine",market="TOTAL",
               league="NHL",status="DIAGNOSTIC",line=6.5, american=dict(over=-105,under=-115),
               source_sha256="a"*64,conflict=False)
    for other in [dict(conflict=True),dict(timing="AFTER_CUTOFF"),dict(status="HOLD"),dict(period="1H")]:
        assert sw.display_quotes(dict(rows=[row|other]))=={}
    other = dict(row,market="ML",line=None,american=dict(home=100,away=-110))
    chosen = sw.display_quotes(dict(rows=[row,other]))["1"]
    assert chosen["home_ml"]==100 and chosen["total"]==6.5
    mixed = sw.display_quotes(dict(rows=[row,dict(other,captured_at="2026-12-22T00:01Z")]))["1"]
    assert mixed["total"]==6.5 and "home_ml" not in mixed


def test_schedule_only_acquisition_includes_eight_sources(tmp_path,monkeypatch):
    calls = []
    def fetch(directory, date, league, url):
        calls.append(league)
        return dict(league=league,url=url,status="FAILED",date_et=str(date))
    monkeypatch.setattr(sw.schedules,"capture",fetch)
    monkeypatch.setattr(daily,"acquire",lambda *args: {"status":"ACQUIRED"})
    record = daily.scheduled_acquisition("operational",DAY,tmp_path)
    base = tmp_path/DAY/"source-checks"
    assert set(calls)=={"NBA","NHL","CFB","CBB","MLB","WNBA","MLS","NFL"}
    assert record["schedule_scan_sha256"]==sw.scanner.digest(base/"scan.json")
    assert len(sw.check_stage(base,DAY,"schedule")["sources"])==8
    assert not (base/"books").exists()
    (base/"schedule/report.json").write_text("{}")
    with pytest.raises(ValueError,match="SOURCE_RECEIPT"):
        sw.check_stage(base,DAY,"schedule")


def test_no_substituted_draw_or_issue_time(tmp_path):
    folder = tmp_path/"paired"
    folder.mkdir()
    path = folder/"9.npz"
    np.savez(path,home=[1,2],away=[2,1])
    identity = dict(id="9",league="NHL",hid="10",aid="20",neutral=False,start="2026-12-23T01:00Z")
    g = dict(identity,home="Home",away="Away")
    meta = dict(identity=identity,model="test",created="2026-12-22T18:00Z",n=2,draws="paired/9.npz",
                sha256=sw.scanner.digest(path),history_sha256="h")
    sw.write(folder/"9.json",meta)
    sw.write(folder/"NHL.json",dict(cutoff="2026-12-22T17:30Z",sha256="h"))
    item, = sw.inputs_for_review([g],tmp_path,{"9":meta},{})
    assert item["cutoff"]=="2026-12-22T17:30Z"
    with pytest.raises(ValueError,match="DRAW_EVENT"):
        list(sw.inputs_for_review([g],tmp_path,{"9":dict(meta,identity=None)},{}))


def test_recovery_preflight_preserves_empty_controller_directory(tmp_path,monkeypatch):
    folder = tmp_path/"source-checks"
    folder.mkdir()
    sw.write(folder/"scan.json",{})
    output = tmp_path/"stage"
    output.mkdir()
    monkeypatch.setattr(daily,"nfl_schedule",lambda *a:([],))
    def check(lg,day,scan,scratch,**kwargs):
        sw.write(scratch/"source-model-enrichment.json",dict(league=lg))
    monkeypatch.setattr(daily,"preflight_source",check)
    def run(*args,**kwargs):
        assert list(output.iterdir())==[]
        raise RuntimeError("STOP_TEST")
    monkeypatch.setattr(daily,"run",run)
    with pytest.raises(RuntimeError,match="STOP_TEST"):
        daily.nfl_recovery(DAY,tmp_path,output,tmp_path)
    assert sw.read(output/"source-model-enrichment.json")==dict(league="nfl")


def test_native_winner_replay_is_post_forecast_only(tmp_path,monkeypatch):
    from scripts import slate_native,source_market_review
    import io
    data=io.BytesIO()
    np.save(data,[1,0,1,1])
    r=dict(event_id="NBA:99",forecast_status="FORECAST_GENERATED",start_time_utc="2026-12-23T01:00Z",
           dose=0,action_authority=False,identity_semantics="market_blind_numeric.v2",
           home_team="H",away_team="A",model_winner="H",sim_p=.75,model_p=.76,
           model_id="native",simulation=dict(draw_directory="NBA_99"))
    def stage(base,day,league):
        if league!="nba":
            raise ValueError("NO_STAGE")
        return (dict(verified_event_ids=["NBA:99"],card_sha256="a"*64),
                dict(card_date=DAY,simulation_count=4,forecasts=[r],forecast_count=1,
                     generated_at_utc="2026-12-22T21:01Z",as_of_utc="2026-12-22T21:00Z"),
                lambda name:data.getvalue(),{})
    monkeypatch.setattr(slate_native,"stage",stage)
    monkeypatch.setattr(sw,"verify_boards",lambda *args:None)
    monkeypatch.setattr(source_market_review,"review",lambda root,games:games)
    get=lambda:sw.native_comparisons(DAY,tmp_path,{DAY:tmp_path})
    x=get()["reports"][DAY][0]
    assert x["model_p_home"]==.76 and "scores" not in x and x["cutoff"].endswith("21:00Z")
    r["sim_p"]=.8
    assert get()["stages"]["nba"]["held"]=="WINNER_REPLAY"
