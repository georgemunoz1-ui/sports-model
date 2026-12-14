"""Hosted mechanical canaries. Synthetic statuses and outcomes carry no predictive evidence."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from models.current import availability as A
from models.current.baseline import IDS as PARENTS
from models.common import discrete_research as D
from pipelines.cards.forecast_review import build
from scripts import canonical_results as results, canonical_forecasts as registry, card_admission
from scripts.card_summary_evidence import summary_row
from scripts.generate_card_force import normalize


def stamp(day, hour):
    return day.replace(hour=hour).isoformat()


def specimen(root, league, i, *, train=False, status="Questionable", missing=False, stale=False):
    day = datetime(2025,1,1,tzinfo=timezone.utc)+timedelta(days=i) if train else datetime(2027,1,20,tzinfo=timezone.utc)
    start, cutoff = stamp(day,20), stamp(day,17)
    home, away, eid = "Test Home", "Test Away", f"{league.upper()}:{1000+i}"
    event = dict(event_id=eid, home_team=home, away_team=away, home_id="1", away_id="2", start_time_utc=start)
    groups, teams = [], []
    sets = [(i >> shift) & 1 for shift in range(4)]
    base = (i % 7)-3 if train else 2
    for side, tid, name, nout, nq in (("home","1",home,sets[0],sets[1]),("away","2",away,sets[2],sets[3])):
        statuses = ["Available"]+["Out"]*nout+["Questionable"]*nq if train else ["Available",status if side=="home" else "Out"]
        players = [{"athlete":{"id":f"{tid}0{j}"}, "status":s,
                    "date":stamp(day-timedelta(days=2) if stale else day,12)} for j,s in enumerate(statuses)]
        team = {"id":tid,"displayName":name}
        teams.append({"homeAway":side,"team":team})
        if not missing or side=="home":
            groups.append({"team":team,"injuries":players})
    report = {"header":{"league":{"abbreviation":league.upper()}, "id":str(1000+i),
                        "competitions":[{"date":start,"competitors":teams,"status":{"type":{"state":"pre"}}}]},
              "injuries":groups}
    url = f"https://site.api.espn.com/apis/site/v2/sports/{A.ROUTES[league]}/summary?event={1000+i}"
    capture = {"url":url,"final_url":url,"http_status":200,"retrieved_at_utc":stamp(day,16),"response":A.put(root,report)}
    parent = {"league":league.upper(),"actionable":False,"as_of_utc":stamp(day,14),"generated_at_utc":stamp(day,15),
              "forecasts":[{**event,"model_id":PARENTS[league],"forecast_status":"FORECAST_GENERATED",
                            "action_authority":False,"diagnostics":{"home_margin":base}}]}
    packet = {"event":event,"league":league,"team_report":A.put(root,capture),"parent_card":A.put(root,parent)}
    result = {"packet":packet,"cutoff":cutoff}
    if train:
        score = base-2*sets[0]-sets[1]+2*sets[2]+sets[3]
        margin = -7 if score < -2 else -1 if score <= 0 else 2 if score<3 else 8
        sides = [dict(t,score=str(20+margin if t["homeAway"]=="home" else 20)) for t in teams]
        final = {"events":[{"id":str(1000+i),"date":start,"competitions":[{"competitors":sides,
                 "status":{"type":{"completed":True,"state":"post","name":"STATUS_FINAL"},"period":4}}]}]}
        source = A.put(root,final)
        card = {**event,"league":league.upper()}
        rec = {"source_url":results.source_urls(card)[0],"fetched_at_utc":stamp(day,23),
               "raw_path":source["path"],"source_sha256":source["sha256"]}
        result.update(final_source=source,final_observation=A.put(root,results.parse_espn(final,card,rec)))
    return result


def execute(root, fit_ref, case, destination, native_package=None):
    packet=case["packet"]; event=packet["event"]; league=packet["league"]
    bundle = {"league":league,"fit":fit_ref,"events":{event["event_id"]:packet}}
    manifest = root / f"{D.digest(bundle)}.json"
    manifest.write_text(json.dumps(bundle))
    out = A.stage_event(manifest,destination,league,event,case["cutoff"],1000,native_package=native_package)
    row = normalize(event,out)
    row["grading"] = {"eligibility_reason":"REGISTRATION_ATTESTATION_REQUIRED"}
    card = {"league":league.upper(),"card_date":"2027-01-20","requested_as_of_utc":case["cutoff"],
            "as_of_utc":case["cutoff"],"generated_at_utc":"2027-01-20T17:01:00+00:00","forecasts":[row],
            "action_authority":False,"pit_provenance":{"pit_status":"PIT_ORDERED",
            "source_fetches":[{"fetched_at_utc":"2027-01-20T16:00:00Z"}],"max_source_timestamp_utc":"2027-01-20T16:00:00Z"}}
    base = {"kind":"contract","product":"margin","settlement":A.TERMS[league],"provider":"Synthetic canary",
            "home":event["home_team"],"away":event["away_team"],"event_start":event["start_time_utc"],
            "source_sha256":"a"*64, "american_odds":-110, "observed":"2027-01-20T16:00:00Z","retrieved":"2027-01-20T16:01:00Z"}
    quotes = [dict(base,line=-1.5,side="HOME"), dict(base,line=1.5,side="AWAY")]
    detail = build(card,source_root=destination,context={"league":league,"phase":"pregame","events":{event["event_id"]:quotes}})
    # Controlled review and registry clocks attest only the synthetic software test.
    detail["created_at_utc"] = "2027-01-20T17:01:10Z"
    (destination/"forecast_review.json").write_text(json.dumps(detail))
    (destination/"diagnostic_card.json").write_text(json.dumps(card))
    item = detail["rows"][0]
    card_admission.prewrite(card,destination)
    visible = summary_row(league,row,item,destination,True,case["cutoff"])
    assert visible["spread_forecast"] and item["contracts"][0]["snapshot"]==quotes[0]
    return row, item, card


def native_package(league,case):
    """Synthetic upstream fitted constant margin for the ordinary package-based entry point."""
    from models.current import common, baseline
    import hashlib
    event = {**case["packet"]["event"],"neutral_site":False}
    n = len(baseline.FEATURES)
    head={"kind":"linear","intercept":2.0,"coefficient":[0.0]*n,"impute":[0.0]*n,"mean":[0.0]*n,"scale":[1.0]*n}
    material={"model":{"margin":head},"state":{},"prior":10.0}
    pins={path:hashlib.sha256((common.ROOT/path).read_bytes()).hexdigest() for path in
          ("models/current/common.py","models/current/linear.py","models/current/baseline.py")}
    return {"league":league,"model_id":PARENTS[league],"schema":"sports.current_research_package.v1",
            "training_cutoff_utc":"2026-01-01T00:00:00Z","captured_at_utc":case["cutoff"], "code_pins":pins,
            "source_fetches":[{"fetched_at_utc":case["cutoff"]}],"team_state":{},"fitted_model":material["model"],
            "model_sha256":D.digest(material),"events":[event],"action_authority":False,"prior":10.0}


def test_both_leagues_end_to_end(tmp_path):
    output = {}
    for league in A.IDS:
        root=tmp_path / league
        history=[specimen(root,league,i,train=True) for i in range(64)]
        wrong_final = {**history[0],"final_source":history[1]["final_source"]}
        with pytest.raises(ValueError,match="AVAILABILITY_TRAINING_FINAL_EVENT"):
            A.fit(root,[wrong_final],league,"2025-04-01T10:00:00Z")
        trained=A.fit(root,history,league,"2025-04-01T10:00:00Z")
        A.retain_training_history(root,root/"training",history)
        training_case=history[0]
        assert A.load(root/"training",training_case["final_source"])==A.load(root,training_case["final_source"])
        assert trained["training_manifest"][0]["final_source_sha256"]==training_case["final_source"]["sha256"]
        fit_ref=A.put(root,trained)
        initial=specimen(root,league,900)
        changed=specimen(root,league,900,status="Out")
        with pytest.raises(ValueError,match="AVAILABILITY_FIT_UNENROLLED"):
            execute(root,fit_ref,initial,root/"unapproved")
        with patch.dict(A.ENROLLED_FITS,{league:{fit_ref["sha256"]}}):
            before, first, card=execute(root,fit_ref,initial,root/"issued")
            winner_bytes=(root/"issued/draws"/f"{league.upper()}_1900"/"winner_draws.npy").read_bytes()
            identical, repeat, _=execute(root,fit_ref,initial,root/"issued")
            assert identical==before and first==repeat
            assert winner_bytes==(root/"issued/draws"/f"{league.upper()}_1900"/"winner_draws.npy").read_bytes()
            after, other, _=execute(root,fit_ref,changed,root/"amended")
            packaged, packaged_review, _ = execute(root,fit_ref,initial,root/"native-package",native_package(league,initial))
            assert packaged["model_input_snapshot"] == before["model_input_snapshot"]
            assert packaged["diagnostics"] == before["diagnostics"]
            assert packaged_review["contracts"][0]["probabilities"] == first["contracts"][0]["probabilities"]
            x,y=before["model_input_snapshot"],after["model_input_snapshot"]
            assert y=={**x,"home_out":x["home_out"]+1,"home_uncertain":x["home_uncertain"]-1}
            assert before["input_snapshot_hash"]!=after["input_snapshot_hash"]
            assert before["diagnostics"]["home_win"]!=after["diagnostics"]["home_win"]
            assert first["contracts"][0]["probabilities"]!=other["contracts"][0]["probabilities"]
            law=first["products"]["margin"]
            assert D.price(law,-2.5,"HOME")["win"] <= D.price(law,-1.5,"HOME")["win"]
            tampered=deepcopy(first); tampered["contracts"][0]["probabilities"]["win"]+=.001
            with pytest.raises(ValueError,match="AVAILABILITY_(RECEIPT|SPREAD_BINDING)"):
                A.verify(before,tampered,root/"issued",initial["cutoff"])
            for why,case in (("AVAILABILITY_STALE",specimen(root,league,900,stale=True)),
                             ("AVAILABILITY_MISSING",specimen(root,league,900,missing=True))):
                held=root/why
                with pytest.raises(ValueError,match=why):
                    execute(root,fit_ref,case,held)
                assert not list(held.rglob("winner_draws.npy"))
            canonical=root/"canonical"
            card_path=root/"issued"/"diagnostic_card.json"
            artifact={"run_id":1,"id":1,"digest":"sha256:"+"1"*64,"created_at":"2027-01-20T17:02:00Z"}
            with patch.object(registry,"utcnow",return_value="2027-01-20T17:03:00Z"):
                first_register=registry.register(card_path,canonical,1,artifact)
                durable=(canonical/"registry.json").read_bytes()
                retry=registry.register(card_path,canonical,1,artifact)
            assert len(first_register["added"])==1 and retry["added"]==[] and (canonical/"registry.json").read_bytes()==durable
            receipt=next(iter(json.loads(durable)["forecasts"].values()))
            registry.verify_receipt(canonical,receipt)
            products=A.load(canonical,receipt["availability_product_evidence"])["published_products"]
            assert products==first["availability_receipts"]
            stored=before["availability_execution"]
            preserved=A.load(canonical,stored["packet"]["team_report"])["response"]
            assert A.raw(canonical,preserved)==A.raw(root/"issued",preserved)
            # Receipts must stand on permanent inputs even after hosted artifacts have expired.
            (canonical/preserved["path"]).write_bytes(b"{}")
            with pytest.raises(ValueError,match="SOURCE_DIGEST"):
                registry.verify_receipt(canonical,receipt)
            output[league]={"registered_product_evidence_sha256":receipt["availability_product_evidence"]["sha256"],
                            "products_read_back":len(products),"model_id":A.IDS[league],"fit_sha256":fit_ref["sha256"],
                            "questionable":first["availability_receipts"],"out":other["availability_receipts"],
                            "home_probability_before":before["diagnostics"]["home_win"],
                            "home_probability_after":after["diagnostics"]["home_win"],
                            "exact_retry_identical":True,"source":"SYNTHETIC_RESEARCH_ONLY"}
    if destination:=os.getenv("SPORTS_PRO_AVAILABILITY_REPORT"):
        Path(destination).write_text(json.dumps({"sports":output,"github_sha":os.getenv("GITHUB_SHA"),
            "run_id":os.getenv("GITHUB_RUN_ID"),"predictive_validation":False,"action_authority":False},indent=2)+"\n")


def test_dec06_source_ages_and_empty_team_groups_are_visible(tmp_path):
    import gzip
    import hashlib
    from collections import Counter
    fixture = Path(__file__).parent/"fixtures/dec06_pro_availability.json.gz"
    data = gzip.decompress(fixture.read_bytes())
    assert hashlib.sha256(data).hexdigest()=="33e696ff777f37c32716c896753a58aecdbf8793f8c0ad833d67e7d32e2b1807"
    archive=json.loads(data)
    held=Counter()
    empty=[]
    for case in archive["rows"]:
        body=case["body_extract"]
        h=body["header"]; c=h["competitions"][0]
        teams={r["homeAway"]:r["team"] for r in c["competitors"]}
        league=h["league"]["abbreviation"].lower()
        event={"event_id":case["event_id"],"start_time_utc":c["date"]}
        for side,t in teams.items():
            event[side+"_team"]=t["displayName"]
            event[side+"_id"]=t["id"]
        source=A.put(tmp_path,body)
        capture={"url":case["url"],"final_url":case["url"],"http_status":200,
                 "retrieved_at_utc":case["retrieved"],"response":source}
        packet={"event":event,"league":league,"team_report":A.put(tmp_path,capture)}
        if any(not g["injuries"] for g in body["injuries"]):
            empty.append(event["event_id"])
        dates=[D.stamp(i["date"]) for g in body["injuries"] for i in g["injuries"]]
        assert max(D.stamp(case["cutoff"])-x for x in dates)>A.REPORT_TTL
        with pytest.raises(ValueError,match="AVAILABILITY_(MISSING|STALE)"):
            A.report_features(tmp_path,packet,case["cutoff"])
        held[league]+=1
    assert held=={"nba":7,"nhl":6}
    assert sorted(empty)==["NBA:401937101","NHL:401892875"]


def test_source_identity_and_rehashed_omissions(tmp_path):
    for league in A.IDS:
        case = specimen(tmp_path,league,800)
        packet = case["packet"]
        capture = A.load(tmp_path,packet["team_report"])
        original = A.load(tmp_path,capture["response"])
        for issue, reason in (("missing_team","AVAILABILITY_MISSING"),("repeated_team","AVAILABILITY_MISSING"),
                              ("duplicate_athlete","AVAILABILITY_PLAYER_OR_STATUS"),
                              ("wrong_event","AVAILABILITY_EVENT_IDENTITY")):
            body = deepcopy(original)
            if issue=="missing_team":
                body["injuries"].pop()
            elif issue=="repeated_team":
                body["injuries"][1]=body["injuries"][0]
            elif issue=="duplicate_athlete":
                body["injuries"][1]["injuries"][0]["athlete"]=body["injuries"][0]["injuries"][0]["athlete"]
            else:
                body["header"]["id"]="10"
            altered = {**packet,"team_report":A.put(tmp_path,{**capture,"response":A.put(tmp_path,body)})}
            with pytest.raises(ValueError,match=reason):
                A.report_features(tmp_path,altered,case["cutoff"])


@pytest.mark.parametrize("league", sorted(A.IDS))
def test_report_must_last_until_start_and_both_teams_must_be_bound(tmp_path, league):
    case = specimen(tmp_path, league, 44)
    packet = case["packet"]
    capture = A.load(tmp_path, packet["team_report"])
    source = A.load(tmp_path, capture["response"])
    for group in source["injuries"]:
        for player in group["injuries"]:
            player["date"] = "2027-01-19T20:00:00+00:00"
    def packet_from_source():
        return {**packet, "team_report": A.put(tmp_path, {**capture, "response": A.put(tmp_path, source)})}
    _, observations = A.report_features(tmp_path, packet_from_source(), case["cutoff"])
    assert {obs["team_id"] for obs in observations} == {"1", "2"}
    # Fresh at 17:00 cutoff; a one-second excess by 20:00 start must still hold the fixture.
    source["injuries"][0]["injuries"][0]["date"] = "2027-01-19T19:59:59+00:00"
    with pytest.raises(ValueError, match="AVAILABILITY_STALE"):
        A.report_features(tmp_path, packet_from_source(), case["cutoff"])


def test_preflight_collects_all_source_and_fit_holds(tmp_path):
    from scripts.capture_availability_reports import preflight_holds

    packets = [specimen(tmp_path, "nba", i)["packet"] for i in (71, 72, 73)]
    events = [dict(p["event"], slate_date="2027-01-20") for p in packets]
    bundle = {"league":"nba", "evaluated_utc":"2027-01-20T17:00:00Z",
              "events":{p["event"]["event_id"]:p for p in packets[:2]}}
    packets[0]["hold"] = {"reason":"AVAILABILITY_STALE"}
    result = preflight_holds(bundle, events, "2027-01-20", "nba", fit_enrolled=True)
    assert [(r["event_id"], r["reason"]) for r in result] == [
        ("NBA:1071", "AVAILABILITY_STALE"), ("NBA:1073", "AVAILABILITY_MISSING")]
    result = preflight_holds(bundle, events, "2027-01-20", "nba", fit_enrolled=False)
    assert [r["reason"] for r in result] == ["AVAILABILITY_FIT_UNENROLLED"] * 3
    assert [r["source_hold"] for r in result] == [
        {"reason":"AVAILABILITY_STALE"}, None, {"reason":"AVAILABILITY_MISSING"}]


@pytest.mark.parametrize("league",["nba","nhl"])
def test_age_audit_keeps_both_missing_and_stale_evidence(tmp_path, league):
    from scripts.capture_availability_reports import report_age_audit
    case = specimen(tmp_path, league, 1, missing=True, stale=True)
    packet = case["packet"]
    packet["hold"] = {"reason": "AVAILABILITY_MISSING"}
    bundle = {"league":league, "events": {packet["event"]["event_id"]:packet}, "evaluated_utc":case["cutoff"]}
    original = deepcopy(bundle)
    result = report_age_audit(tmp_path, bundle)
    assert bundle == original and not result["registration_eligible"] and not result["action_authority"]
    assert not result["fit_supplied"] and result["max_age_seconds"] == 86400
    row, = result["rows"]
    assert row["source_hold"] == "AVAILABILITY_MISSING" and row["age_check"] == "COUNTED"
    assert [(t["entries"],t["expired_at_start"]) for t in row["teams"]] == [(0,0),(2,2)]
    assert "athlete" not in json.dumps(result)
    packet["event"]["home_id"] = "99"
    assert report_age_audit(tmp_path,bundle)["rows"][0]["age_check"] == "UNVERIFIABLE"
    packet["event"]["home_id"] = "1"
    packet["team_report"]["sha256"] = "0"*64
    assert report_age_audit(tmp_path,bundle)["rows"][0]["age_check"] == "UNVERIFIABLE"
    del packet["team_report"]
    assert report_age_audit(tmp_path,bundle)["rows"][0]["age_check"] == "NO_CAPTURE"
