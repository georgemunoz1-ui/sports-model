import csv
import json

import pytest

from scripts import source_absence_ledger as ledger

DAY = "2026-12-23"
STAMP = "2026-12-23T04:05:20+00:00"
START = "2026-12-23T20:30:00Z"


def test_reversed_and_other_day_are_never_attached_to_a_model(tmp_path,monkeypatch):
    game = dict(league="CBB",event_id="g",home="Home",away="Away",start=START)
    page = dict(league="CBB",retrieved_utc=STAMP,url="https://example.org",sha256="a"*64)
    reversed_offer = dict(home="Away",away="Home",start=START,event_id=8,market="spread",period="FG",
                          book="B",kind="PRESTART_RETRIEVAL_ONLY",american=dict(home=-110,away=-110))
    wrong_day = dict(reversed_offer,home="Team C",away="Team D",event_id=9,start="2026-12-23T05:00:00Z")
    monkeypatch.setattr(ledger.market, "_pages", lambda *_: [
        ("ScoresAndOdds",page,{},q) for q in [reversed_offer,wrong_day]])
    reports = {"dashboard":{DAY:dict(games=[game],rows=[])}}
    a,b = ledger._prices(DAY,tmp_path,reports,{}, {})
    assert a["disposition"]=="SCHEDULE_HOLD" and a["reversed_candidate_id"]=="g"
    assert a["event_id"] is b["event_id"] is None
    assert b["disposition"]=="OUT_OF_SCOPE" and b["start_date_pt"]=="2026-12-22"
    assert a["time_vs_start"]==b["time_vs_start"]=="BEFORE_START"
    summary = ledger.rollup([], [a,b])
    assert summary["unmatched_or_partial_records"]["by_reason"]=={"WRONG_PACIFIC_SLATE":1,"REVERSED_ORIENTATION":1}
    assert summary["compared"]["count"]==0 and summary["unsimulated_game_records"]["count"]==0
    assert summary["timestamp_coverage"]["collected"]["publication_time_verified"]["share"]==0
    assert summary["timestamp_coverage"]["compared"]["retrieval_time_verified"]["share"] is None


def test_game_unknown_and_no_unsupported_history_excuse(tmp_path):
    game = dict(layer="dashboard",event_id="1",trusted=False,compared_rows=[])
    for error in (None, "new exception", "Insufficient joint support"):
        info = ledger._game("CBB",game,{},error,tmp_path)
        assert (info["absence_class"],info["reason_code"])==ledger.FAIL
    held = ledger._game("CFB",game,{"disposition":"CFB_OFFLINE_ONLY"},"CFB_HISTORY_OFFLINE_ONLY",tmp_path)
    assert held["absence_class"]=="MODEL_NOT_APPROVED"
    assert ledger._game("CFB",game,{},None,tmp_path)["absence_class"]=="PIPELINE_FAILURE"


def test_support_replays_exact_error_and_count(tmp_path):
    members = ["A","B"]
    history = {str(i):["A","X" if i<10 else "B",90,70,False,STAMP] for i in range(30)}
    accepted = dict(league="CBB", history=history,teams=members)
    draws = ledger.slate_draws
    path = tmp_path/"paired"
    path.mkdir()
    data = dict(accepted=accepted,sha256=draws.sha(draws.packed(accepted)),cutoff=STAMP,
                code_sha256=ledger.sw.scanner.digest(ledger.Path(draws.__file__)))
    ledger.sw.write(path/"CBB.json",data)
    event = dict(layer="dashboard",event_id="1",trusted=False,compared_rows=[])
    view = dict(hid="A",aid="X",neutral=False,start=START)
    result = ledger._game("CBB",event,view,"Insufficient joint support",tmp_path)
    assert result["absence_class"]=="INPUTS_MISSING" and result["support_count"]==10
    # The same error text cannot demote an unexplained, well-supported matchup.
    replay = ledger._game("CBB",event,dict(view,aid="B"),"Insufficient joint support",tmp_path)
    assert replay["absence_class"]=="PIPELINE_FAILURE"


def test_clocks_and_no_after_cutoff_promotion():
    row = dict(time_vs_start="BEFORE_START",date_pt=DAY,start_date_pt=DAY,captured_at=STAMP,period="FG")
    game = dict(trusted=True,cutoff="2026-12-23T04:05:19Z",start=START)
    assert ledger._decision(row,None,game,{},False)==("TIMING_HOLD","AFTER_FORECAST_CUTOFF")
    assert ledger._decision(dict(row,time_vs_start="UNVERIFIED"),None,game,{},False)[0]=="CLOCK_UNVERIFIED"
    assert ledger._decision(row,None,game,{"conflict":True},False)[0]=="STALE_HOLD"
    assert ledger._decision(row,None,dict(game,cutoff=STAMP),{},False)==ledger.FAIL


def test_empty_packet_is_red_without_evidence(tmp_path):
    sw = ledger.sw
    files = {"card.json":dict(run="local",revision="local",day=DAY,authority=False,games=[],built=STAMP),
             "sources.json":dict(sources=[]), "schedule-scan/schedule/report.json":dict(sources=[]),
             "book-comparisons.json":{}}
    for name,data in files.items():
        (tmp_path/name).parent.mkdir(exist_ok=True,parents=True)
        sw.write(tmp_path/name,data)
    entry = dict(events=[],stage=dict(status="NOT_REQUESTED"),
                 markets=dict(captured=0,by_layer=dict(native=0,dashboard=0)))
    audit = dict(date_pt=DAY,run_id="local",run_attempt=None,trigger=None,code_sha="local",action_authority=False,
                 market_input=False,native_comparisons="NOT_REQUESTED",leagues=dict.fromkeys(ledger.LEAGUES,entry),
                 evidence_sha256={n:sw.scanner.digest(tmp_path/n) for n in files})
    sw.write(tmp_path/"source-run-audit.json",audit)
    result = ledger.write_ledger(DAY,tmp_path,audit)
    assert all(v["empty_scope"]["absence_class"]=="PIPELINE_FAILURE" for v in result["leagues"].values())
    assert result["study"]=="SIMULATION_ONLY" and not result["authenticated_sportsbook_feed"]
    assert all(s["status"]=="PROVISIONAL" for s in result["source_table"].values())
    assert json.loads((tmp_path/"source-absence-ledger.json").read_text())==result
    with (tmp_path/"source-price-ledger.csv").open() as f:
        assert list(csv.DictReader(f))==[]
    with pytest.raises(FileExistsError):
        ledger.write_ledger(DAY,tmp_path,audit)
    (tmp_path/"card.json").write_text("{}")
    with pytest.raises(ValueError,match="AUDIT_EVIDENCE_DRIFT"):
        ledger.write_ledger(DAY,tmp_path,audit)


def test_probe_and_refresh_are_separate_price_populations(tmp_path,monkeypatch):
    # A native price report may be absent even if an earlier board was captured.
    page = dict(league="NBA",retrieved_utc=STAMP,url="https://example.org",sha256="a"*64)
    q = dict(home_id=1,away_id=2,start=START,event_id=8,market="moneyline",period="FG",
             book="B",kind="REPORTED_OPEN",american=dict(home=-110,away=-110))
    monkeypatch.setattr(ledger.market,"_pages",lambda *_:[("SportsLine",page,{"1":["Home"],"2":["Away"]},q)])
    game = dict(league="NBA",event_id="g",home="Home",away="Away",start=START)
    def layer(eid, cutoff, timing):
        row = dict(event_id=eid,provider="SportsLine",source_sha256=page["sha256"],provider_event_id=8,
                   captured_at=STAMP,cutoff=cutoff,timing=timing,status="DIAGNOSTIC",forecast_sha256="f"*64)
        return {DAY:dict(games=[dict(game,event_id=eid)],rows=[row])}
    reports = dict(dashboard=layer("g",STAMP,"CAPTURED_BY_CUTOFF"),
                   native=layer("n","2026-12-23T04:00:00Z","AFTER_CUTOFF"))
    keys = [("dashboard","g"),("native","n")]
    games = {k:dict(trusted=True,forecast_sha256="f"*64,start=START,cutoff=reports[k[0]][DAY]["rows"][0]["cutoff"])
             for k in keys}
    events = {keys[0]:dict(compared_rows=[0]),keys[1]:dict(compared_rows=[])}
    row, = ledger._prices(DAY,tmp_path,reports,events,games)
    assert row["disposition"]=="COMPARED"
    assert row["native_disposition"]=="TIMING_HOLD" and row["native_reason_code"]=="AFTER_FORECAST_CUTOFF"
    assert row["event_id"]=="g" and row["native_event_id"]=="n"
    events[keys[1]]["compared_rows"] = [0]
    with pytest.raises(ValueError,match="COMPARISON_DRIFT"):
        list(ledger._prices(DAY,tmp_path,reports,events,games))


def test_bound_native_scope_keeps_non_d1_tip_and_time_apart(monkeypatch):
    from scripts import slate_native
    audit = dict(date_pt=DAY,run_id="5",run_attempt="2",code_sha="f"*40,trigger="schedule")
    s = dict(status="PARTIAL_NATIVE_OUTPUT",verified=0,receipt_sha256="a"*64)
    rec = dict(audit,producer=dict(trigger="schedule"),verified_event_ids=[],native_scheduled=3,
               native_forecast_count=0,fixture_dispositions=[
                   dict(event_id=str(i),start_time_utc=START,disposition=d) for i,d in enumerate(
                   ("MISSED_PREGAME_WINDOW","OUTSIDE_VERIFIED_D1_PAIR","RECONCILIATION_HOLD:TIP_RECONCILIATION_REQUIRED"))])
    monkeypatch.setattr(slate_native,"stage",lambda *_:(rec,dict(forecast_count=0),None,dict(receipt_sha256="a"*64)))
    result = ledger._fixture_reasons("stage",audit,"CBB",dict(stage=s))
    assert result["counts"]=={"OUT_OF_SCOPE":1,"TIMING_HOLD":1,"SCHEDULE_HOLD":1}
    rec["run_attempt"]="3"
    with pytest.raises(ValueError,match="ABSENCE_RECEIPT"):
        ledger._fixture_reasons("stage",audit,"CBB",dict(stage=s))


@pytest.mark.parametrize("counts", [[], [False], [0,0], [1], [1,0], ["0"]])
def test_silent_nhl_feed_never_proves_no_games(counts):
    from scripts.nhl_empty_scope import zero_game_week
    data = dict(games=[], currentDate=DAY, gameWeek=[dict(date=DAY,numberOfGames=n) for n in counts])
    with pytest.raises(ValueError, match="NHL_"):
        zero_game_week(data, DAY)


def test_held_availability_producer_replays_inventory_and_sources(tmp_path):
    from scripts import daily_card_workflow as daily, research_coverage_readback as reader
    from scripts.capture_availability_reports import preflight_holds
    audit = dict(date_pt=DAY,run_id="100",run_attempt="1",code_sha="a"*40)
    folder = tmp_path / f"evidence-nba-{DAY}-100-1"
    event = dict(event_id="NBA:7", start_time_utc=START, home_team="A",away_team="B",home_id="1",away_id="2")
    bundle = dict(league="nba",evaluated_utc=STAMP,events={"NBA:7":dict(event=event,hold=dict(reason="AVAILABILITY_STALE"))})
    pkg = dict(events=[dict(event,slate_date=DAY)])
    holds = preflight_holds(bundle,pkg["events"],DAY,"nba",False)
    inv = dict(date=DAY,league="nba",action_authority=False,fixtures=[dict(event,source_sha256="b"*64)])
    daily.write(folder/"fixture_inventory.json", inv)
    daily.write(folder/"availability/bundle.json",bundle)
    daily.write(folder/"packages/nba/package.json",pkg)
    daily.write(folder/"availability-holds.json",holds)
    producer = dict(runtime={"python":"3"},commit=audit["code_sha"],execution="github_actions",
                    code_changes_sha256=None,run_id="100",run_attempt="1")
    status = "AVAILABILITY_FIT_UNENROLLED"
    receipt = dict(schema="sports.daily_card_stage.v1",date=DAY,stage="nba",run_id="100",run_attempt="1",
                   code_sha=audit["code_sha"],producer=producer,started_at_utc=STAMP,finished_at_utc=STAMP,
                   status=status,action_authority=False,official_units=0,qualification="NO_PICK",
                   research_only=True,market_overlay=False,official_release=False,registration_eligible=False,
                   publication_eligible=False,fixture_inventory="fixture_inventory.json",native_forecast_count=0,
                   fixture_inventory_sha256=daily.digest(folder/"fixture_inventory.json"),
                   availability_holds="availability-holds.json",source_bundle="availability/bundle.json")
    daily.write(folder/"stage_receipt.json", receipt)
    def describe():
        path = folder/"stage_manifest.json"
        path.write_text(json.dumps(daily.manifest(folder,"stage_manifest.json")))
        return dict(status=status,stage=folder.name,receipt_sha256=daily.digest(folder/"stage_receipt.json"),
                    manifest_sha256=daily.digest(path))
    stage = describe()
    reason = ledger._fixture_reasons(tmp_path,audit,"NBA",dict(stage=stage))
    assert reason["reason_code"] == status and reason["disposition"] == "MODEL_NOT_APPROVED"
    assert reason["source_holds"] == {"AVAILABILITY_STALE":1}
    assert reason["fixtures"][0]["availability_source_hold"] == "AVAILABILITY_STALE"
    with pytest.raises(ValueError,match="HOLD_ATTEMPT"):
        ledger._retained_hold(tmp_path,dict(audit,run_attempt="2"),"NBA",stage)
    holds[0]["source_hold"]["reason"] = "FAKE"
    (folder/"availability-holds.json").write_text(json.dumps(holds))
    with pytest.raises(ValueError,match="HOLD_REPLAY"):
        ledger._retained_hold(tmp_path,audit,"NBA",describe())
    with pytest.raises(ValueError,match="CENSUS_HOLD_SCOPE"):
        reader.validate_status(folder,dict(receipt,status=reader.CENSUS_HOLD),{})
