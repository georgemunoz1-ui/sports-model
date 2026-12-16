"""Stage retained parent-specific point residual rows, without fitting or forecasting.

Source hashes establish the retained archive bytes, NOT contemporaneous observation.
Do not turn a row hash into a forecast or result-source receipt. Output is quarantined.
"""
import argparse
import csv
from datetime import date, datetime
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import subprocess
from zipfile import ZipFile

SOURCES = {
    "nba": {"artifact_id": 16195572410, "run_id": 48123286215,
            "sha256": "449ce7dae939679468c14ca08e5a5f458d218f504d9336c4f4253138e6adfd0e",
            "entries": 99, "events": 967, "first": "2025-10-21", "last": "2026-04-12",
            "prefix": "nba/nba_native/2026/nba.fixed_parent.8b20d506d255dd14.research-a98255d72c",
            "model_id": "nba.fixed_parent.8b20d506d255dd14.research"},
    "cbb": {"artifact_id": 16194124576, "run_id": 48123286215,
            "sha256": "7fc48e0156ecac0af1384a9d450ea5573e1549d278b4b7152e73aee97b2da303",
            "entries": 14, "events": 63, "first": "2026-11-23", "last": "2026-12-04",
            "prefix": "cbb/cbb/2026-27/cbb.men.d1.opponent_adjusted_score_residual.v1.research-05b4caf297",
            "model_id": "cbb.men.d1.opponent_adjusted_score_residual.v1.research"},
    "cbb_historical": {"artifact_id": 16523042422, "run_id": 48786704716,
            "sha256": "34c8cdf92ee8a744c5e758c8c100877d62f5b23663f6ec57f5986964c447f259",
            "entries": 63, "events": 5747, "first": "2025-11-03", "last": "2026-04-06",
            "prefix": "native/historical_rows.csv"}
}
# Explicit contract fields needed for fit_residuals in discrete_research.py; no
# missing field is synthesized from the archive's creation clock or row digest.
UNBOUND = ["forecast_sha256", "result_source_sha256", "parent_fit_cutoff",
           "forecast_cutoff", "result_available_at", "prediction_kind",
           "parent_model_id", "information_set", "settlement"]

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def require(ok, why):
    if not ok:
        raise ValueError(why)

def canon(v):
    return json.dumps(v, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()

def verify_archive(z, source, key):
    manifest_path = key + "/hashes.json" if key != "cbb_historical" else "stage_manifest.json"
    manifest = json.loads(z.read(manifest_path))
    require(isinstance(manifest, dict) and len(manifest) == source["entries"], "MANIFEST_CENSUS:" + key)
    for name, digest in manifest.items():
        path = key + "/" + name if key != "cbb_historical" else name
        require(sha(z.read(path)) == digest, "MANIFEST_DIGEST:" + path)
    return sha(z.read(manifest_path))

def staged(key, source, product, event_id, day, point, actual, path, file_sha, row_sha,
           row_number, metadata, start=None, history_before=None):
    require(math.isfinite(point) and math.isfinite(actual), "NONFINITE:" + event_id)
    date.fromisoformat(day)
    require(day < "2026-12-09", "SEALED_WINDOW_PROTECTION")
    # Use source-derived fields only; do not authenticate original report timing.
    return {"source_group": key, "league": "NBA" if key == "nba" else "CBB",
            "product": product, "event_id": event_id, "event_day": day,
            "source_start_utc": start, "source_history_before_utc": history_before,
            "retained_model_identity": metadata, "point_forecast": point,
            "observed_outcome": actual, "residual_actual_minus_forecast": actual-point,
            "artifact_id": source["artifact_id"], "run_id": source["run_id"],
            "archive_sha256": source["sha256"], "archive_member": path,
            "member_sha256": file_sha, "source_row_sha256": row_sha,
            "source_row_number": row_number, "original_historical_asof_verified": False,
            "fit_contract_missing": UNBOUND, "admitted_for_fit": False,
            "eligible_for_confirmation": False, "market_inputs_used": False,
            "status": "QUARANTINED_RECONSTRUCTED_SOURCE_ROW_NOT_FIT_INPUT"}

def read_form(z, key, s):
    results = []; counts = []; identities = {}
    for product in ("margin", "total"):
        stem = s["prefix"] + "/" + product + "/"
        file = stem + "event-comparisons.jsonl.gz"
        raw = z.read(file)
        meta_raw = z.read(stem + "fit-and-coverage.json")
        meta = json.loads(meta_raw)
        require(meta["model_id"] == s["model_id"] and meta["market_as_predictor"] is False
                and meta["original_historical_asof_verified"] is False
                and meta["action_authority"] is False, "PARENT_OR_SCOPE:" + key)
        rows = [json.loads(line) for line in gzip.decompress(raw).splitlines()]
        ids = {r["event_id"] for r in rows}
        require(len(rows) == len(ids) == meta["paired_events"] == s["events"], "CENSUS:" + key)
        days = [r["date"] for r in rows]
        require((min(days), max(days)) == (s["first"], s["last"]), "DATES:" + key)
        require(meta["training_last_date"] < min(days), "FIT_DATE_ORDER:" + key)
        identity = {"model_id": meta["model_id"], "source_code_sha": meta["code_sha"],
                    "source_fit_and_coverage_sha256": sha(meta_raw),
                    "source_training_last_date": meta["training_last_date"],
                    "source_training_event_id_sha256": meta["training_event_id_sha256"],
                    "interpretation": "retained archive model identity, not new fit receipt"}
        for i,r in enumerate(rows,1):
            point = float(r["baseline_inputs"][product])
            require(point == float(r["preds"]["baseline"][product]), "BASELINE_MISMATCH:" + r["event_id"])
            require(point == float(r["base_"+product]), "BASELINE_HEAD_MISMATCH:" + r["event_id"])
            require(type(r["home_score"]) is int and type(r["away_score"]) is int, "SCORES:" + r["event_id"])
            actual = r["home_score"]-r["away_score"] if product=="margin" else r["home_score"]+r["away_score"]
            start, prior = r.get("start_utc"), r.get("history_before_utc")
            if start is not None and prior is not None:
                require(datetime.fromisoformat(prior) < datetime.fromisoformat(start), "HISTORY_DATE_ORDER:" + r["event_id"])
            results.append(staged(key,s,product,r["event_id"],r["date"],point,actual,file,
                                  sha(raw),sha(canon(r)),i,identity,start,prior))
        identities[product] = ids
        counts.append({"source":key,"product":product,"unique_events":len(ids),"first":min(days),"last":max(days),
                       "source_held":meta["evaluation_held"],"source_training_last_date":meta["training_last_date"],
                       "model_id":meta["model_id"],"member_sha256":sha(raw),
                       "admitted":0,"reason":"MISSING_FIT_CONTRACT_RECEIPTS_AND_SEPARATE_ADMISSION; ALREADY_INSPECTED_RETROSPECTIVE"})
    require(identities["margin"] == identities["total"], "PRODUCT_EVENT_SET_MISMATCH:" + key)
    return results, counts

def read_historical(z, s):
    path = s["prefix"]; raw = z.read(path)
    meta_raw = z.read("native/historical_check.json"); meta=json.loads(meta_raw)
    require(meta["evaluation"]=="RETROSPECTIVE_SEQUENTIAL_SEASON_ENDING_2026"
            and meta["promotion"]=="NONE", "HISTORICAL_SCOPE")
    rows = list(csv.DictReader(io.StringIO(raw.decode())))
    require(len(rows)==len({r["id"] for r in rows})==s["events"]==meta["model"]["n"], "HISTORICAL_CENSUS")
    days=[r["day"] for r in rows]
    require((min(days),max(days))==(s["first"],s["last"]), "HISTORICAL_DATES")
    results=[]; counts=[]
    identity={"historical_check_sha256":sha(meta_raw),"source_procedure":meta["evaluation"],
              "interpretation":"separate retrospective historical check, not asserted identical current parent fit"}
    for product in ("margin","total"):
        for i,r in enumerate(rows,1):
            event="CBB:"+r["id"]
            results.append(staged("cbb_historical",s,product,event,r["day"],float(r[product]),float(r["actual_"+product]),path,sha(raw),sha(canon(r)),i,identity))
        counts.append({"source":"cbb_historical","product":product,"unique_events":len(rows),
                       "first":min(days),"last":max(days),"member_sha256":sha(raw),"admitted":0,
                       "reason":"HISTORICAL_RECONSTRUCTED_DIAGNOSTIC_NO_EXACT_PER_EVENT_PARENT_CUTOFF_RESULT_RECEIPTS"})
    return results,counts

def main():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("HOSTED_ONLY")
    ap=argparse.ArgumentParser()
    for key in SOURCES:
        ap.add_argument("--"+key.replace("_","-"),type=Path,required=True)
    ap.add_argument("--output",type=Path,required=True)
    a=ap.parse_args()
    all_rows=[]; cells=[]; receipts=[]
    for key,s in SOURCES.items():
        path=getattr(a,key)
        require(sha(path.read_bytes())==s["sha256"],"ARCHIVE_DIGEST:"+key)
        with ZipFile(path) as z:
            m=verify_archive(z,s,key)
            rows,counts=read_historical(z,s) if key=="cbb_historical" else read_form(z,key,s)
        all_rows.extend(rows); cells.extend(counts)
        receipts.append({"source":key,**s,"manifest_sha256":m,"entries_verified":s["entries"]})
    require(len(all_rows)==13554 and all(r["admitted_for_fit"] is False for r in all_rows),"STAGING_COUNT")
    require(len({(r["source_group"],r["product"],r["event_id"]) for r in all_rows})==len(all_rows),"DUPLICATE_STAGE_ROW")
    a.output.mkdir(parents=True,exist_ok=False)
    out=a.output/"quarantined_candidate_residuals.jsonl.gz"
    payload=b"".join(canon(r)+b"\n" for r in all_rows)
    out.write_bytes(gzip.compress(payload,mtime=0))
    report={"schema":"sports.research.v3_m2a_candidate_intake.v1",
            "status":"STAGED_NOT_ADMITTED_FIT_CONTRACT_EVIDENCE_MISSING",
            "run_id":os.environ["GITHUB_RUN_ID"],
            "code_sha":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
            "sources":receipts,"cells":cells,"staged_product_rows":len(all_rows),
            "admitted_rows":0,"candidate_file":out.name,"candidate_sha256":sha(out.read_bytes()),
            "fit_contract_missing":UNBOUND,
            "next_requirements":["verify exact parent procedure/fit and event source/result identities",
                                 "reconstruct earlier-only cutoff from authenticated retained source evidence, not invented timestamps",
                                 "freeze distinct development/calibration/confirmation populations; no sealed-window access or reuse of inspected rows as untouched confirmation",
                                 "additional current-regime CBB/NBA observations and separate seasonal/feature coverage assessment",
                                 "admit exact cells before hosted E01/E02 fitting"],
            "forecast_generated":False,"fit_performed":False,"simulation_executed":False,
            "production_admission":False,"action_authority":False,"market_overlay":False,"official_units":0}
    (a.output/"candidate_intake_manifest.json").write_bytes(json.dumps(report,indent=2,sort_keys=True).encode()+b"\n")
    print(json.dumps({"status":report["status"],"staged_product_rows":len(all_rows),"admitted_rows":0,"cells":cells},sort_keys=True))

if __name__=="__main__":
    main()
