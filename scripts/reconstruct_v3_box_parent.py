"""V3 distinct market-blind box-location parent reconstruction, development only.

Reconstructed eligibility uses an explicitly assumed 48-hour result lag. It
does NOT create authentic historical observation timestamps, canonical receipts,
or admitted E01 rows. Fixed recipe; historical 2025-26 is already inspected.
"""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime,timedelta,timezone
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import subprocess
import urllib.request

PIN="59c1782a0c1d2234e2346c4ddeee8d255207ae45"
DATA="data/research/form_matchup/"
NBA_HASH="a762fb0239ff16f991bf1847c4f73696666641c154d9d97b0c6df231c536d40a"
NBA_HISTORY_HASH="661ee6218650d8a2a3f931dbf6c3c3e40aaa6a8bf8c6c6bf1fc8867d2c0e470c"
CBB_HASH="492f40f2971a572dbe508524c7b8d9f5fd07c4aaf4cc50b33ca7020900825f84"
CBB_REF="0790e43de19394df681322d21da53e0c77db8ec7"
CBB_RAW={
    2025:("a93af86e371abf74a66ae9040d4c96a000a637a934c369da0b6a03c246ec037d","d98568f8db4cbcde7c10581380e31bc60e85c2ef6bf60206f6803879b07db992"),
    2026:("480896940f9502e537513386efa1ece6ed9cac0bcd8bd30f3493aa6254912aec","db58650c1a9b2a1b6c8735507b8e922580ea514bb9f2ccbc1d91ae6588a27f42")}
D1=set(map(int,"1 2 3 4 5 6 7 8 9 10 11 12 13 14 16 18 19 20 21 22 23 24 25 26 27 29 30 43 44 45 46 49 62".split()))
FEATURES=["home_for","home_against","away_for","away_against","home_pace","away_pace","home_eff","home_def_eff","away_eff","away_def_eff"]
PARAMS={"window":10,"minimum_per_team":5,"assumed_result_lag_hours":48,"forecast_lead_hours":1,
        "training_season_ending":2025,"development_season_ending":2026,"ridge_alpha":10,
        "feature_names":FEATURES,"market_input":False}

def sha(b):return hashlib.sha256(b).hexdigest()
def canon(o):return json.dumps(o,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def need(ok,reason):
    if not ok:raise ValueError(reason)
def stamp(s):
    d=datetime.fromisoformat(str(s).replace("Z","+00:00"))
    need(d.tzinfo is not None,"NAIVE_TIME")
    return d.astimezone(timezone.utc)
def now():return datetime.now(timezone.utc).isoformat()
def read_pin(p,d):
    b=p.read_bytes();need(sha(b)==d,"SOURCE_DIGEST:"+str(p));return b
def csv_gz(b):return list(csv.DictReader(io.StringIO(gzip.decompress(b).decode())))
def check_game(g):
    need(g["home"]!=g["away"] and type(g["home_score"]) is int and type(g["away_score"]) is int
         and min(g["home_score"],g["away_score"])>0 and g["home_score"]!=g["away_score"],"INVALID_SCORE_OR_ID")
    need(g["start"]<"2026-12-09","SEALED_WINDOW_REFUSED")
    if g["possessions"] is not None:need(math.isfinite(g["possessions"]) and g["possessions"]>0,"POSSESSIONS")
    return g

def nba_sources(root):
    b=read_pin(root/(DATA+"nba_regular_seasons.csv.gz"),NBA_HASH)
    h=read_pin(root/(DATA+"nba_oct07_history.csv.gz"),NBA_HISTORY_HASH)
    hist=csv_gz(h);by={r["event_id"]:r for r in hist}
    need(len(by)==len(hist),"DUPLICATE_HISTORY")
    rows=csv_gz(b);out=[]
    for r in rows:
        q=by[r["event_id"]];s=stamp(r["start"])
        need(s==stamp(q["start_time_utc"]) and (r["home"],r["away"])==(q["home_team"],q["away_team"])
             and (int(r["home_score"]),int(r["away_score"]))==(int(q["home_score"]),int(q["away_score"])),"NBA_SOURCE_IDENTITY")
        yr=int(q["season"])
        need(yr in (2024,2025,2026),"NBA_SEASON")
        out.append(check_game({"event_id":r["event_id"],"season":yr,"start":s.isoformat(),"home":q["home_id"],"away":q["away_id"],
                     "home_score":int(r["home_score"]),"away_score":int(r["away_score"]),
                     "possessions":float(r["possessions"]) if r["possessions"] else None,
                     "source_member_sha256":NBA_HASH,"source_row_sha256":sha(canon(r)),
                     "schedule_member_sha256":NBA_HISTORY_HASH,"schedule_row_sha256":sha(canon(q))}))
    need(Counter(g["season"] for g in out)=={2024:1230,2025:1230,2026:1230},"NBA_CENSUS")
    return out,{"normalized_box_source_sha256":NBA_HASH,"normalized_schedule_sha256":NBA_HISTORY_HASH,
        "raw_original_box_bytes_retrieved":False,"scope":"HASH_PINNED_RETAINED_BOX_DERIVED_TABLE_AND_SCHEDULE"}

def fetch(url,dest,d):
    start=now()
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"sports-model-research-evidence"}),timeout=90) as res:
        raw=res.read(80_000_001);final=res.url
    need(len(raw)<=80_000_000 and sha(raw)==d,"RAW_SOURCE_DIGEST:"+url)
    dest.write_bytes(raw)
    return {"url":url,"final_url":final,"sha256":d,"requested_at_utc":start,"retrieved_at_utc":now(),"file":dest.name}

def cbb_sources(root,outdir):
    import pyarrow.parquet as pq
    # Only the known prior two seasons; do not consume current-season outcomes.
    norm=json.loads(gzip.decompress(read_pin(root/(DATA+"cbb_2025_2027.json.gz"),CBB_HASH)))
    normalized={r["event_id"]:r for r in norm if r["season"] in ("2024-25","2025-26")}
    need(len(normalized)==sum(r["season"] in ("2024-25","2025-26") for r in norm),"CBB_NORMALIZED_DUPLICATE")
    out=[];receipts=[];excluded=Counter()
    keys=["field_goals_attempted","offensive_rebounds","total_turnovers","free_throws_attempted"]
    folder=outdir/"raw";folder.mkdir()
    for yr,(sd,bd) in CBB_RAW.items():
        base=f"https://raw.githubusercontent.com/sportsdataverse/hoopR-mbb-data/{CBB_REF}/mbb/"
        sp=folder/f"mbb_schedule_{yr}.parquet";bp=folder/f"team_box_{yr}.parquet"
        receipts.append(fetch(base+f"schedules/parquet/mbb_schedule_{yr}.parquet",sp,sd))
        receipts.append(fetch(base+f"team_box/parquet/team_box_{yr}.parquet",bp,bd))
        boxes=defaultdict(list)
        for b in pq.read_table(bp,columns=["game_id","team_id","team_score"]+keys).to_pylist():
            boxes[str(b["game_id"])].append(b)
        cols=["game_id","season","season_type","date","home_id","away_id","home_conference_id","away_conference_id","home_score","away_score","status_type_name","status_type_completed"]
        for r in pq.read_table(sp,columns=cols).to_pylist():
            if not (r["season"]==yr and r["season_type"] in (2,3) and r["status_type_name"]=="STATUS_FINAL"
                    and r["status_type_completed"] and r["home_conference_id"] in D1 and r["away_conference_id"] in D1):
                excluded["OUTSIDE_D1_FINAL_SCOPE"]+=1;continue
            eid="CBB:"+str(r["game_id"]);start=stamp(r["date"])
            h,a=str(r["home_id"]),str(r["away_id"]);hs,ats=int(r["home_score"]),int(r["away_score"])
            # Use only score-reconciled team box pairs. Never borrow target possessions.
            bs=boxes[str(r["game_id"])]
            valid=len(bs)==2 and {(str(b["team_id"]),int(b["team_score"])) for b in bs if b["team_score"] is not None}=={(h,hs),(a,ats)}
            pos=None
            if valid and all(b[k] is not None and math.isfinite(float(b[k])) for b in bs for k in keys):
                pos=sum(float(b[keys[0]])-float(b[keys[1]])+float(b[keys[2]])+.475*float(b[keys[3]]) for b in bs)/2
                if pos<=0:pos=None
            if pos is None:excluded["MISSING_OR_UNRECONCILED_BOX_PAIR"]+=1
            q=normalized.get(eid)
            if q:
                need(stamp(q["start"])==start and (str(q["home"]),str(q["away"]))==(h,a)
                     and (int(q["home_score"]),int(q["away_score"]))==(hs,ats),"CBB_SOURCE_IDENTITY")
                if q["possessions"] is not None and pos is not None:
                    need(math.isclose(float(q["possessions"]),pos,abs_tol=.011),"CBB_POSSESSION_RECONCILIATION")
            g={"event_id":eid,"season":yr,"start":start.isoformat(),"home":h,"away":a,
               "home_score":hs,"away_score":ats,"possessions":pos,"source_member_sha256":bd,
               "source_row_sha256":sha(canon([{k:v for k,v in b.items()} for b in bs])) if bs else None,
               "schedule_member_sha256":sd,"schedule_row_sha256":sha(canon({"event_id":eid,"start":start.isoformat(),"home":h,"away":a,"hs":hs,"as":ats}))}
            out.append(check_game(g))
    return out,{"raw_source_receipts":receipts,"normalized_crosscheck_sha256":CBB_HASH,
                "excluded_or_missing":dict(excluded),"scope":"PINNED_RAW_SCHEDULE_AND_PAIRED_TEAM_BOX_ARCHIVES"}

def avg(v):return sum(v)/len(v)
def vector(past,g,cutoff):
    hist=[]
    for side in ("home","away"):
        eligible=[(r,s) for r,s in past[g[side]] if r["season"]==g["season"] and r["possessions"] is not None]
        chosen=eligible[-10:]
        if len(chosen)<5:return None,None
        need(all(stamp(r["start"])+timedelta(hours=48)<cutoff and r["event_id"]!=g["event_id"] for r,_ in chosen),"FEATURE_LEAKAGE")
        hist.append(chosen)
    v=[]
    for group in hist:
        v.extend([avg([r[s+"_score"] for r,s in group]),avg([r[("away" if s=="home" else "home")+"_score"] for r,s in group])])
    v.extend(avg([r["possessions"] for r,_ in group]) for group in hist)
    for group in hist:
        v.extend([avg([100*r[s+"_score"]/r["possessions"] for r,s in group]),avg([100*r[("away" if s=="home" else "home")+"_score"]/r["possessions"] for r,s in group])])
    return v,[{"event_id":r["event_id"],"assumed_result_eligible_utc":(stamp(r["start"])+timedelta(hours=48)).isoformat(),
               "source_member_sha256":r["source_member_sha256"],"source_row_sha256":r["source_row_sha256"],
               "schedule_row_sha256":r["schedule_row_sha256"],"side":s} for group in hist for r,s in group]

def features(rows):
    rows=sorted(rows,key=lambda r:(r["start"],r["event_id"]))
    need(len({r["event_id"] for r in rows})==len(rows),"DUPLICATE_GAME")
    past=defaultdict(list);j=0;eligible=[];holds=[]
    for g in rows:
        cutoff=stamp(g["start"])-timedelta(hours=1)
        while j<len(rows) and stamp(rows[j]["start"])+timedelta(hours=48)<cutoff:
            r=rows[j]
            for side in ("home","away"):past[r[side]].append((r,side))
            j+=1
        v,h=vector(past,g,cutoff)
        if v is None:
            holds.append({"event_id":g["event_id"],"season":g["season"],"reason":"INSUFFICIENT_PRIOR_BOX_GAMES"});continue
        eligible.append((g,cutoff,v,h))
    return eligible,holds

def main():
    if os.environ.get("GITHUB_ACTIONS")!="true":raise SystemExit("HOSTED_ONLY")
    import numpy as np
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    ap=argparse.ArgumentParser();ap.add_argument("--league",choices=("nba","cbb"),required=True)
    ap.add_argument("--source-root",type=Path,required=True);ap.add_argument("--output",type=Path,required=True);a=ap.parse_args()
    need(subprocess.check_output(["git","-C",str(a.source_root),"rev-parse","HEAD"],text=True).strip()==PIN,"SOURCE_COMMIT")
    a.output.mkdir(parents=True,exist_ok=False)
    rows,sources=nba_sources(a.source_root) if a.league=="nba" else cbb_sources(a.source_root,a.output)
    x,holds=features(rows)
    train=[r for r in x if r[0]["season"]==2025];dev=[r for r in x if r[0]["season"]==2026]
    need(len(train)>=200 and len(dev)>=200,"INSUFFICIENT_RECONSTRUCTED_COHORT")
    train_end=max(stamp(g["start"])+timedelta(hours=48) for g,*_ in train)
    first_cutoff=min(t for _,t,_,_ in dev)
    need(train_end<first_cutoff,"FIT_WINDOW_OVERLAP")
    # Fixed earlier-season-only fit. This is a new research identity, never the
    # original parent's coefficients or a frozen prospective holdout.
    actual_fit_started=now();fits={};metrics={};output=[]
    train_ids=[g["event_id"] for g,*_ in train]
    config={"league":a.league,"recipe":PARAMS,"source_commit":PIN,"source_receipts":sources,
            "training_event_ids":train_ids,"training_feature_sha256":sha(canon([v for _,_,v,_ in train])),
            "training_target_sha256":sha(canon([[g["home_score"],g["away_score"]] for g,*_ in train])),
            "logical_fit_cutoff_utc":train_end.isoformat(),"actual_fit_started_utc":actual_fit_started}
    for product in ("margin","total"):
        actual=lambda g:g["home_score"]+(-1 if product=="margin" else 1)*g["away_score"]
        model=make_pipeline(StandardScaler(),Ridge(alpha=10))
        model.fit(np.array([v for _,_,v,_ in train]),np.array([actual(g) for g,*_ in train]))
        sc=model[0];ridge=model[1]
        fitted={"mean":sc.mean_.tolist(),"scale":sc.scale_.tolist(),"coef":ridge.coef_.tolist(),"intercept":float(ridge.intercept_)}
        fit_sha=sha(canon({"config":config,"product":product,"fitted":fitted}))
        mid=f"{a.league}.v3.reconstructed_box_location.{product}.dev.{fit_sha[:16]}"
        pred=model.predict(np.asarray([v for _,_,v,_ in dev]))
        err=[]
        for (g,cutoff,v,h),p in zip(dev,pred,strict=True):
            y=actual(g);p=float(p);e=y-p;err.append(e)
            inp={"event_id":g["event_id"],"home":g["home"],"away":g["away"],"vector":v,"history":h,"cutoff_assumption_utc":cutoff.isoformat(),"parent_fit_sha256":fit_sha}
            output.append({"event_id":g["event_id"],"league":a.league,"product":product,"model_id":mid,"settlement":"FULL_GAME_OT",
                "start_time_utc":g["start"],"logical_parent_fit_cutoff_utc":train_end.isoformat(),
                "logical_forecast_cutoff_utc":cutoff.isoformat(),"logical_result_eligibility_utc":(stamp(g["start"])+timedelta(hours=48)).isoformat(),
                "provider_result_available_at_utc":None,"actual_writer_utc":now(),"predicted_mean":p,"observed":y,
                "residual_actual_minus_forecast":e,"forecast_minus_actual_bias":-e,"input":inp,
                "reconstructed_forecast_sha256":sha(canon({"input":inp,"mean":p})),
                "result_source_member_sha256":g["schedule_member_sha256"],"result_source_row_sha256":g["schedule_row_sha256"],
                "historical_availability_proven":False,"market_input":False,"admitted_for_authenticated_E01":False,
                "eligible_for_untouched_confirmation":False,"action_authority":False})
        fits[product]={"model_id":mid,"fit_sha256":fit_sha,"parameters":fitted}
        metrics[product]={"n":len(err),"bias_forecast_minus_actual":-avg(err),"mae":avg([abs(e) for e in err]),"rmse":math.sqrt(avg([e*e for e in err]))}
    # Adversarial check: perturb a future outcome, earlier vectors must not change.
    future=sorted([g for g in rows if g["season"]==2026],key=lambda r:(r["start"],r["event_id"]))[len([g for g in rows if g["season"]==2026])//2]
    changed=[{**r,"home_score":r["home_score"]+100} if r["event_id"]==future["event_id"] else r for r in rows]
    alt,_=features(changed)
    before={g["event_id"]:v for g,t,v,h in x if t<=stamp(future["start"])}
    after={g["event_id"]:v for g,t,v,h in alt if t<=stamp(future["start"])}
    need(before==after,"FUTURE_OUTCOME_PERTURBATION_CHANGED_EARLIER_FEATURE")
    f=a.output/"reconstructed_parent_rows.jsonl.gz";f.write_bytes(gzip.compress(b"".join(canon(r)+b"\n" for r in output),mtime=0))
    (a.output/"held_events.json").write_text(json.dumps(holds,sort_keys=True)+"\n")
    report={"schema":"sports.research.v3_box_parent_reconstruction.v1","status":"RECONSTRUCTED_DEVELOPMENT_ONLY_NOT_AUTHENTICATED_E01",
      "league":a.league,"run_id":os.environ["GITHUB_RUN_ID"],"commit":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
      "config":config,"source_game_count":len(rows),"train_count":len(train),"development_count":len(dev),"held_count":len(holds),
      "source_counts_by_season":dict(Counter(r["season"] for r in rows)),"fits":fits,"metrics":metrics,
      "retained_product_rows":len(output),"output_sha256":sha(f.read_bytes()),"future_perturbation_check":"PASS",
      "all_cutoffs_reconstructed":True,"original_asof_authenticated":False,"admitted_e01_rows":0,"untouched_confirmation_rows":0,
      "market_overlay":False,"official_units":0,"action_authority":False,"production_admission":False}
    (a.output/"reconstruction_manifest.json").write_text(json.dumps(report,sort_keys=True,indent=2)+"\n")
    print(json.dumps({k:v for k,v in report.items() if k not in ("config","fits")},sort_keys=True))
if __name__=="__main__":main()
