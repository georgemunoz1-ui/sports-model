"""Matched-event comparison of existing reconstructed location parents.

No fitting, inference, sports simulation, market evaluation or registration.
Historical development only. Control and challenger need not share the same
availability clock or feature information set. Match fixture/score/settlement,
not purported authentic historical forecasts. Dec 10/11 and sealed cohorts
are excluded. Lower MAE/RMSE is better; cluster bootstrap is descriptive.
"""
import argparse
from collections import defaultdict
import csv
from datetime import datetime
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import random
from statistics import mean
from zipfile import ZipFile
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
PT=ZoneInfo("America/Los_Angeles")
PINS={
"nba":"07b4212027cd41d8e1631905fce53880aacd50554bb0a49a626bcc407c44e23a",
"cbb":"b2be875ebf5b76ee715bee549e680a08e1b25659ec03f0ca2c8fe8922332bffc",
"cbb_control":"34c8cdf92ee8a744c5e758c8c100877d62f5b23663f6ec57f5986964c447f259"}
RECON_HEAD="e47836809a1bdac8ff7da8a7d486ddd6c29718bd"
RECON_RUN="48797231913"
NBA_PARENT="nba.fixed_parent.8b20d506d255dd14.research"
CBB_PARENT="cbb.men.d1.opponent_adjusted_score_residual.v1.research"
NBA_HISTORY="661ee6218650d8a2a3f931dbf6c3c3e40aaa6a8bf8c6c6bf1fc8867d2c0e470c"
CBB_SCHEDULE="480896940f9502e537513386efa1ece6ed9cac0bcd8bd30f3493aa6254912aec"
CBB_CONTROL="00d288a11d5aa90b84398bbb16a030179349beb39a7b713870d3ea6354e05850"
NBA_PINS={"parent.json":"cc8e3432e2d7e23e05c36610893ccd119f17a4ad056ec166307b3441889be394",
"margin_cohort.json.gz":"62488c8c4f5dd575a080f63acff10ee1c839164cbe0a44bcfb5631e49c9ab15e",
"total_cohort.json.gz":"d355e3222c0628d37dc8d09dd5115865305a586e6e768626ab443d3cd7f96d67"}
PRODUCTS=("margin","total")

def sha(b):return hashlib.sha256(b).hexdigest()
def canon(o):return json.dumps(o,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def need(ok,reason):
    if not ok:raise ValueError(reason)
def stamp(s):
    d=datetime.fromisoformat(str(s).replace("Z","+00:00"))
    need(d.utcoffset() is not None,"NAIVE_TIME")
    return d
def read_pin(path,h):
    raw=path.read_bytes()
    need(sha(raw)==h,"SOURCE_DIGEST:"+str(path))
    return raw
def unique(rows,key):
    out={key(r):r for r in rows}
    need(len(out)==len(rows),"DUPLICATE_ROW")
    return out
def actual(g,p):return int(g["home_score"])+(1 if p=="total" else -1)*int(g["away_score"])

def recon(z,league):
    m=json.loads(z.read("reconstruction_manifest.json"))
    raw=z.read("reconstructed_parent_rows.jsonl.gz")
    need(m["commit"]==RECON_HEAD and str(m["run_id"])==RECON_RUN
         and m["league"]==league and m["output_sha256"]==sha(raw)
         and m["admitted_e01_rows"]==0 and m["untouched_confirmation_rows"]==0,"RECON_MANIFEST")
    rows=[json.loads(l) for l in gzip.decompress(raw).splitlines()]
    need(len(rows)==m["retained_product_rows"]==2*m["development_count"],"RECON_CENSUS")
    by=unique(rows,lambda r:(r["event_id"],r["product"]))
    for r in rows:
        inp=r["input"];p=r["product"]
        need(p in PRODUCTS and r["league"]==league and r["settlement"]=="FULL_GAME_OT"
             and r["model_id"]==m["fits"][p]["model_id"] and inp["parent_fit_sha256"]==m["fits"][p]["fit_sha256"]
             and inp["event_id"]==r["event_id"],"RECON_IDENTITY")
        need(sha(canon({"input":inp,"mean":r["predicted_mean"]}))==r["reconstructed_forecast_sha256"],"FORECAST_HASH")
        need(r["market_input"] is False and r["historical_availability_proven"] is False
             and r["admitted_for_authenticated_E01"] is False and r["eligible_for_untouched_confirmation"] is False
             and r["provider_result_available_at_utc"] is None,"SCOPE")
        t=stamp(r["logical_forecast_cutoff_utc"])
        need(stamp(r["logical_parent_fit_cutoff_utc"])<t<stamp(r["start_time_utc"])
             <=stamp(r["logical_result_eligibility_utc"]),"CHRONOLOGY")
        need(all(stamp(h["assumed_result_eligible_utc"])<t and h["event_id"]!=r["event_id"] for h in inp["history"]),"HISTORY_LEAKAGE")
        need("2025-10-01"<=r["start_time_utc"]<"2026-07-01","DEVELOPMENT_SCOPE")
        need(math.isclose(r["observed"]-r["predicted_mean"],r["residual_actual_minus_forecast"],abs_tol=1e-10),"SIGN")
    for e,p in by:
        need((e,"total" if p=="margin" else "margin") in by,"PRODUCT_PAIR_MISSING")
    return by,m

def nba_control(source_root):
    folder=ROOT/"data/research/distribution_replay_20261007/nba"
    parent=json.loads(read_pin(folder/"parent.json",NBA_PINS["parent.json"]))
    need(parent["model_id"]==NBA_PARENT,"NBA_PARENT")
    raw=read_pin(source_root/"data/research/form_matchup/nba_oct07_history.csv.gz",NBA_HISTORY)
    games=unique(list(csv.DictReader(io.StringIO(gzip.decompress(raw).decode()))),lambda g:g["event_id"])
    controls={}
    for p in PRODUCTS:
        file=p+"_cohort.json.gz";groups=json.loads(gzip.decompress(read_pin(folder/file,NBA_PINS[file])))
        rows=groups["evaluation"]
        need(len(rows)==1230,"NBA_CONTROL_CENSUS")
        for r in rows:
            eid=r["event_id"];g=games[eid]
            need(r["league"]=="nba" and r["product"]==p and r["parent_model_id"]==NBA_PARENT
                 and r["settlement"]=="FULL_GAME_OT" and r["market_input"] is False
                 and r["historical_availability_proven"] is False and int(g["season"])==2026
                 and stamp(r["start_time_utc"])==stamp(g["start_time_utc"])
                 and actual(g,p)==r["observed"],"NBA_CONTROL_BINDING")
            need(stamp(r["parent_fit_cutoff"])<=stamp(r["forecast_cutoff"])<stamp(r["start_time_utc"])
                 <=stamp(r["result_available_at"]),"NBA_CONTROL_LOGICAL_CLOCK")
            controls[eid,p]={"event_id":eid,"product":p,"mean":r["predicted_mean"],
                "actual":r["observed"],"start":r["start_time_utc"],"home":str(g["home_id"]),"away":str(g["away_id"]),
                "control_identity":NBA_PARENT,"control_row_sha256":sha(canon(r)),
                "control_original_forecast_sha256":r["forecast_sha256"],"control_clock_basis":r["timestamp_basis"]}
    need(len(controls)==2460,"NBA_CONTROL_DUPLICATE")
    return controls

def cbb_control(old,new):
    import pyarrow.parquet as pq
    manifest=json.loads(old.read("stage_manifest.json"))
    need(len(manifest)==63,"CBB_STAGE_CENSUS")
    for n,h in manifest.items():need(sha(old.read(n))==h,"CBB_STAGE_HASH")
    h=old.read("inputs/mbb_schedule_2026.parquet")
    need(sha(h)==CBB_SCHEDULE==sha(new.read("raw/mbb_schedule_2026.parquet")),"CBB_COMMON_RAW_SCHEDULE")
    table=pq.read_table(io.BytesIO(h),columns=["game_id","date","season","home_id","away_id","home_score","away_score","status_type_name","status_type_completed"])
    games=unique(table.to_pylist(),lambda g:str(g["game_id"]))
    raw=old.read("native/historical_rows.csv")
    need(sha(raw)==CBB_CONTROL,"CBB_CONTROL_HASH")
    hist=json.loads(old.read("native/historical_check.json"))
    rows=list(csv.DictReader(io.StringIO(raw.decode())))
    need(hist["evaluation"]=="RETROSPECTIVE_SEQUENTIAL_SEASON_ENDING_2026" and len(rows)==5747==hist["model"]["n"],"CBB_HISTORICAL_CENSUS")
    need(len({r["id"] for r in rows})==len(rows),"CBB_DUPLICATE")
    controls={}
    for r in rows:
        g=games[r["id"]];t=stamp(g["date"])
        need(g["season"]==2026 and g["status_type_name"]=="STATUS_FINAL" and g["status_type_completed"]
             and t.astimezone(PT).date().isoformat()==r["day"],"CBB_CONTROL_DATE")
        for p in PRODUCTS:
            y=int(r["actual_"+p])
            need(y==actual(g,p),"CBB_CONTROL_ACTUAL")
            controls["CBB:"+r["id"],p]={"event_id":"CBB:"+r["id"],"product":p,"mean":float(r[p]),"actual":y,
                "start":t.isoformat(),"home":str(g["home_id"]),"away":str(g["away_id"]),
                "control_identity":CBB_PARENT+" / retained historical sequential point procedure",
                "control_row_sha256":sha(canon(r)),"control_original_forecast_sha256":None,
                "control_clock_basis":hist["retrospective_label_timing"]}
    return controls

def join(new,control,p):
    n={e:r for (e,head),r in new.items() if p==head}
    c={e:r for (e,head),r in control.items() if p==head}
    rows=[]
    for eid in sorted(n.keys() & c.keys()):
        a,b=n[eid],c[eid]
        need(stamp(a["start_time_utc"])==stamp(b["start"])
             and (a["input"]["home"],a["input"]["away"])==(b["home"],b["away"])
             and a["observed"]==b["actual"],"MATCH_BINDING:"+eid)
        need(all(math.isfinite(float(x)) for x in (a["observed"],a["predicted_mean"],b["mean"])),"NONFINITE")
        rows.append({"event_id":eid,"league":a["league"],"product":p,
            "slate":stamp(b["start"]).astimezone(PT).date().isoformat(),"start":b["start"],"home":b["home"],"away":b["away"],
            "actual":b["actual"],"control":b["mean"],"challenger":a["predicted_mean"],
            "control_identity":b["control_identity"],"challenger_identity":a["model_id"],
            "control_row_sha256":b["control_row_sha256"],"control_original_forecast_sha256":b["control_original_forecast_sha256"],
            "challenger_forecast_sha256":a["reconstructed_forecast_sha256"],
            "control_clock_basis":b["control_clock_basis"],"authentic_same_cutoff":False})
    return rows,{"control_games":len(c),"challenger_games":len(n),"matched":len(rows),
                  "control_only_ids":sorted(c.keys()-n.keys()),"challenger_only_ids":sorted(n.keys()-c.keys())}

def stats(rows,key):
    e=[r[key]-r["actual"] for r in rows]
    return {"bias":mean(e),"mae":mean(map(abs,e)),"rmse":math.sqrt(mean(x*x for x in e))}
def quantile(a,p):
    a=sorted(a);x=(len(a)-1)*p;i=math.floor(x)
    return a[i]+(a[min(i+1,len(a)-1)]-a[i])*(x-i)

def comparison(rows):
    a,b=stats(rows,"control"),stats(rows,"challenger")
    delta={k:b[k]-a[k] for k in a}
    return {"n":len(rows),"control":a,"challenger":b,"challenger_minus_control":delta,
        "challenger_abs_error_lower":sum(abs(r["challenger"]-r["actual"])<abs(r["control"]-r["actual"]) for r in rows),
        "control_abs_error_lower":sum(abs(r["challenger"]-r["actual"])>abs(r["control"]-r["actual"]) for r in rows)}

def bootstrap(rows):
    groups=defaultdict(list)
    for r in rows:groups[r["slate"]].append(r)
    blocks=[]
    for _,g in sorted(groups.items()):
        ec=[r["control"]-r["actual"] for r in g];en=[r["challenger"]-r["actual"] for r in g]
        blocks.append((len(g),sum(map(abs,ec)),sum(map(abs,en)),sum(e*e for e in ec),sum(e*e for e in en)))
    rng=random.Random(20261211);mae=[];rmse=[]
    for _ in range(2000):
        sample=rng.choices(blocks,k=len(blocks))
        n,ca,na,cs,ns=map(sum,zip(*sample))
        mae.append((na-ca)/n);rmse.append(math.sqrt(ns/n)-math.sqrt(cs/n))
    return {"slate_clusters":len(blocks),"replicates":2000,"seed":20261211,
        "mae_delta_descriptive_95pct":[quantile(mae,.025),quantile(mae,.975)],
        "rmse_delta_descriptive_95pct":[quantile(rmse,.025),quantile(rmse,.975)],
        "limitations":"Reused historical development; correlated teams and model selection not fully captured by slate resampling."}

def strata(rows,p,league):
    if p=="margin":
        groups={"control_abs_margin_lt10":[r for r in rows if abs(r["control"])<10],
                "control_abs_margin_ge10":[r for r in rows if abs(r["control"])>=10]}
    else:
        lo,hi=(220,240) if league=="nba" else (140,160)
        groups={f"control_total_lt{lo}":[r for r in rows if r["control"]<lo],
                f"control_total_{lo}_to_lt{hi}":[r for r in rows if lo<=r["control"]<hi],
                f"control_total_ge{hi}":[r for r in rows if r["control"]>=hi]}
    out={}
    for name,g in groups.items():
        if not g:continue
        q=comparison(g)
        if p=="margin" and name.endswith("ge10"):
            q["control_favorite_signed_bias"]={key:mean((1 if r["control"]>0 else -1)*(r[key]-r["actual"]) for r in g) for key in ("control","challenger")}
        out[name]=q
    return out

def main():
    need(os.environ.get("GITHUB_ACTIONS")=="true","HOSTED_ONLY")
    p=argparse.ArgumentParser()
    for k in PINS:p.add_argument("--"+k.replace("_","-"),type=Path,required=True)
    p.add_argument("--source-root",type=Path,required=True);p.add_argument("--output",type=Path,required=True)
    a=p.parse_args()
    zs={k:ZipFile(io.BytesIO(read_pin(getattr(a,k),h))) for k,h in PINS.items()}
    out=[];cells=[]
    for league in ("nba","cbb"):
        new,manifest=recon(zs[league],league)
        old=nba_control(a.source_root) if league=="nba" else cbb_control(zs["cbb_control"],zs["cbb"])
        for product in PRODUCTS:
            rows,census=join(new,old,product)
            need(len(rows)>=200,"COMMON_POPULATION_TOO_SMALL")
            q=comparison(rows);delta=q["challenger_minus_control"]
            verdict="DEVELOPMENT_IMPROVED" if delta["mae"]<0 and delta["rmse"]<0 and abs(q["challenger"]["bias"])<=1.5 else "DEVELOPMENT_MIXED_OR_DEGRADED"
            cells.append({"league":league,"product":product,"census":census,"metrics":q,"bootstrap":bootstrap(rows),
                          "strata":strata(rows,product,league),"development_verdict":verdict,
                          "e02_admission":"BLOCKED_NO_AUTHENTICATED_E01_OR_UNTOUCHED_CONFIRMATION"})
            out.extend(rows)
    a.output.mkdir(parents=True,exist_ok=False)
    file=a.output/"matched_point_rows.jsonl.gz";file.write_bytes(gzip.compress(b"".join(canon(r)+b"\n" for r in out),mtime=0))
    report={"schema":"sports.research.v3_matched_location_development.v1","status":"COMPLETE_DEVELOPMENT_COMPARISON_ONLY",
        "run_id":os.environ["GITHUB_RUN_ID"],"reconstruction_head":RECON_HEAD,"reconstruction_run":RECON_RUN,
        "source_zip_hashes":PINS,"cells":cells,"matched_product_rows":len(out),"rows_sha256":sha(file.read_bytes()),
        "native_model_qualification":False,"authenticated_E01_rows":0,"untouched_confirmation_rows":0,
        "market_input":False,"market_overlay":False,"forecast_generated":False,"fit_performed":False,
        "sports_simulation_performed":False,"canonical_registrations":0,"production_admission":False,"action_authority":False,"official_units":0}
    (a.output/"matched_location_comparison.json").write_text(json.dumps(report,sort_keys=True,indent=2)+"\n")
    print(json.dumps({"status":report["status"],"matched_product_rows":len(out),"cells":[{**c,"census":{k:v for k,v in c["census"].items() if not k.endswith("_ids")}} for c in cells]},sort_keys=True))
if __name__=="__main__":main()
