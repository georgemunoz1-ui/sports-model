"""Hosted historical CBB v2 point diagnostics on the exposed #174 cohort."""
import argparse, gzip, hashlib, json, math
from collections import defaultdict, deque
from datetime import timedelta
from pathlib import Path
from statistics import mean
from zipfile import ZipFile
from models.experiments import cbb_v2_challenger as C

ZIP_SHA="dc567ce67bed590ded57107b06b9b7553e5379b3e82d91c29634dc2e13680002"
MEMBER_SHA="082414419bc4487353a70268a7c2762a2a8303fa1153ee819ae262ce8f8fba16"
SOURCE_SHA="492f40f2971a572dbe508524c7b8d9f5fd07c4aaf4cc50b33ca7020900825f84"
def require(ok,msg):
    if not ok:raise ValueError(msg)
def sha(b):return hashlib.sha256(b).hexdigest()
def metrics(rows,key):
    if not rows:return None
    base=[r["raw"]-r["actual"] for r in rows]
    err=[r[key]-r["actual"] for r in rows]
    delta=[abs(b)-abs(a) for a,b in zip(base,err)]
    center=mean(delta);g=defaultdict(float)
    for r,d in zip(rows,delta):g[r["date"]]+=d-center
    k=len(g);n=len(rows)
    se=math.sqrt(k/(k-1)*sum(x*x for x in g.values())/n**2) if k>1 else None
    return dict(n=n,slates=k,baseline_mae=mean(map(abs,base)),candidate_mae=mean(map(abs,err)),
                baseline_bias=mean(base),candidate_bias=mean(err),candidate_rmse=math.sqrt(mean(x*x for x in err)),
                mae_delta=center,slate_cluster_se=se,descriptive_95=[center-1.96*se,center+1.96*se] if se is not None else None)
def main():
    a=argparse.ArgumentParser();a.add_argument("--paired",type=Path,required=True);a.add_argument("--source",type=Path,required=True);a.add_argument("--out",type=Path,required=True);a=a.parse_args()
    raw=a.paired.read_bytes();require(sha(raw)==ZIP_SHA,"PAIRED_ARCHIVE_HASH")
    with ZipFile(a.paired) as z:
        names=[n for n in z.namelist() if n.split("/")[-1]=="paired.json"];require(len(names)==1,"PAIRED_MEMBER_ID");data=z.read(names[0])
    require(sha(data)==MEMBER_SHA,"PAIRED_MEMBER_HASH")
    rows=json.loads(data);require(len(rows)==5058 and len({r["event_id"] for r in rows})==5058 and len({r["date"] for r in rows})==130,"PAIRED_CENSUS")
    require(abs(mean(abs(r["base_margin"]-r["actual"]) for r in rows)-9.510048759532584)<1e-10,"BASELINE_PARITY")
    src=a.source.read_bytes();require(sha(src)==SOURCE_SHA,"COMPACT_SOURCE_HASH")
    source={g["event_id"]:g for g in json.loads(gzip.decompress(src)) if g["season"]=="2025-26"}
    records=[]
    for r in rows:
        g=source[r["event_id"]]
        require(r["season"]=="2025-26" and r["reason"] is None and r["home"]==g["home"] and r["away"]==g["away"] and C.clock(r["start"])==C.clock(g["start"]) and r["actual"]==g["home_score"]-g["away_score"],"EVENT_BINDING")
        records.append({**r,"ts":C.clock(r["start"]),"hf":g["home_score"],"af":g["away_score"],"pos":g["possessions"]})
    records.sort(key=lambda r:(r["ts"],r["event_id"]))
    prior=deque(maxlen=15);team=defaultdict(lambda:deque(maxlen=15));league_points=0.;league_pos=0.;i=0
    output=[]
    for r in records:
        # Earlier source starts + 48h < target start. This is a conservative
        # start-time proxy, NOT authenticated historical final observation.
        while i<len(records) and records[i]["ts"]+C.LAG<r["ts"]:
            s=records[i];i+=1
            prior.append(dict(event_id=s["event_id"],start=s["ts"],available=s["ts"]+C.LAG,residual=s["base_margin"]-s["actual"]))
            p=s["pos"]
            valid=p is not None and math.isfinite(p) and p>0
            for k,f,ag in (("home",s["hf"],s["af"]),("away",s["af"],s["hf"])):
                team[s[k]].append((s["event_id"],100*f/p if valid else None,100*ag/p if valid else None,p if valid else None))
            if valid:league_points+=s["hf"]+s["af"];league_pos+=2*p
        if r["date"]<"2026-01-01":continue
        d={"event_id":r["event_id"],"date":r["date"],"actual":r["actual"],"raw":r["base_margin"],"cutoff_proxy":r["ts"].isoformat(),"rolling":None,"interaction":None,"combined":None}
        try:
            rr=C.rolling_bias(prior,cutoff=r["ts"])
            d.update(rolling=r["base_margin"]-rr["bias"],rolling_receipt=rr)
        except ValueError as e:d["rolling_hold"]=str(e)
        h,a2=team[r["home"]],team[r["away"]]
        if len(h)!=15 or len(a2)!=15 or any(x[3] is None for x in (*h,*a2)) or league_pos<=0:
            d["interaction_hold"]="INCOMPLETE_15_MATCHED_TEAM_GAMES_WITH_POSSESSIONS"
        else:
            try:
                m=C.interaction_margin(100*league_points/league_pos,mean(x[1] for x in h),mean(x[2] for x in h),
                    mean(x[1] for x in a2),mean(x[2] for x in a2),mean(x[3] for x in (*h,*a2)))
                d.update(interaction=r["base_margin"]+m["shift"],interaction_receipt=m,
                         home_feature_ids=[x[0] for x in h],away_feature_ids=[x[0] for x in a2])
                if d["rolling"] is not None:d["combined"]=d["rolling"]+m["shift"]
            except ValueError as e:d["interaction_hold"]=str(e)
        output.append(d)
    roll=[r for r in output if r["rolling"] is not None];common=[r for r in output if r["combined"] is not None]
    report={"schema":"sports.v2_challenger_diagnostic.v1","status":"EXECUTED_RETROSPECTIVE_NOT_PROMOTION",
            "source_run":48237088278,"source_artifact":16252163813,"source_zip_sha256":ZIP_SHA,"paired_sha256":MEMBER_SHA,"compact_source_sha256":SOURCE_SHA,
            "evaluation_first_date":"2026-01-01","historical_exposed_cohort":True,"availability_authenticated":False,"input_lag_proxy_hours":48,
            "residual_window":15,"half_life_games":6,"gamma":0.05,"gamma_units":"inverse_points_per_100_possessions",
            "later_rows":len(output),"rolling_all":metrics(roll,"rolling"),"common_cohort":{k:metrics(common,k) for k in ("rolling","interaction","combined")},
            "interaction_holds":len(output)-len(common),"model_ids":[C.ROLLING_ID,C.MATCHUP_ID,C.COMBINED_ID],
            "nhl_status":"BLOCKED_NO_SOURCE_BOUND_GOALIE_SCENARIOS_OR_FITTED_EFFECTS; SYNTHETIC_ARITHMETIC_TESTS_ONLY",
            "cbb_total_winner_distributions":"NOT_EVALUATED_POINT_MARGIN_ONLY","promotion_eligible":False,"action_authority":False,"official_units":0}
    a.out.mkdir(parents=True,exist_ok=False)
    (a.out/"summary.json").write_text(json.dumps(report,indent=2,sort_keys=True,allow_nan=False)+"\n")
    (a.out/"paired.json").write_text(json.dumps(output,sort_keys=True,allow_nan=False)+"\n")
    print("V2_RESEARCH_SUMMARY "+json.dumps(report,sort_keys=True,allow_nan=False))
if __name__=="__main__":main()
