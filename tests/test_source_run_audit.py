import json

import pytest

from scripts import source_model_enrichment as enrichment, source_run_audit as audit

DAY = "2026-12-22"
RUN = dict(run_id="501", run_attempt="2", code_sha="a"*40, trigger="schedule")
START = "2026-12-22T23:30Z"
CUTOFF = "2026-12-22T21:00Z"


def test_count_trusted_comparisons_only_and_index_original_rows():
    event = dict(event_id="10", layer="dashboard", trusted=True, model_id="sim", forecast_sha256="a"*64,
                 cutoff=CUTOFF, start=START)
    price = dict(event, status="DIAGNOSTIC", conflict=False, market="TOTAL", period="FG",
                 kind="REPORTED_OPEN", operator="book", source_sha256="b"*64, provider="SportsLine",
                 timing="CAPTURED_BY_CUTOFF", captured_at=CUTOFF, american={"over":-110,"under":-110},
                 model={"over":.6,"under":.4}, no_vig={"over":.5,"under":.5},gap_pp={"over":10,"under":-10})
    rows = [dict(price, market="DISPLAY"), dict(price, forecast_sha256="c"*64), price,
            dict(price, conflict=True), dict(price, market_input=True), dict(price, period="1H"),
            dict(price, captured_at=START), dict(price, status="HOLD"),
            dict(price, kind="PRESTART_RETRIEVAL_ONLY", provider="BettingPros")]
    reports = {("dashboard", "10"):(DAY,list(enumerate(rows)))}
    out = audit._markets([event], reports)
    assert out["compared"] == 2 and out["by_market"] == {"TOTAL":2}
    assert out["by_provider"] == {"SportsLine":1,"BettingPros":1}
    assert event["compared_rows"] == [2,8] and event["board_date_et"] == DAY
    assert sum(out["excluded"].values()) == 7
    assert audit._markets([dict(event, trusted=False)], reports)["compared"] == 0


def test_no_direct_numeric_credit_for_matching_or_inherited_trace(monkeypatch):
    pre = dict(status="MATCHED", model_id="baseline")
    row = dict(event_id="parent", model_id="baseline", input_snapshot_hash="f"*64,
               bound_fields=dict(neutral_site=False, start_time_utc=START),
               matched_features=dict(neutral=0,home_rest=3))
    trace = dict(status="BOUND", verified_count=3, action_authority=False, source_sha256="d"*64,
                 events=[row,dict(row,event_id="child",model_id="availability"),
                         dict(row,event_id="teams",bound_fields={"home_team":"BOS"})])
    r = dict(stage="nba", source_use_sha256="a", source_preflight_sha256="b",
             source_use_status="BOUND", source_verified_count=3)
    monkeypatch.setattr(enrichment,"verify_inference",lambda *_: trace)
    def load(name, digest):
        return json.dumps(pre if digest == "b" else trace)
    _, rows = audit._source_trace(None,r,{},load)
    assert rows["parent"]["use"] == "DIRECT_NUMERIC"
    assert rows["parent"]["fields"] == ["home_rest","neutral"]
    assert rows["child"]["use"] == rows["teams"]["use"] == "IDENTITY_OR_INHERITED"
    monkeypatch.setattr(enrichment,"verify_inference",lambda *_: {})
    with pytest.raises(ValueError, match="SCHEDULE_REPLAY"):
        audit._source_trace(None,r,{},load)


def test_manifest_attempt_and_trigger(tmp_path):
    folder = tmp_path/f"evidence-mlb-{DAY}-501-2"
    folder.mkdir()
    r = dict(RUN, stage="mlb", date=DAY, schema="sports.daily_card_stage.v1",
             producer=dict(RUN, commit=RUN["code_sha"], execution="github_actions", code_changes_sha256=None),
             research_only=True, official_units=0, action_authority=False, market_overlay=False,
             status="NO_SCHEDULED_EVENTS_IN_CAPTURED_PROVIDER_SCOPE")
    path = folder/"stage_receipt.json"
    audit.sw.write(path, r)
    audit.sw.write(folder/"stage_manifest.json", {path.name:audit.sw.scanner.digest(path)})
    get = lambda run: audit._stage(tmp_path, DAY, "MLB", run)[0]
    assert get(RUN)["status"] == r["status"]
    assert get(dict(RUN,run_attempt="1"))["status"] == "MISSING"
    with pytest.raises(ValueError,match="STAGE_IDENTITY"):
        get(dict(RUN,trigger="workflow_dispatch"))
    path.write_text("{}")
    with pytest.raises(ValueError,match="RECEIPT_DIGEST"):
        get(RUN)


def test_packet_reports_all_leagues_and_prices_without_model(tmp_path, monkeypatch):
    sw = audit.sw
    for k in ("GITHUB_SHA","GITHUB_RUN_ID","GITHUB_RUN_ATTEMPT","GITHUB_EVENT_NAME"):
        monkeypatch.delenv(k,raising=False)
    card = dict(run=RUN["run_id"], revision=RUN["code_sha"], games=[], feeds=False,
                trigger="schedule", run_attempt=RUN["run_attempt"])
    replay = dict(verified_events=[], count=0, action_authority=False)
    monkeypatch.setattr(sw,"replay_models",lambda *_:replay)
    monkeypatch.setattr(sw,"audit",lambda *_:{})
    monkeypatch.setattr(sw,"check_stage",lambda *_:{"sources":[]})
    files = {p+".json":{} for p in ("sources","source-fixtures","source-native-pairs","source-model-use",
                                   "book-readback","book-comparisons","fallback","schedule-scan/scan",
                                   "schedule-scan/schedule/report")}
    board = "book-scan-"+DAY
    files.update({"card.json":card, "slate.json":[], "source-model-readback.json":replay,
                  board+"/scan.json":{}, board+"/books/report.json":dict(pages=[]),
                  board+"/specialists/report.json":dict(pages=[
                    dict(league="NBA",provider="VSiN",status="PARSED",rows=[dict(kind="RAW_DISPLAY_ONLY")]),
                    dict(league="NBA",provider="SportsLine",status="PARSED",
                         rows=[dict(kind="REPORTED_OPEN",market="total",american={"over":-110,"under":-110})]),
                    dict(league="NBA",provider="VegasInsider",status="FAILED")])})
    for name, data in files.items():
        path = tmp_path/name
        path.parent.mkdir(exist_ok=True,parents=True)
        sw.write(path,data)
    out = audit.build(DAY,tmp_path,tmp_path)
    assert all(out[k] == v for k,v in RUN.items())
    assert set(out["leagues"]) == set(audit.LEAGUES)
    assert out["native_comparisons"] == "MISSING" and out["leagues"]["NHL"]["stage"]["status"] == "MISSING"
    nba = out["leagues"]["NBA"]["markets"]
    assert nba["captured_by_provider"] == {"VSiN":0,"VegasInsider":0,"SportsLine":1}
    assert nba["compared"] == 0 and nba["publishers"]["VSiN"]["display_only"] == 1
    assert out["evidence_sha256"]["card.json"] == sw.scanner.digest(tmp_path/"card.json")
    assert json.loads(json.dumps(out)) == out and not out["action_authority"]
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT","3")
    with pytest.raises(ValueError,match="RUN_IDENTITY"):
        audit.build(DAY,tmp_path)
