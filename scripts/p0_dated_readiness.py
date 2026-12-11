"""Run-scoped readiness successor for retained Dec 11 acquisition; never issue forecasts.

The old committed runtime pointer remains untouched. A dated candidate is materialized
in a separate directory and evaluated by the existing runtime_readiness implementation.
A source census is not feature readiness and never proves league-wide emptiness.
"""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from zipfile import ZipFile
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from harness.current_sports_data import LEAGUES, immutable_json, runtime_readiness, slate_clock, instant

DAY="2026-12-11"
RUN="48786704716"
PT=ZoneInfo("America/Los_Angeles")
UTC=timezone.utc
PINS={
    "operational":(16524341814,"6684802ee88bc93ae4c87821d8e1091caa6e7d54272e352be5c5377cb23e8f9a",169),
    "recovery":(16522572935,"1fd604317212d310e60eb675706873ec17628fdb3169c26e3ab5f797d56b0f2b",38),
    "census":(16523332140,"a5c27319b4df6462a2c35265ea2e51bf971182a5d0bef602f308da2abe150053",21),
    "observer":(16492760000,"3f2bc2a667975d1250b176af12a852ac0f2cb5e442e5ff17974475f2c04b7498",1)
}

def sha(raw):return hashlib.sha256(raw).hexdigest()
def need(ok,reason):
    if not ok:raise ValueError(reason)
def read_json(z,n):return json.loads(z.read(n))

def validate_manifest(z,path,count):
    m=read_json(z,path)
    need(len(m)==count and len(set(z.namelist()))==len(z.namelist()),"MANIFEST_CENSUS:"+path)
    need(set(z.namelist())==set(m)|{path},"MANIFEST_MEMBERS:"+path)
    for k,v in m.items():need(sha(z.read(k))==v,"MEMBER_DIGEST:"+k)
    return m

def stage(z,key):
    validate_manifest(z,"stage_manifest.json",PINS[key][2])
    r=read_json(z,"stage_receipt.json")
    prefix=DAY+"/"+key+"/"
    need(r["date"]==DAY and str(r["run_id"])==RUN and r["bundle"]==prefix[:-1]
         and r["action_authority"] is False and r["official_units"]==0,"STAGE_BINDING")
    raw=z.read(prefix+"manifest.json");m=json.loads(raw)
    need(sha(raw)==r["bundle_manifest_sha256"],"BUNDLE_MANIFEST")
    for k,v in m.items():need(sha(z.read(prefix+k))==v,"BUNDLE_MEMBER:"+k)
    report=read_json(z,prefix+"report.json")
    need(report["source_capture_only"] is True and report["action_authority"] is False,"SOURCE_ONLY")
    return r,report

def census(z):
    validate_manifest(z,"manifest.json",PINS["census"][2])
    c=read_json(z,"census.json")
    need(c["date"]==DAY and c["action_authority"] is False and c["official_units"]==0,"CENSUS_ID")
    seen={k:{} for k in (*LEAGUES,"cbb")}; times=[]; counts=Counter()
    by_source={k:[] for k in seen}
    for r in c["sources"]:
        l=r["league"];need(l in seen and r["kind"]=="schedule" and r["status"]=="CAPTURED" and r["url"]==r["final_url"],"SOURCE_CAPTURE")
        raw=z.read(r["raw_path"]);need(sha(raw)==r["raw_sha256"],"RAW_DIGEST")
        b=json.loads(raw);need(not b.get("error") and not b.get("errors") and isinstance(b.get("events"),list) and len(b["events"])<1000,"SOURCE_CENSUS")
        t=instant(r["retrieved_at_utc"]);need(instant(r["requested_at_utc"])<=t and t.astimezone(PT).date().isoformat()==DAY,"SOURCE_CLOCK")
        times.append(t);counts[l]+=1;by_source[l].append({"url":r["url"],"sha256":r["raw_sha256"],"retrieved_at_utc":r["retrieved_at_utc"],"provider_observed_at_utc":r.get("provider_observed_at_utc")})
        for e in b["events"]:
            start=instant(e["date"])
            if start.astimezone(PT).date().isoformat()!=DAY:continue
            eid=str(e["id"]);comp,=e["competitions"]
            sides={s["homeAway"]:s["team"]["displayName"] for s in comp["competitors"]}
            need(len(comp["competitors"])==2 and set(sides)=={"home","away"} and str(comp["id"])==eid,"EVENT_ID")
            item={"event_id":l.upper()+":"+eid,"start_utc":start.isoformat(),"home":sides["home"],"away":sides["away"],"status":comp["status"]["type"]["name"]}
            need(eid not in seen[l] or seen[l][eid]==item,"EVENT_CONFLICT")
            seen[l][eid]=item
    need(dict(counts)=={l:6 if l=="cfb" else 3 for l in seen},"SOURCE_WINDOW_CENSUS")
    for l,events in seen.items():
        expected=c["leagues"][l]
        need(expected["events"]==events and expected["count"]==len(events) and not expected["failed_sources"],"CENSUS_READBACK:"+l)
        need(expected["scope"]=="CAPTURED_PROVIDER_ONLY","CENSUS_SCOPE")
    return seen,by_source,min(times),max(times)

def observer_receipt(z):
    need(z.namelist()==["observer.json"],"OBSERVER_CENSUS")
    j=read_json(z,"observer.json")
    due,actual,deadline,observed=map(instant,(j["slot"],j["actual_start"],j["alert_deadline"],j["as_of"]))
    need(j["status"]=="START_LATE" and j["run_ids"]==[48724075464] and actual>deadline>=due and actual<=observed and j["forecast_or_capture_verified"] is False,"OBSERVER_CLOCK")
    return {**j,"delay_seconds":(actual-due).total_seconds(),"interpretation":"VERIFIED_LATE_START_NOT_MISSING_CLOCK"}

def main():
    if os.environ.get("GITHUB_ACTIONS")!="true":raise SystemExit("HOSTED_ONLY")
    p=argparse.ArgumentParser()
    for k in PINS:p.add_argument("--"+k,type=Path,required=True)
    p.add_argument("--output",type=Path,required=True);a=p.parse_args()
    archive_receipts=[]
    for k,(aid,digest,count) in PINS.items():
        need(sha(getattr(a,k).read_bytes())==digest,"ARCHIVE_DIGEST:"+k)
        archive_receipts.append({"role":k,"artifact_id":aid,"archive_sha256":digest,"expected_manifest_entries":count})
    with ZipFile(a.operational) as z:op,op_report=stage(z,"operational")
    with ZipFile(a.recovery) as z:rec,rec_report=stage(z,"recovery")
    with ZipFile(a.census) as z:events,sources,first,last=census(z)
    with ZipFile(a.observer) as z:obs=observer_receipt(z)
    failures=[{"league":r.get("league"),"kind":r.get("kind"),"url":r.get("url"),"error_type":r.get("error_type"),"raw_sha256":r.get("raw_sha256")} for r in rec_report["sources"]+rec_report["binary_sources"] if r["status"]!="CAPTURED"]
    need(len(failures)==rec["source_failures"]==1 and failures[0]["league"]=="wnba","RECOVERY_FAILURE_CENSUS")
    need(sum(map(len,events.values()))==23,"FIXTURE_COUNT")
    # Earliest acquisition is conservative freshness anchor. Do not use this run's
    # clock or current retrieval of the ZIP to refresh the underlying source.
    clock=slate_clock(first.isoformat())
    rows=[]
    for l,ev in events.items():
        rows.append({"league":l,"slate_date":DAY,"acquired_slate_games":len(ev),
                     "expected_slate_games":None,"provider_scope_count":len(ev),
                     "schedule_status":"PROVIDER_SCOPE_OBSERVED" if ev else "PROVIDER_SCOPE_EMPTY",
                     "feature_status":"UNVERIFIED_FOR_FORECAST","forecast_ready":False,
                     "scope":"CAPTURED_PROVIDER_ONLY","canonical_schedule_complete":False,
                     "sources":sources[l]})
    a.output.mkdir(parents=True,exist_ok=False)
    candidate=a.output/"candidate-root";directory=candidate/"data/current/20261211-source-replay"
    status={"schema":"sports.current_state.v1","clock":clock,
            "code_base":op["code_sha"],"leagues":[r for r in rows if r["league"] in LEAGUES],
            "all_eight_league_source_status":rows,"all_models_current":False,
            "source_receipts":archive_receipts,"source_only":True,"model_refits_performed":False,
            "historical_forecasts_modified":False,"action_authority":False}
    digest=immutable_json(directory/"status.json",status)
    immutable_json(candidate/"data/current/runtime.json",{"schema":"sports.current_runtime.v1","status_path":"data/current/20261211-source-replay/status.json","status_sha256":digest,"ttl_hours":6,"default_timezone":PT.key,"candidate_only":True})
    now=datetime.now(UTC)
    frozen=runtime_readiness(candidate,last.isoformat())
    later=runtime_readiness(candidate,(first+timedelta(hours=6,seconds=1)).isoformat())
    current=runtime_readiness(candidate,now.isoformat())
    legacy=runtime_readiness(ROOT,now.isoformat())
    need(frozen["status"]=="PARTIAL" and later["status"]=="STALE_SNAPSHOT","READINESS_REPLAY")
    from scripts.current_recovery import current_jobs
    jobs=current_jobs()
    job_rows=[{"job_id":k,"status":jobs[k]["status"],"units_done":jobs[k]["units_done"],"units_total":jobs[k]["units_total"],"deadline_utc":jobs[k]["deadline_utc"]} for k in ("RJ-005-WNBA-FEATURE-PIPELINE","RJ-006-NFL-MODEL-RESTORATION")]
    receipt={"schema":"sports.research.p0_readiness_successor.v1","status":"SOURCE_SNAPSHOT_REBUILT_PARTIAL_NOT_RELEASE_READY","original_run_id":RUN,
             "run_id":os.environ.get("GITHUB_RUN_ID"),"actual_source_clock":clock,"last_census_capture_utc":last.isoformat(),
             "fixture_count":23,"league_rows":rows,"source_archives":archive_receipts,"manifest_entries_verified":228,
             "operational_source_failures":op["source_failures"],"recovery_failures":failures,
             "legacy_readiness":legacy,"candidate_as_of_original_capture":frozen,
             "candidate_readiness_at_actual_run":current,"candidate_after_ttl":later,
             "observer":obs,"open_recovery_jobs":job_rows,
             "runtime_pointer_installed":False,"global_health_override":False,"forecast_generated":False,
             "canonical_registrations":0,"production_admission":False,"action_authority":False,"market_overlay":False,"official_units":0}
    immutable_json(a.output/"readiness-receipt.json",receipt)
    print(json.dumps({k:receipt[k] for k in ("status","fixture_count","manifest_entries_verified","legacy_readiness","candidate_as_of_original_capture","candidate_readiness_at_actual_run","candidate_after_ttl","observer","open_recovery_jobs","recovery_failures")},sort_keys=True))
if __name__=="__main__":main()
