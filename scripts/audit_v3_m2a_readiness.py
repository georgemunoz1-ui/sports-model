"""Read-only M2a source readiness inventory; no fit, inference or registration."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import os
import subprocess

def load(p):
    raw=p.read_bytes()
    return json.loads(raw),hashlib.sha256(raw).hexdigest()

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--output",type=Path,required=True)
    a=ap.parse_args()
    if os.environ.get("GITHUB_ACTIONS")!="true":
        raise SystemExit("HOSTED_ONLY")
    root=Path(__file__).resolve().parents[1]
    p=root/"data/research/distribution_replay_20261007/nba"
    plan,plan_sha=load(root/"docs/research/V3_EXECUTION_PLAN_20261211.json")
    assert set(plan["residual_closures"])>={"A","B","C","D","E"}
    assert plan["disposition"]["action_authority"] is False and plan["disposition"]["market_overlay"] is False
    entries=[]
    for product in ("margin","total"):
        for method in ("empirical","conditional_scale"):
            file=p/(product+"_"+method+".json")
            j,h=load(file)
            entries.append({"path":str(file.relative_to(root)),"sha256":h,"product":product,"model_id":j["model_id"],"parent_model_id":j["parent_model_id"],"training_n":j["training_n"],"last_result_available_at":j["last_result_available_at"],"fit_as_of_utc":j["fit_as_of_utc"],"age_days_as_of_dec10":(datetime.fromisoformat("2026-12-10").date()-datetime.fromisoformat(j["last_result_available_at"]).date()).days,"method":j["method"],"scaling":j["scaling"],"status":j["status"]})
        j,h=load(p/(product+"_scale_evaluation.json"))
        entries.append({"path":str((p/(product+"_scale_evaluation.json")).relative_to(root)),"sha256":h,"paired":j["paired_challenger_minus_baseline"],"predictive_validation":j["predictive_validation"]})
    report={"schema":"sports.research.v3_m2a_source_readiness.v1","status":"BLOCKED_FRESH_PARENT_BOUND_OOT_POPULATION_NOT_ADMITTED_BY_THIS_PREFLIGHT","code_sha":subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True).strip(),"run_id":os.environ.get("GITHUB_RUN_ID"),"plan_sha256":plan_sha,"entries":entries,"cbb_prior_evidence":{"run_id":48786704716,"artifact_id":16523042422,"diagnostic_only":True,"heldout_rows_replayed":5747,"fresh_OOT_admitted":False},"missing_requirements":["admitted exact earlier-only parent-bound fresh OOT rows for NBA/CBB","predeclared distinct train/calibration/development/untouched confirmation populations","verified source/result chronology, feature hashes, unique event IDs, n_eff and exclusions","separate CBB location challenger identities; preserve existing preregistration/holdouts"],"new_fit_performed":False,"forecasts_generated":False,"simulation_executed":False,"production_admission":False,"action_authority":False,"market_overlay":False,"official_units":0}
    a.output.mkdir(parents=True,exist_ok=False)
    (a.output/"source_inventory.json").write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
    print(report["status"])
if __name__=="__main__": main()
