"""Audit the actual staged E01 rows against retained canonical evidence. Never fit.

A Winner/market quote receipt is not an earlier-only point forecast receipt.
A verified final does not establish the point parent's historical availability.
No candidate is promoted merely by a matching event or residual sign.
"""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import sys
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.canonical_results import verify_result_source

def sha(raw): return hashlib.sha256(raw).hexdigest()
def canon(r):return json.dumps(r,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def need(ok,msg):
    if not ok:raise ValueError(msg)

def residual(actual,forecast):
    need(type(actual) in (int,float) and type(forecast) in (int,float) and math.isfinite(actual) and math.isfinite(forecast),"NONFINITE")
    return actual-forecast

def corrected_center(forecast,mean_actual_minus_forecast):
    need(all(type(x) in (int,float) and math.isfinite(x) for x in (forecast,mean_actual_minus_forecast)),"NONFINITE")
    return forecast+mean_actual_minus_forecast

def aware(s):
    t=datetime.fromisoformat(s.replace("Z","+00:00"))
    need(t.utcoffset() is not None,"NAIVE_CLOCK")
    return t

def chronology(parent_fit,forecast,start,result_available,new_fit):
    try:return aware(parent_fit)<=aware(forecast)<aware(start)<=aware(result_available)<aware(new_fit)
    except (ValueError,TypeError,AttributeError):return False

def read_rows(z,path):
    raw=z.read(path)
    if path.endswith(".csv"): rows=list(csv.DictReader(io.StringIO(raw.decode())))
    else:rows=[json.loads(line) for line in gzip.decompress(raw).splitlines()]
    return raw,rows

def main():
    if os.environ.get("GITHUB_ACTIONS")!="true":raise SystemExit("HOSTED_ONLY")
    p=argparse.ArgumentParser()
    p.add_argument("--intake",type=Path,required=True)
    for k in ("nba","cbb","cbb-historical"):p.add_argument("--"+k,type=Path,required=True)
    a=p.parse_args()
    m=json.loads((a.intake/"candidate_intake_manifest.json").read_bytes())
    raw=(a.intake/m["candidate_file"]).read_bytes()
    need(sha(raw)==m["candidate_sha256"] and m["admitted_rows"]==0,"INTAKE_BINDING")
    rows=[json.loads(line) for line in gzip.decompress(raw).splitlines()]
    need(len(rows)==m["staged_product_rows"]==13554,"INTAKE_CENSUS")
    zips={k:ZipFile(getattr(a,k)) for k in ("nba","cbb","cbb_historical")}
    for src in m["sources"]:
        path=getattr(a,src["source"])
        need(sha(path.read_bytes())==src["sha256"],"SOURCE_ARCHIVE")
    reg_path=ROOT/"data/grading/canonical/registry.json"
    ledger_path=ROOT/"data/grading/canonical/ledger.jsonl"
    registry=json.loads(reg_path.read_bytes())["forecasts"]
    indexed=defaultdict(list); grades=defaultdict(list); market=defaultdict(list)
    for k,r in registry.items():
        need(k==r["receipt_id"],"REGISTRY_KEY")
        indexed[(r["league"],r["event_id"])].append(r)
    for line in ledger_path.read_text().splitlines():
        if line.strip():
            g=json.loads(line);grades[(g["league"],g["event_id"])].append(g)
    for path in sorted((ROOT/"data/grading/canonical/market_products/receipts").glob("*.json")):
        r=json.loads(path.read_bytes())["contract"]
        market[(r["league"],r["event_id"])].append({"product":r["quote"]["product"],"model_id":r["model_id"],"file_sha256":sha(path.read_bytes())})
    cells=defaultdict(Counter); results=[]; cache={}; unique=set()
    # Legacy empirical sign is independently checked, not a fit.
    legacy=json.loads((ROOT/"data/research/distribution_replay_20261007/nba/total_empirical.json").read_bytes())
    mean=sum(legacy["residuals"])/len(legacy["residuals"])
    need(mean<0 and math.isclose(corrected_center(220.,mean)-220.,mean,abs_tol=1e-12),"LEGACY_SIGN")
    for r in rows:
        group=r["source_group"];product=r["product"];cell=(group,product);key=(r["league"],r["event_id"])
        need((group,product,r["event_id"]) not in unique,"DUPLICATE")
        unique.add((group,product,r["event_id"]))
        need(r["admitted_for_fit"] is False and r["eligible_for_confirmation"] is False and r["original_historical_asof_verified"] is False,"QUARANTINE")
        k=(group,r["archive_member"])
        if k not in cache:cache[k]=read_rows(zips[group],r["archive_member"])
        member,src_rows=cache[k]
        src=src_rows[r["source_row_number"]-1]
        need(sha(member)==r["member_sha256"] and sha(canon(src))==r["source_row_sha256"],"ROW_BINDING")
        if group=="cbb_historical":
            need(r["event_id"]=="CBB:"+src["id"] and r["event_day"]==src["day"],"HISTORICAL_ROW_ID")
            point,actual=float(src[product]),float(src["actual_"+product])
        else:
            need(r["event_id"]==src["event_id"] and r["event_day"]==src["date"],"ROW_ID")
            point=float(src["baseline_inputs"][product])
            actual=src["home_score"]-src["away_score"] if product=="margin" else src["home_score"]+src["away_score"]
        need(point==r["point_forecast"] and actual==r["observed_outcome"],"ROW_VALUE")
        e=residual(actual,point)
        need(math.isclose(e,r["residual_actual_minus_forecast"],abs_tol=1e-12) and math.isclose(corrected_center(point,e),actual,abs_tol=1e-10),"RESIDUAL_POLARITY")
        c=cells[cell];c["product_rows"]+=1;c["source_rows_and_sign_verified"]+=1
        candidates=indexed.get(key,[]);known=grades.get(key,[])
        if candidates:c["winner_registry_event_matches"]+=1
        if market.get(key):c["priced_contract_event_matches"]+=1
        verified=[]
        for g in known:
            try:
                result=g["result_source"]
                raw_path=(ROOT/result["raw_path"]).resolve()
                need(raw_path.is_relative_to(ROOT) and raw_path.is_file(),"RAW_PATH")
                need(verify_result_source(result,ROOT) is True,"RESULT_SOURCE")
                need(result["status"]=="FINAL" and result["event_id"]==r["event_id"] and result["league"]==r["league"],"RESULT_ID")
                need(result["score_period"]=="FULL_GAME","RESULT_PERIOD")
                score=result["home_score"]-result["away_score"] if product=="margin" else result["home_score"]+result["away_score"]
                need(score==actual,"RESULT_VALUE_MISMATCH")
                if group=="cbb_historical":raise ValueError("HISTORICAL_ORIENTATION_IDS_NOT_RETAINED")
                # Check the actual ESPN side IDs in raw bytes, not labels.
                event=[x for x in json.loads(raw_path.read_bytes())["events"] if str(x["id"])==r["event_id"].split(":")[1]]
                need(len(event)==1,"RAW_EVENT")
                comp,=event[0]["competitions"]
                pair={t["homeAway"]:str(t["team"]["id"]) for t in comp["competitors"]}
                need(pair=={"home":str(src["home"]),"away":str(src["away"])},"RESULT_SIDE_IDS")
                if r.get("source_start_utc"):need(aware(r["source_start_utc"])==aware(result["start_time_utc"]),"START_MISMATCH")
                verified.append({"source_sha256":result["source_sha256"],"fetched_at_utc":result["fetched_at_utc"],"receipt_id":g["receipt_id"]})
            except (KeyError,TypeError,ValueError,OSError,IndexError):
                c["result_join_refusals"]+=1
        if verified:c["canonical_final_rows_verified"]+=1
        # Winner receipts and priced law probabilities do not provide an exact
        # earlier-only point receipt for these staged model/fit identities.
        c["exact_parent_point_receipts_admitted"]+=0
        c["admitted_fit_rows"]+=0
        c["blocked_parent_fit_cutoff"]+=1;c["blocked_forecast_cutoff_receipt"]+=1
        if not verified:c["blocked_exact_result_source"]+=1
        results.append({"group":group,"product":product,"event_id":r["event_id"],
                        "source_row_sha256":r["source_row_sha256"],
                        "sign_verified":True,"winner_event_receipts":[x["receipt_id"] for x in candidates],
                        "priced_contract_matches":market.get(key,[]),"verified_final_sources":verified,
                        "parent_fit_cutoff_verified":False,"exact_parent_point_forecast_receipt_verified":False,
                        "admitted":False,"status":"BLOCKED_PARENT_POINT_AND_CUTOFF_RECEIPTS"})
    for z in zips.values():z.close()
    summary={"schema":"sports.research.v3_e01_receipt_binding_audit.v1","status":"BLOCKED_NO_AUTHENTICATED_PARENT_POINT_COHORT",
             "intake_sha256":sha(raw),"registry_sha256":sha(reg_path.read_bytes()),"ledger_sha256":sha(ledger_path.read_bytes()),
             "registry_winner_receipts":len(registry),"priced_contract_receipts":sum(map(len,market.values())),
             "legacy_nba_total_mean_actual_minus_forecast":mean,"legacy_addition_example":{"parent":220.,"corrected":corrected_center(220.,mean)},
             "rows_verified":len(results),"admitted_fit_rows":0,"cells":[{"source":s,"product":p,**dict(c)} for (s,p),c in sorted(cells.items())],
             "fit_performed":False,"forecast_generated":False,"canonical_registrations_created":0,"production_admission":False,"action_authority":False,"market_overlay":False,"official_units":0}
    (a.intake/"receipt_binding_audit.json").write_text(json.dumps(summary,indent=2,sort_keys=True)+"\n")
    (a.intake/"receipt_binding_rows.jsonl.gz").write_bytes(gzip.compress(b"".join(canon(r)+b"\n" for r in results),mtime=0))
    print(json.dumps(summary,sort_keys=True))
if __name__=="__main__":main()
