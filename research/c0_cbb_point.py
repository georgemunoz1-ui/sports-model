"""CBB C0 frozen h=6 historical point-only diagnostic. No production writes."""
import argparse
from bisect import bisect_right
from collections import defaultdict, Counter
from datetime import datetime, timedelta
from hashlib import sha256
import gzip
import io
import json
import math
from pathlib import Path
import subprocess
from urllib.request import urlopen
from zoneinfo import ZoneInfo
import numpy as np
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT/"data/research/form_matchup/cbb_2025_2027.json.gz"
ARCHIVE_SHA = "492f40f2971a572dbe508524c7b8d9f5fd07c4aaf4cc50b33ca7020900825f84"
RECEIPT = ROOT/"data/research/form_matchup/college_source_receipt.json"
INCUMBENT = "cbb.men.d1.opponent_adjusted_score_residual.v1.research"
CANDIDATE = "cbb.c0.decay6.neutralized_net_efficiency.margin.v1.research"
H = 6
WINDOW = 15
LAG = timedelta(hours=48)
GRID = (0,.001,.01,.1,1,10,100)
TRAIN_SEASON = "2024-25"
TEST_SEASON = "2025-26"
PT = ZoneInfo("America/Los_Angeles")

def instant(s):
    x = datetime.fromisoformat(str(s).replace("Z","+00:00"))
    if x.utcoffset() is None:
        raise ValueError("MISSING_OFFSET")
    return x

def weights(n=WINDOW):
    w = 2.0**(-np.arange(n)/H)
    return w/w.sum()

def dump(p,x):
    p.write_text(json.dumps(x,sort_keys=True,indent=2,allow_nan=False)+"\n")

def source_rows(out):
    raw = ARCHIVE.read_bytes()
    if sha256(raw).hexdigest()!=ARCHIVE_SHA:
        raise ValueError("CBB_ARCHIVE_HASH")
    receipt=json.loads(RECEIPT.read_bytes())["cbb"]["inputs"]
    metadata={}
    sources={}
    for yr in (2025,2026):
        name=f"mbb_schedule_{yr}.parquet"
        proof=receipt[name]
        with urlopen(proof["source"],timeout=60) as f:
            data=f.read(60*1024*1024+1)
        if sha256(data).hexdigest()!=proof["sha256"]:
            raise ValueError("PINNED_SCHEDULE_HASH")
        (out/name).write_bytes(data)
        sources[name]=proof
        table=pq.read_table(io.BytesIO(data),columns=["game_id","date","season_type","neutral_site","home_id","away_id","home_score","away_score"])
        for r in table.to_pylist():
            eid="CBB:"+str(r["game_id"])
            if eid in metadata:
                raise ValueError("DUPLICATE_SCHEDULE_ID")
            metadata[eid]=r
    seen=set()
    rows=[]
    excluded=[]
    for g in json.loads(gzip.decompress(raw)):
        if g["season"] not in (TRAIN_SEASON,TEST_SEASON):
            continue
        eid=g["event_id"]
        if eid in seen:
            raise ValueError("DUPLICATE_ARCHIVE_ID")
        seen.add(eid)
        m=metadata.get(eid)
        if m is None:
            raise ValueError("UNMATCHED_ARCHIVE_ID:"+eid)
        if (str(m["home_id"]),str(m["away_id"]),m["home_score"],m["away_score"],instant(m["date"]))!=(g["home"],g["away"],g["home_score"],g["away_score"],instant(g["start"])):
            raise ValueError("EVENT_IDENTITY_MISMATCH:"+eid)
        if m["season_type"]!=2:
            excluded.append({"event_id":eid,"season":g["season"],"reason":"OUTSIDE_REGULAR_SEASON"})
            continue
        if type(m["neutral_site"]) is not bool:
            excluded.append({"event_id":eid,"season":g["season"],"reason":"VENUE_UNVERIFIED"})
            continue
        # Explicit allowlist: no odds or incumbent predictions in feature state.
        rows.append(dict(event_id=eid,season=g["season"],start=instant(g["start"]),home=g["home"],away=g["away"],home_score=g["home_score"],away_score=g["away_score"],possessions=g["possessions"],venue=0 if m["neutral_site"] else 1,base_margin=g.get("base_margin")))
    return rows,excluded,sources

def warmup_rows(out):
    """One earlier season for feature initialization only, not training labels.
    Commit-addressed upstream bytes retained and hashed on acquisition."""
    pin="0790e43de19394df681322d21da53e0c77db8ec7"
    prefix=f"https://raw.githubusercontent.com/sportsdataverse/hoopR-mbb-data/{pin}/mbb"
    source={
        "warmup_schedule_2024.parquet":f"{prefix}/schedules/parquet/mbb_schedule_2024.parquet",
        "warmup_boxes_2024.parquet":f"{prefix}/team_box/parquet/team_box_2024.parquet",
    }
    proof={}
    for name,url in source.items():
        with urlopen(url,timeout=60) as f:
            b=f.read(60*1024*1024+1)
        if len(b)>60*1024*1024:
            raise ValueError("WARMUP_SOURCE_TOO_LARGE")
        (out/name).write_bytes(b)
        proof[name]=dict(source=url,sha256=sha256(b).hexdigest(),source_revision=pin,role="FEATURE_WARMUP_ONLY")
    d1={1,2,3,4,5,6,7,8,9,10,11,12,13,14,16,18,19,20,21,22,23,24,25,26,27,29,30,43,44,45,46,49,62}
    keys=["field_goals_attempted","offensive_rebounds","total_turnovers","free_throws_attempted"]
    boxes=defaultdict(list)
    for b in pq.read_table(out/"warmup_boxes_2024.parquet",columns=["game_id","team_id","team_score"]+keys).to_pylist():
        boxes[str(b["game_id"])].append(b)
    rows=[]
    seen=set()
    for s in pq.read_table(out/"warmup_schedule_2024.parquet").to_pylist():
        if not (s["season_type"]==2 and s["status_type_name"]=="STATUS_FINAL" and s["status_type_completed"] and s["home_conference_id"] in d1 and s["away_conference_id"] in d1 and type(s["neutral_site"]) is bool):
            continue
        eid=str(s["game_id"])
        if eid in seen:
            raise ValueError("WARMUP_DUPLICATE_EVENT")
        seen.add(eid)
        if s["home_score"] is None or s["away_score"] is None:
            raise ValueError("WARMUP_FINAL_MISSING")
        bs=boxes[eid]
        expected={(str(s["home_id"]),int(s["home_score"])),(str(s["away_id"]),int(s["away_score"]))}
        valid=len(bs)==2 and all(b["team_score"] is not None for b in bs) and {(str(b["team_id"]),int(b["team_score"])) for b in bs}==expected
        pos=None
        if valid and all(b[k] is not None and math.isfinite(b[k]) and b[k]>=0 for b in bs for k in keys):
            pos=sum(b[keys[0]]-b[keys[1]]+b[keys[2]]+.475*b[keys[3]] for b in bs)/2
        rows.append(dict(event_id="CBB:"+eid,season="2023-24",start=instant(s["date"]),home=str(s["home_id"]),away=str(s["away_id"]),home_score=int(s["home_score"]),away_score=int(s["away_score"]),possessions=pos if pos and pos>0 else None,venue=0 if s["neutral_site"] else 1,base_margin=None))
    return rows,proof

def features(rows):
    """Retrospective 48h start embargo, NOT authenticated completion/availability.
    Each adjusted historical rate is frozen using only prior embargo-eligible games.
    Missing observations occupy their original history slot.
    """
    history=defaultdict(list)
    clock=defaultdict(list)
    prior_venue=[]
    venue_clock=[]
    venue_sum=[0.]
    out=[]
    def eligible(team,boundary):
        end=bisect_right(clock[team],boundary)
        return history[team][max(0,end-WINDOW):end]
    def profile(h):
        if len(h)!=WINDOW or any(r["net"] is None or r["pos"] is None for r in h):
            return None
        recent=h[::-1]
        w=weights()
        return (float(w@np.array([r["net"] for r in recent])),float(w@np.array([r["pos"] for r in recent])),[r["id"] for r in recent])
    for g in sorted(rows,key=lambda r:(r["start"],r["event_id"])):
        boundary=g["start"]-LAG
        hh,aa=eligible(g["home"],boundary),eligible(g["away"],boundary)
        hp,ap=profile(hh),profile(aa)
        if hp is not None and ap is not None:
            exp=(hp[1]+ap[1])/2
            out.append(dict(event_id=g["event_id"],season=g["season"],start=g["start"].isoformat(),history_bound=boundary.isoformat(),date=g["start"].astimezone(PT).date().isoformat(),venue=g["venue"],home=g["home"],away=g["away"],home_history=hp[2],away_history=ap[2],home_form=hp[0],away_form=ap[0],exposure=exp,x=(hp[0]-ap[0])*exp/100,actual=g["home_score"]-g["away_score"],base_margin=g["base_margin"],reason=None))
        else:
            out.append(dict(event_id=g["event_id"],season=g["season"],reason="INCOMPLETE_ADJUSTED_15_GAME_HISTORY"))
        pos=g["possessions"]
        valid=pos is not None and math.isfinite(pos) and pos>0
        rates=[100*g["home_score"]/pos,100*g["away_score"]/pos] if valid else [None,None]
        k=bisect_right(venue_clock,boundary)
        hfa=venue_sum[k]/k if k>=100 else None
        # Historical neutralization is not a second prediction-stage home adjustment.
        if valid and (g["venue"]==0 or hfa is not None):
            h=rates[0]-g["venue"]*(hfa or 0)/2
            a=rates[1]+g["venue"]*(hfa or 0)/2
        else:
            h=a=None
        for team,sc,al,opp in ((g["home"],h,a,aa),(g["away"],a,h,hh)):
            net=None
            if sc is not None and len(opp)>=5 and all(r["sc"] is not None and r["al"] is not None for r in opp):
                net=(sc-float(np.mean([r["al"] for r in opp])))+(float(np.mean([r["sc"] for r in opp]))-al)
            clock[team].append(g["start"])
            history[team].append(dict(id=g["event_id"],sc=sc,al=al,net=net,pos=pos if valid else None))
        if valid and g["venue"]:
            venue_clock.append(g["start"])
            venue_sum.append(venue_sum[-1]+rates[0]-rates[1])
    return out

def fit(rows,lam):
    # No unconditional intercept: a neutral identical-team matchup has mean zero.
    # Scale without centering to preserve side-swap antisymmetry.
    x=np.array([r["x"] for r in rows],float)
    v=np.array([r["venue"] for r in rows],float)
    y=np.array([r["actual"] for r in rows],float)
    sd=float(x.std())
    if sd<=1e-9 or not np.any(v):
        raise ValueError("DEGENERATE_TRAINING_DESIGN")
    design=np.column_stack([x/sd,v])
    penalty=np.diag([lam,0.])
    b=np.linalg.lstsq(design.T@design/len(y)+penalty,design.T@y/len(y),rcond=None)[0]
    return dict(scale=sd,beta=float(b[0]/sd),home_margin_points=float(b[1]),lambda_beta=lam)

def predict(r,s):
    return s["beta"]*r["x"]+s["home_margin_points"]*r["venue"]

def choose(train):
    dates=sorted({r["date"] for r in train})
    if len(dates)<8:
        raise ValueError("INSUFFICIENT_CHRONOLOGICAL_FOLDS")
    chunks=np.array_split(np.array(dates[len(dates)//2:]),3)
    folds=[]
    for c in chunks:
        va=[r for r in train if c[0]<=r["date"]<=c[-1]]
        first=min(instant(r["start"]) for r in va)
        tr=[r for r in train if r["date"]<c[0] and instant(r["start"])<=first-LAG]
        if len(tr)<50 or len(va)<20:
            raise ValueError("INSUFFICIENT_CHRONOLOGICAL_FOLDS")
        folds.append((tr,va))
    scores=[]
    for lam in GRID:
        losses=[]
        fold_info=[]
        for tr,va in folds:
            state=fit(tr,lam)
            errors=[abs(predict(r,state)-r["actual"]) for r in va]
            losses.extend(errors)
            fold_info.append(dict(train_n=len(tr),validation_n=len(va),train_last=tr[-1]["date"],validation_first=min(r["date"] for r in va),validation_last=max(r["date"] for r in va),mae=float(np.mean(errors))))
        scores.append(dict(lam=lam,mae=float(np.mean(losses)),folds=fold_info))
    best=min(s["mae"] for s in scores)
    selected=max(s["lam"] for s in scores if s["mae"]<=best+1e-10)
    return selected,scores

def summary(rows):
    a=np.array([r["candidate_margin"]-r["actual"] for r in rows])
    b=np.array([r["base_margin"]-r["actual"] for r in rows])
    d=np.abs(a)-np.abs(b)
    groups=defaultdict(float)
    for r,e in zip(rows,d):
        groups[r["date"]]+=float(e-d.mean())
    n=len(rows); g=len(groups)
    se=math.sqrt(g/(g-1)*sum(x*x for x in groups.values())/n**2) if g>1 else None
    return dict(n=n,slates=g,candidate_mae=float(np.abs(a).mean()),incumbent_mae=float(np.abs(b).mean()),candidate_signed_error=float(a.mean()),incumbent_signed_error=float(b.mean()),delta_mae=float(d.mean()),clustered_se=se,descriptive_95=[float(d.mean()-1.96*se),float(d.mean()+1.96*se)] if se is not None else None,illustrative_realized_mde_80=2.802*se if se is not None else None,precision_screen="UNDERPOWERED_NOT_EVALUATED" if n<300 or g<30 or se is None or 2.802*se>1 else "DESCRIPTIVE_PRECISION_FLOOR_MET",qualification="HISTORICAL_DESCRIPTIVE_ONLY",note="Realized MDE is descriptive, not development-only prospective power certification.")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    root=args.output
    root.mkdir(parents=True,exist_ok=False)
    meta=dict(candidate=CANDIDATE,incumbent=INCUMBENT,half_life=H,train=TRAIN_SEASON,holdout=TEST_SEASON,market_input=False,retrospective=True,source_availability_verified=False,forecast_eligibility=False,action_authority=False,official_units=0,code_sha=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),archive_sha256=ARCHIVE_SHA,information_policy="48h start embargo proxy; source completion and original availability clocks not authenticated; no prospective enrollment")
    dump(root/"protocol.json",meta)
    try:
        rows,held,proof=source_rows(root)
        warm,wp=warmup_rows(root)
        if not warm or max(r["start"] for r in warm)>=min(r["start"] for r in rows) or set(r["event_id"] for r in warm)&set(r["event_id"] for r in rows):
            raise ValueError("INVALID_WARMUP_SCOPE")
        proof.update(wp)
        profiles=features(warm+rows)
        dump(root/"prefit-coverage.json",dict(warmup_n=len(warm),warmup_sources=wp,training_scope_n=sum(r["season"]==TRAIN_SEASON for r in rows),training_eligible_n=sum(r["season"]==TRAIN_SEASON and r["reason"] is None for r in profiles),eligible_training_dates=sorted({r["date"] for r in profiles if r["season"]==TRAIN_SEASON and r["reason"] is None}),holdout_scope_n=sum(r["season"]==TEST_SEASON for r in rows),scope_exclusions=held))
        train=[r for r in profiles if r["season"]==TRAIN_SEASON and r["reason"] is None]
        test=[r for r in profiles if r["season"]==TEST_SEASON and r["reason"] is None and r["base_margin"] is not None and math.isfinite(r["base_margin"])]
        train.sort(key=lambda r:(r["date"],r["event_id"]))
        lam,trials=choose(train)
        state=fit(train,lam)
        dump(root/"fit.json",dict(state=state,trials=trials,training_n=len(train),training_ids=[r["event_id"] for r in train],sources=proof))
        paired=[]
        for r in test:
            paired.append({**r,"candidate_margin":predict(r,state)})
        if not paired:
            raise ValueError("NO_PAIRED_HOLDOUT")
        result=summary(paired)
        test_ids={p["event_id"] for p in test}
        result.update(train_n=len(train),selected_lambda=lam,source_rows=len(rows),warmup_n=len(warm),holdout_source_rows=sum(r["season"]==TEST_SEASON for r in rows),held_reasons=dict(Counter(r["reason"] or "MISSING_INCUMBENT_MARGIN" for r in profiles if r["season"]==TEST_SEASON and r["event_id"] not in test_ids)),scope_exclusions=dict(Counter(r["reason"] for r in held if r["season"]==TEST_SEASON)),scope="REGULAR_SEASON_POINT_MARGIN_ONLY",status="EXECUTED_RETROSPECTIVE")
        dump(root/"paired.json",paired)
        dump(root/"exclusions.json",held+[r for r in profiles if r["reason"] is not None]+[dict(event_id=r["event_id"],season=r["season"],reason="MISSING_INCUMBENT_MARGIN") for r in profiles if r["season"]==TEST_SEASON and r["reason"] is None and r["event_id"] not in test_ids])
        dump(root/"summary.json",result)
        print(json.dumps(result,sort_keys=True))
    except Exception as exc:
        dump(root/"failure.json",dict(status="REFUSED",failure_class=type(exc).__name__,reason=str(exc)[:500]))
        raise

if __name__=="__main__":
    main()
