"""Hosted numerical contract canary using explicitly synthetic source bytes and clocks."""
import hashlib
import pytest
import os
from pathlib import Path
import shutil
from zipfile import ZipFile
from unittest.mock import patch

from models.common import discrete_research as D
from models.nfl.contextual import margin_distribution
from models.nfl.contextual.model import load_artifact
from pipelines.cards import forecast_review
from pipelines.cards.adapters import nfl
from scripts import canonical_results, daily_card_workflow as daily
from scripts import nfl_contract_products as products, nfl_product_registry as registry
from scripts import nfl_official_status as official
from scripts.generate_card_force import normalize

DAY = "2026-11-02"
CUTOFF = DAY+"T10:00:00Z"
ISSUE = DAY+"T10:03:00Z"
START = "2026-11-03T01:15:00Z"
EVENT = "2026_01_DEN_KC"
URL = "https://www.nfl.com/news/nfl-week-1-injury-report-2026-season"


def market_event():
    teams = [{"id":i,"homeAway":s,"score":v,"team":{"id":i,"abbreviation":t,"displayName":t}}
             for s,t,i,v in (("home","KC","12",24),("away","DEN","7",21))]
    def pair(a,b,line_a=None,line_b=None):
        return {s:{"close":{"odds":"-110", "line":line}} for s,line in ((a,line_a),(b,line_b))}
    odds = {"provider":{"name":"Synthetic board"},"pointSpread":pair("home","away","-3","+3"),
            "total":pair("over","under","o44.5","u44.5"),"moneyline":pair("home","away")}
    odds["moneyline"]["home"]["close"]["odds"] = "-150"
    odds["moneyline"]["away"]["close"]["odds"] = "+130"
    return {"id":"123","date":START,"season":{"type":2,"year":2026},"week":{"number":1},
            "status":{"type":{"state":"pre"}},"competitions":[{"competitors":teams,"odds":[odds]}]}


def source_archive(tmp):
    inputs = tmp/"inputs"/DAY
    op = inputs/"operational"
    rows = []
    for day in ("20261101","20261102","20261103"):
        url = daily.SCHEDULE_BASE+daily.ROUTES["nfl"]+"/scoreboard?dates="+day+"&limit=1000"
        raw = products.encoded({"events":[market_event()] if day == "20261102" else []})
        sha = hashlib.sha256(raw).hexdigest()
        products.write_once(op/"raw"/(sha+".json"),raw)
        rows.append({"league":"nfl","kind":"schedule","status":"CAPTURED","http_status":200,"url":url,
                     "requested_at_utc":DAY+"T09:40:00Z","retrieved_at_utc":DAY+"T09:41:00Z",
                     "raw_sha256":sha,"raw_path":"raw/"+sha+".json"})
    daily.write(op/"report.json",{"date":DAY,"timezone":"America/Los_Angeles","action_authority":False,"sources":rows})
    daily.write(op/"manifest.json",daily.manifest(op))
    daily.write(inputs.parent/"stage_manifest.json",{"test":"synthetic operational stage"})
    status = tmp/"official-status"
    raw = (f'<link rel="canonical" href="{URL}"><time dateTime="{DAY}T09:00:00Z"></time>'
           '<h3>BRONCOS</h3><ul><li>OUT: RB Fixture Runner (knee)</li></ul>'
           '<h3>CHIEFS</h3><ul><li>QUESTIONABLE: WR Fixture Receiver (foot)</li></ul>').encode()
    src = official.retain(status/"weekly",raw)
    rec = {"status":200,"url":URL,"sha256":src["sha256"],"start_utc":DAY+"T09:41:59Z","fetched_utc":DAY+"T09:42:00Z"}
    daily.write(status/"weekly/manifest.json",{"source":src,"receipt":official.retain(status/"weekly",products.encoded(rec))})
    daily.write(status/"capture_result.json",{"status":"CAPTURED_SOURCE_ONLY","date":DAY,"run_id":"7","run_attempt":"1",
               "source_code_sha":"d"*40,"operational_stage_manifest_sha256":daily.digest(inputs.parent/"stage_manifest.json")})
    daily.write(status/"stage_manifest.json",daily.manifest(status))
    return inputs


def synthetic_winner(stage):
    package = daily.read(nfl.DATA/"event_package_v2.json")
    event = next(e for e in package["events"] if e["event_id"] == EVENT)
    event.update(start_time_utc=START,gameday=DAY)
    packet = package["event_inputs"][EVENT]
    packet["context"].pop("weather",None)
    for k in ("reserve_absences","injury_observations"):
        packet["context"]["personnel"]["state"][k] = []
    package.update(events=[event], event_inputs={EVENT:packet}, captured_at_utc=CUTOFF)
    session = stage/"inference-checkpoints/session"
    daily.write(session/"event_package.json",package)
    daily.write(session/"session.json",{"as_of_utc":CUTOFF,"package_sha256":daily.digest(session/"event_package.json"),
                                      "binding":{"seed_id":"a"*64}})
    state = {"package":package,"model":load_artifact(nfl.DATA/"model_packed.json"),
             "recovered":daily.read(nfl.DATA/"recovered_parameters.json"),"cutoff":CUTOFF}
    row = normalize(event,nfl.forecast_event(event,state,model_id=products.gate.QB_DIRECT))
    card = {"league":"NFL","as_of_utc":CUTOFF,"generated_at_utc":DAY+"T10:01:00Z","forecasts":[row]}
    daily.write(stage/"card/diagnostic_card.json",card)
    return card


def test_three_product_issue_resume_registration_and_grades(tmp_path,monkeypatch):
    # Controlled clocks certify mechanics only. The Week 1 example uses a synthetic November date so the
    # reviewed October spread fit exists by cutoff. No real pregame registration can result from this fixture.
    for key,value in {"GITHUB_SHA":"d"*40,"GITHUB_RUN_ID":"7","GITHUB_RUN_ATTEMPT":"1",
                      "GITHUB_REPOSITORY":"georgemunoz1-ui/sports-model"}.items():
        monkeypatch.setenv(key,value)
    monkeypatch.setattr(daily,"now",lambda:daily.instant(ISSUE))
    monkeypatch.setattr(margin_distribution,"now",daily.now)
    stage = tmp_path/"stage"
    inputs = source_archive(tmp_path)
    card = synthetic_winner(stage)
    teams = {t:dict(qb_linked=True, qb_name="Test "+t, scheduled_qb_out=False,
                    scheduled_qb_inactive=None, inactive_qb_unresolved=False) for t in ("DEN","KC")}
    daily.write(stage/"nfl-personnel.json",dict(date=DAY, cutoff_utc=CUTOFF, action_authority=False,
                events={EVENT:dict(weekly_verified=True,teams=teams)}))
    review = forecast_review.build(card)
    info = products.build_stage(DAY,inputs,stage,card,review)
    root = stage/"nfl-products"
    index = daily.read(root/"index.json")
    assert info["nfl_product_count"] == 3, index["holds"]
    refs = index["receipts"]
    assert {r["product"] for r in refs} == set(products.PRODUCTS)
    receipt = {r["product"]:products.readback(root,r) for r in refs}
    assert len({r["product_key"] for r in refs}) == 3
    assert all(r["close_source"]=="retrieval_only" and r["clv"] is None for r in receipt.values())
    assert receipt["total"]["model_parent"]["receipt"]["distribution_sha256"] == receipt["total"]["model_parent"]["distribution_sha256"]
    archive_root = tmp_path/"aggregate"
    export = products.rendered_products(stage,info,archive_root)[EVENT]
    assert products.rendered_products(stage,info,archive_root,verify_only=True)[EVENT] == export
    visible = products.display_products({"league":"nfl","event_id":EVENT,"start_utc":START,"home":"KC","away":"DEN",
                                         "model_favorite":"QB","untimed_quote_sides":0,"quoted_sides":0}, export)
    from scripts.postgame_law_diagnostics import add_issued_nfl_contracts
    packet = {"fixtures":{EVENT:{"home":"KC","away":"DEN"}},"contracts":[],"laws":{}}
    manifest = daily.manifest(archive_root)
    archive_path = tmp_path/"aggregate.zip"
    with ZipFile(archive_path,"w") as archive:
        for rel in manifest:
            archive.write(archive_root/rel,rel)
    with ZipFile(archive_path) as archive:
        assert add_issued_nfl_contracts(packet,archive,manifest,visible) == {"margin","total"}
    assert len(packet["laws"]) == len(packet["contracts"]) == 2
    for c in packet["contracts"]:
        ref = next(x for x in export if x["product"] == c["product"])
        assert c["product_receipt_sha256"] == ref["receipt_sha256"]
        assert daily.read(archive_root/ref["receipt_path"])["product_key"] == ref["product_key"]
        assert c["settlement"] == ref["terms"]["period"] and c["law"] in packet["laws"]
    assert "44.5" in visible["total_forecast"] and "-3" in visible["spread_forecast"]
    assert visible["untimed_quote_sides"] == visible["quoted_sides"] == 3

    sha = daily.digest(stage/"card/diagnostic_card.json")
    meta = {"id":42,"digest":"sha256:"+"b"*64,"created_at":DAY+"T10:04:00Z"}
    ctx = {"run_id":"7","source_sha":"d"*40,"repository":"georgemunoz1-ui/sports-model"}
    ledger = tmp_path/"canonical"
    monkeypatch.setattr(daily,"now",lambda:daily.instant(DAY+"T10:05:00Z"))
    # An attacker can rehash the product, checkpoint and stage index after modifying valid-looking
    # probabilities or a displayed odds price. Enrollment still requires the independent source and fitted law.
    for field, reason in (("probabilities","NFL_CONTRACT_PROBABILITY_REPLAY"), ("quote","NFL_RAW_QUOTE_REPLAY")):
        altered = tmp_path/("altered-"+field)
        shutil.copytree(stage, altered)
        product_root = altered/"nfl-products"
        altered_index = daily.read(product_root/"index.json")
        ref = next(x for x in altered_index["receipts"] if x["product"]=="margin")
        key = ref["product_key"]
        file = products.receipt_path(product_root,key)
        record = daily.read(file)
        if field=="probabilities":
            record[field] = {"win":0.99,"push":0.01,"loss":0.0}
        else:
            record[field]["american_odds"] = -120
        file.write_bytes(products.encoded(record))
        ref["receipt_sha256"] = daily.digest(file)
        checkpoint = product_root/"commits"/key
        (checkpoint/"receipt.json").write_bytes(file.read_bytes())
        saved = daily.read(checkpoint/"commit.json")
        (checkpoint/"commit.json").write_bytes(products.encoded({**saved,"ref":ref}))
        (product_root/"index.json").write_bytes(products.encoded(altered_index))
        with pytest.raises(ValueError,match=reason):
            registry.enroll(altered,{**info,"nfl_product_index_sha256":daily.digest(product_root/"index.json"),"card_sha256":sha},
                            meta,ctx,tmp_path/("rejected-"+field))
        assert not (tmp_path/("rejected-"+field)/"nfl_products/registry.json").exists()
    # A kill before registry publication can leave only content-addressed bytes. They cannot
    # block another attempt or appear as authoritative event-keyed receipts by themselves.
    interrupted_ledger = tmp_path/"interrupted-registry"
    with patch.object(registry,"atomic_json",side_effect=InterruptedError("before membership commit")):
        with pytest.raises(InterruptedError):
            registry.enroll(stage,{**info,"card_sha256":sha},meta,ctx,interrupted_ledger)
    assert not registry.read_registry(interrupted_ledger/"nfl_products")
    assert not (interrupted_ledger/"nfl_products/receipts").exists()
    assert len(registry.enroll(stage,{**info,"card_sha256":sha},meta,ctx,interrupted_ledger)["added"]) == 3
    first = registry.enroll(stage,{**info,"card_sha256":sha},meta,ctx,ledger)
    assert first["status"] == "THREE_CONTRACTS_READ_BACK" and first["coverage"][EVENT]["complete"]
    assert len(first["added"]) == 3 and not first["held"]
    disk = ledger/"nfl_products"
    readiness, fixtures = registry.assess_grading(ledger)
    assert readiness["status"] == "READY_TO_ACQUIRE" and set(fixtures) == {EVENT}
    assert readiness["registered_count"] == readiness["receipts_read_back"] == 3
    bad_ledger = tmp_path/"bad-registered-source"
    shutil.copytree(ledger,bad_ledger)
    source_sha = receipt["total"]["quote"]["source_sha256"]
    (bad_ledger/"nfl_products/sources"/source_sha).write_bytes(b"wrong provider bytes")
    blocked, fixtures = registry.assess_grading(bad_ledger)
    assert blocked["status"] == "INTEGRITY_FAILURE" and "NFL_REGISTERED_SOURCE_READBACK" in blocked["reason"]
    assert fixtures == {}
    original = {r["product_key"]:products.receipt_path(disk,r["product_key"]).read_bytes() for r in refs}
    assert all(original[r["product_key"]] == products.receipt_path(root,r["product_key"]).read_bytes() for r in refs)
    monkeypatch.setattr(daily,"now",lambda:daily.instant("2026-11-04T10:00:00Z"))
    # A kill after the index update but before the alias write is repaired using committed bytes,
    # even after kickoff, with the original pregame issue time.
    products.receipt_path(disk,refs[0]["product_key"]).unlink()
    retry = registry.enroll(stage,{**info,"card_sha256":sha},meta,ctx,ledger)
    assert retry["added"]==[] and set(retry["existing"])==set(original)
    # Simulate a hard interruption between the second complete per-product commit and the third.
    prior = tmp_path/"interrupted"
    shutil.copytree(stage,prior)
    missing = receipt["total"]["product_key"]
    shutil.rmtree(prior/"nfl-products/commits"/missing)
    resumed = tmp_path/"resumed"
    shutil.copytree(stage,resumed,ignore=shutil.ignore_patterns("nfl-products"))
    with patch.object(products,"selected_product",side_effect=AssertionError("reissued after kickoff")):
        products.build_stage(DAY,inputs,resumed,card,review,prior=prior)
    recovered = daily.read(resumed/"nfl-products/index.json")
    assert {r["product_key"] for r in recovered["receipts"]}==set(original)-{missing}
    assert recovered["holds"]==[{"event_id":EVENT,"product":"total","reason":"NFL_PRODUCT_ISSUE_AFTER_START"}]
    for ref in recovered["receipts"]:
        assert products.receipt_path(resumed/"nfl-products",ref["product_key"]).read_bytes()==original[ref["product_key"]]

    # Before kickoff, resume evaluates just the missing product; earlier clocks cannot be overwritten.
    monkeypatch.setattr(daily,"now",lambda:daily.instant(DAY+"T10:12:00Z"))
    early = tmp_path/"resumed-before-start"
    shutil.copytree(stage,early,ignore=shutil.ignore_patterns("nfl-products"))
    with patch.object(products,"selected_product",wraps=products.selected_product) as evaluate:
        products.build_stage(DAY,inputs,early,card,review,prior=prior)
    assert [c.args[1] for c in evaluate.call_args_list] == ["total"]
    early_index = daily.read(early/"nfl-products/index.json")
    assert not early_index["holds"] and len(early_index["receipts"]) == 3
    for ref in early_index["receipts"]:
        r = products.readback(early/"nfl-products",ref)
        if r["product"] == "total":
            assert daily.instant(r["issued_utc"]) == daily.instant(DAY+"T10:12:00Z")
            assert r["probabilities"] == receipt["total"]["probabilities"]
        else:
            assert products.receipt_path(early/"nfl-products",ref["product_key"]).read_bytes() == original[ref["product_key"]]
        assert r["quote"] == receipt[r["product"]]["quote"]
    monkeypatch.setattr(daily,"now",lambda:daily.instant("2026-11-04T10:00:00Z"))
    final = market_event()
    kind = {"name":"STATUS_FINAL","state":"post","completed":True}
    final["competitions"][0]["status"] = {"type":kind,"period":4}
    def fetch(url):
        body = {"events":[final] if "dates=20261103" in url else []}
        return products.encoded(body),"2026-11-03T05:00:00Z"
    finals = canonical_results.acquire_results([receipt["total"]],tmp_path/"finals",fetcher=fetch)
    assert finals[0]["status"]=="FINAL", finals
    graded = registry.grade(ledger,finals)
    grades = {r["product"]:daily.read(disk/"grades"/(r["product_key"]+".json"))["settled"] for r in refs}
    assert len(graded["added"])==3 and not registry.grade(ledger,finals)["added"]
    assert grades["margin"]["outcome"]=="push" and grades["margin"]["decisive_brier"] is None
    assert grades["moneyline"]["outcome"] == grades["total"]["outcome"] == "win"
    assert registry.settle(receipt["moneyline"], dict(finals[0],home_score=21,away_score=21))["refunded"]
    # A missing spread registration cannot suppress settlement of the other two products.
    sparse = tmp_path/"sparse-ledger"
    shutil.copytree(ledger,sparse,ignore=shutil.ignore_patterns("grades"))
    entries = registry.read_registry(sparse/"nfl_products")
    del entries[receipt["margin"]["product_key"]]
    (sparse/"nfl_products/registry.json").write_bytes(products.encoded({"schema":"nfl.contract_registry.v1","products":entries}))
    assert set(registry.grade(sparse,finals)["added"]) == set(entries)
    assert not (sparse/"nfl_products/grades"/(receipt["margin"]["product_key"]+".json")).exists()
    if target:=os.getenv("SPORTS_NFL_PRODUCTS_REPORT"):
        out = {"fixture_authority":"SYNTHETIC_CLOCK_AND_STATUS_RESEARCH_ONLY","event":EVENT,
               "products":list(receipt.values()),"grades":grades,"grade_retry_added":[],
               "postgame_laws":len(packet["laws"]),"registration_coverage":first["coverage"],"registration_retry_added":retry["added"], "byte_identical_product_count":len(original),
               "late_resume":recovered,"early_resume_after_two":early_index,"ordinary_schedule_verified":False}
        Path(target).write_bytes(products.encoded(out))
