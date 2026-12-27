"""Hosted-only historical CBB V3 study; no production or card writes.

Historical reconstruction uses the native margin update rule, not as-issued V1.
Public schedule bytes pinned to the incumbent's upstream revision.
A bounded ESPN DK close pilot is not a full historical market panel.
"""
from __future__ import annotations
import argparse
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import time
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd
from scipy.stats import norm
from scripts.v3_spread_engine import V3SpreadEngine, CLOSE_SCOPE, FIT_END

PIN = "0790e43de19394df681322d21da53e0c77db8ec7"
UPSTREAM = "https://raw.githubusercontent.com/sportsdataverse/hoopR-mbb-data/" + PIN + "/mbb/schedules/parquet/"
NATIVE_CODE = "7efcddbba8d7b5fcc410cb6c4120be1fce44c522"
REPLAY_ID = "cbb.native_margin_rule.2022_prior.48h_proxy.reconstruction.v1.research"
D1 = {1,2,3,4,5,6,7,8,9,10,11,12,13,14,16,18,19,20,21,22,23,24,25,26,27,29,30,43,44,45,46,49,62}
PT = "America/Los_Angeles"
MIN_GAMES, MIN_SLATES = 300, 30
COLUMNS = ["game_id","season","season_type","date","neutral_site","home_id","away_id",
           "home_conference_id","away_conference_id","home_score","away_score",
           "status_type_name","status_type_completed"]
BASE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/mens-college-basketball/events/"

def digest(b): return sha256(b).hexdigest()
def now(): return datetime.now(timezone.utc).isoformat()
def dump(p, value):
    p.write_text(json.dumps(value, sort_keys=True, indent=2, allow_nan=False)+"\n")
def stamp(v):
    t = pd.Timestamp(v)
    if pd.isna(t) or t.tzinfo is None: raise ValueError("MISSING_SOURCE_OFFSET")
    return t.tz_convert("UTC")
def get(url, limit=35*1024*1024):
    with urlopen(Request(url, headers={"User-Agent":"cbb-v3-research"}), timeout=30) as f:
        data = f.read(limit+1)
    if len(data)>limit: raise ValueError("SOURCE_SIZE_LIMIT")
    return data

def acquire(out):
    proof, rows, seen, holds = {}, [], set(), Counter()
    for yr in range(2022,2027):
        name = f"mbb_schedule_{yr}.parquet"
        url = UPSTREAM + name
        raw = get(url)
        (out/name).write_bytes(raw)
        d = pd.read_parquet(io.BytesIO(raw))
        proof[name] = dict(url=url, sha256=digest(raw), retrieved_at_utc=now(),
                           rows=len(d), columns=list(d.columns),
                           market_like_columns=[str(c) for c in d if any(k in str(c).lower() for k in ("odds","spread","book","provider","close"))])
        d = d[COLUMNS]
        d = d[(d.season==yr)&d.season_type.isin([2,3])&(d.status_type_name=="STATUS_FINAL")&
              (d.status_type_completed==True)&d.home_conference_id.isin(D1)&d.away_conference_id.isin(D1)]
        for r in d.itertuples(index=False):
            eid = "CBB:"+str(int(r.game_id))
            if eid in seen: raise ValueError("DUPLICATE_EVENT:"+eid)
            seen.add(eid)
            t=stamp(r.date)
            day=t.tz_convert(PT).date().isoformat()
            if day >= "2026-01-01": continue
            if pd.isna(r.neutral_site) or not isinstance(r.neutral_site,(bool,np.bool_)):
                holds["VENUE_UNVERIFIED"]+=1; continue
            if any(pd.isna(v) for v in (r.home_score,r.away_score,r.home_id,r.away_id)):
                holds["FINAL_OR_ID_MISSING"]+=1; continue
            hs, a = int(r.home_score), int(r.away_score)
            h, v = str(int(r.home_id)),str(int(r.away_id))
            if hs != r.home_score or a != r.away_score or min(hs,a)<=0 or hs==a or h==v:
                holds["INVALID_FINAL"]+=1; continue
            rows.append(dict(event_id=eid,start=t,slate_date=day,season=yr,home=h,away=v,
                             actual_margin=hs-a,neutral=bool(r.neutral_site)))
    dump(out/"source_inventory.json",dict(source_pin=PIN,sources=proof,exclusions=dict(holds),
        note="Archive schema inspection only; generic odds columns do not authenticate DK closing prices or clocks."))
    return sorted(rows,key=lambda r:(r["start"],r["event_id"]))

def replay(rows):
    """Prior uses only season ending 2022; same 0.08 margin update and 0.50
    offseason retention. 48h after latest slate tip proxy, not actual availability.
    Current V1 uses a later prior and different daily history timing.
    """
    warm=[g["actual_margin"] for g in rows if g["season"]==2022 and not g["neutral"]]
    if len(warm)<100: raise ValueError("MISSING_WARMUP_PRIOR")
    prior=float(np.mean(warm))
    state=defaultdict(lambda: [0.0,0])
    pending=deque()
    groups=defaultdict(list)
    for g in rows: groups[g["slate_date"]].append(g)
    out=[]; previous=None
    for day,batch in sorted(groups.items()):
        cutoff=pd.Timestamp(day,tz=PT).tz_convert("UTC")
        while pending and pending[0][0] < cutoff:
            _,changes=pending.popleft()
            for team, delta in changes:
                state[team][0]+=delta; state[team][1]+=1
        seasons={g["season"] for g in batch}
        if len(seasons)!=1: raise ValueError("MIXED_SEASON_SLATE")
        season=next(iter(seasons))
        if previous is not None and season!=previous:
            if pending: raise ValueError("UNMATURED_PREVIOUS_SEASON")
            for v in state.values(): v[0]*=.50
        previous=season
        changes=[]
        available=max(g["start"] for g in batch)+pd.Timedelta(hours=48)
        for g in batch:
            h,a=state[g["home"]],state[g["away"]]
            m=h[0]-a[0]+prior*int(not g["neutral"])
            if day >= "2023-01-01":
                out.append(dict(event_id=g["event_id"],slate_date=day,
                    start_utc=g["start"].isoformat(),cutoff_utc=cutoff.isoformat(),
                    result_available_proxy_utc=available.isoformat(),home_id=g["home"],away_id=g["away"],
                    actual_margin=g["actual_margin"],incumbent_margin=m if min(h[1],a[1])>=5 else None,
                    replay_id=REPLAY_ID))
            delta=.08*(g["actual_margin"]-m)
            changes.extend([(g["home"],delta),(g["away"],-delta)])
        pending.append((available,changes))
    return pd.DataFrame(out),prior

def paired_delta(frame, pred, ref):
    y=frame.actual_margin.to_numpy(float)
    d=np.abs(pred-y)-np.abs(ref-y)
    n=len(d); groups=frame.assign(delta=d-d.mean()).groupby("slate_date").delta.sum()
    k=len(groups)
    se=float(np.sqrt(k/(k-1)*np.sum(groups.to_numpy()**2)/n**2)) if k>1 else None
    return dict(delta_mae=float(d.mean()),slate_clustered_se=se,
                descriptive_95=[float(d.mean()-1.96*se),float(d.mean()+1.96*se)] if se is not None else None)

def metrics(y,p):
    e=p-y
    return dict(n=len(e),mae=float(np.abs(e).mean()),rmse=float(np.sqrt(np.mean(e**2))),
                signed_error=float(e.mean()),residual_sd=float(np.std(e,ddof=1)))

def adequate(frame):
    return len(frame)>=MIN_GAMES and frame.slate_date.nunique()>=MIN_SLATES

def price(v):
    if str(v).upper()=="EVEN": return 100
    x=float(v)
    if not np.isfinite(x) or abs(x)<100 or x!=int(x): raise ValueError("INVALID_ODDS")
    return int(x)

def parse_close(row, comp_raw, odds_raw):
    eid=row["event_id"].split(":")[1]
    c,q=json.loads(comp_raw),json.loads(odds_raw)
    teams={x["homeAway"]:str(x["id"]) for x in c["competitors"]}
    if str(c["id"])!=eid or stamp(c["date"])!=stamp(row["start_utc"]) or teams!={"home":row["home_id"],"away":row["away_id"]}:
        raise ValueError("FIXTURE_IDENTITY_MISMATCH")
    if q.get("pageCount")!=1 or q.get("count")!=len(q.get("items",[])):
        raise ValueError("ODDS_PAGE_INCOMPLETE")
    dk=[x for x in q["items"] if str(x["provider"]["id"])=="100" and x["provider"]["name"]=="Draft Kings"]
    if len(dk)!=1: raise ValueError("DK_PREGAME_PROVIDER_UNAVAILABLE")
    h,a=[dk[0][k+"TeamOdds"]["close"] for k in ("home","away")]
    s=float(h["pointSpread"]["american"]); opp=float(a["pointSpread"]["american"])
    if not np.isfinite(s) or s!=-opp or abs(2*s-round(2*s))>1e-9:
        raise ValueError("INVALID_PAIRED_HANDICAP")
    return dict(event_id=row["event_id"],book="DraftKings",market_spread=s,
                home_odds=price(h["spread"]["american"]),away_odds=price(a["spread"]["american"]),
                quote_scope=CLOSE_SCOPE,quote_observed_utc=None,
                source_hashes=dict(competition=digest(comp_raw),odds=digest(odds_raw)))

def collect_closes(rows,out,pilot_per_year,archive):
    """Optional reviewed raw archive manifest: list of event_id, competition_sha256,
    odds_sha256, and exact URLs. Files named <numericid>-competition/odds.json.
    A published close without a provider clock remains a retrospective reference.
    """
    dest=out/"close_sources";dest.mkdir()
    byid={r["event_id"]:r for r in rows.to_dict("records")}
    if archive:
        items=json.loads((archive/"manifest.json").read_bytes())
        if len({x["event_id"] for x in items})!=len(items):raise ValueError("DUPLICATE_ARCHIVE_QUOTE")
    else:
        items=[]
        for yr in (2023,2024,2025):
            f=rows[rows.slate_date.str.startswith(str(yr))]
            if len(f):
                for k in np.linspace(0,len(f)-1,min(len(f),pilot_per_year),dtype=int):
                    items.append(dict(event_id=f.iloc[k].event_id))
    result=[];receipts=[]
    for item in items:
        eid=item["event_id"]
        if eid not in byid:
            receipts.append(dict(event_id=eid,status="NO_MATCHED_REPLAY"));continue
        n=eid.split(":")[1]
        root=BASE+n+"/competitions/"+n
        receipt=dict(event_id=eid,scope=CLOSE_SCOPE)
        try:
            blobs={}
            for kind,url in (("competition",root),("odds",root+"/odds")):
                filename=n+"-"+kind+".json"
                if archive:
                    raw=(archive/filename).read_bytes()
                    if item[kind+"_url"]!=url or item[kind+"_sha256"]!=digest(raw):
                        raise ValueError("ARCHIVE_SOURCE_MISMATCH")
                else:
                    raw=get(url,2*1024*1024)
                    time.sleep(.25)
                (dest/filename).write_bytes(raw)
                receipt[kind]=dict(url=url,sha256=digest(raw),retrieved_at_utc=now(),
                                   retrieval_is_quote_observation=False)
                blobs[kind]=raw
            result.append(parse_close(byid[eid],blobs["competition"],blobs["odds"]))
            receipt["status"]="MATCHED_PUBLISHED_CLOSE_UNTIMED"
        except Exception as e:
            receipt.update(status="HOLD",reason=type(e).__name__+": "+str(e)[:180])
        receipts.append(receipt)
    dump(out/"close_receipts.json",receipts)
    return pd.DataFrame(result,columns=["event_id","book","market_spread","home_odds","away_odds",
        "quote_scope","quote_observed_utc","source_hashes"]),receipts

def evaluate_arm(arm,train,test):
    engine=V3SpreadEngine(arm=arm,market_scope=CLOSE_SCOPE if arm!="A" else None).fit(train)
    pred=engine.predict_adjusted_margin(test)
    actual=test.actual_margin.to_numpy(float)
    baseline=test.incumbent_margin.to_numpy(float)
    d=dict(model_id=engine.model_id,market_input=arm!="A",train_n=len(train),test_n=len(test),
        test_slates=int(test.slate_date.nunique()),sigma=engine.sigma,calibration=engine.calibration,
        beta_1=engine.beta_1,train_feature_range=list(engine.train_range),
        out_of_range_n=int(engine.extrapolation_flags(test).sum()),
        candidate=metrics(actual,pred),reconstructed_control=metrics(actual,baseline),
        paired_vs_control=paired_delta(test,pred,baseline),
        approximate_normal_interval_coverage={str(k):float(np.mean(np.abs(actual-pred)<=norm.ppf((1+k)/2)*engine.sigma))
            for k in (.5,.8,.9)})
    p=test.copy();p["candidate_margin"]=pred;p["candidate_minus_actual"]=pred-actual
    if arm!="A":
        s=test.market_spread.to_numpy(float)
        d["published_close_reference"]=metrics(actual,-s)
        d["paired_vs_close"]=paired_delta(test,pred,-s)
        probs=[engine.calculate_cover_probability(m,line) for m,line in zip(pred,s)]
        outcome=np.sign(actual+s)
        tri=np.array([[q["p_home_cover"],q["p_push"],q["p_away_cover"]] for q in probs])
        target=np.column_stack([outcome>0,outcome==0,outcome<0]).astype(float)
        decisive=outcome!=0
        d["ats"]=dict(home_cover=int((outcome>0).sum()),push=int((outcome==0).sum()),
             away_cover=int((outcome<0).sum()),class_sum_brier=float(np.mean(np.sum((tri-target)**2,axis=1))),
             log_loss=float(-np.log(np.maximum(np.sum(tri*target,axis=1),1e-15)).mean()))
        if decisive.any():
            pp=tri[decisive,0]/(tri[decisive,0]+tri[decisive,2])
            zz=(outcome[decisive]>0).astype(float)
            def implied(a):return np.where(a<0,-a/(-a+100),100/(a+100))
            ph=implied(test.home_odds.to_numpy(float)[decisive]);pa=implied(test.away_odds.to_numpy(float)[decisive])
            q=ph/(ph+pa)
            d["ats"].update(decisive_n=len(zz),model_conditional_brier=float(np.mean((pp-zz)**2)),
                 published_close_no_vig_brier=float(np.mean((q-zz)**2)),
                 preferred_cover_wins=int(np.sum((pp>=.5)==(zz==1))),
                 preferred_cover_losses=int(np.sum((pp>=.5)!=(zz==1))))
        for key in probs[0]:p[key]=[q[key] for q in probs]
    return engine,d,p

def main():
    a=argparse.ArgumentParser()
    a.add_argument("--output",required=True,type=Path)
    a.add_argument("--pilot-per-year",type=int,default=4)
    a.add_argument("--close-archive",type=Path)
    args=a.parse_args()
    if not 0<=args.pilot_per_year<=10:raise ValueError("BOUNDED_PILOT_REQUIRED")
    out=args.output;out.mkdir(parents=True,exist_ok=False)
    report=dict(schema="cbb.v3.research.v1",status="STARTED",action="NO_PICK",official_units=0,
        registration=False,promotion=False,market_blind_incumbent_changed=False,replay_id=REPLAY_ID,
        native_reference_commit=NATIVE_CODE,code_commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
        train="2023-2024 calendar PT, final label proxy before 2025",test="2025 calendar PT",
        provenance="RECONSTRUCTED_HISTORICAL_NOT_AS_ISSUED; 48h result availability proxy; 2025 exposed historical outcomes, not prospective")
    try:
        rows=acquire(out);panel,prior=replay(rows);panel.to_csv(out/"reconstructed_margin_panel.csv",index=False)
        good=panel[panel.incumbent_margin.notna()].copy()
        train=good[(good.slate_date<"2025-01-01") &
            (pd.to_datetime(good.result_available_proxy_utc,utc=True)<FIT_END)].copy()
        test=good[good.slate_date>="2025-01-01"].copy()
        report["coverage"]=dict(by_year=panel.assign(year=panel.slate_date.str[:4]).groupby("year").size().to_dict(),
            replay_eligible_by_year=good.assign(year=good.slate_date.str[:4]).groupby("year").size().to_dict(),
            warmup_home_advantage=prior,train_n=len(train),test_n=len(test))
        if not adequate(train) or not adequate(test):raise ValueError("POINT_STUDY_SAMPLE_GATE")
        engine,summary,pred=evaluate_arm("A",train,test)
        pred.to_csv(out/"v3a_2025_holdout.csv",index=False)
        report["A"]=summary
        examples=pd.DataFrame([
            dict(event_id="CBB:401925951",incumbent_margin=-0.997254508503346,market_spread=7.5),
            dict(event_id="CBB:401909530",incumbent_margin=21.568240373311873,market_spread=-33.5)])
        # No December 9 outcomes enter fit or examples. This is an after-issuance
        # sensitivity readback using the frozen archived point fields, not a new card.
        vals=engine.predict_adjusted_margin(examples)
        report["frozen_point_diagnostics"]=dict(
            status="POST_ISSUANCE_RESEARCH_SENSITIVITY_NOT_A_FORECAST",
            source_run=48243356086,source_csv_sha256="adda8f8c3c40bdb004ba78d0d0990a7dd6a0f2ad56d5851d2072aa8c157b674d",
            replay_transfer_unvalidated=True,rows=[dict(event_id=r.event_id,original_home_margin=r.incumbent_margin,
                archived_home_handicap=r.market_spread,location_challenger_home_margin=float(v),
                v3_market_adjusted_spread=None,action="NO_PICK") for r,v in zip(examples.itertuples(),vals)])
        closes,receipts=collect_closes(good,out,args.pilot_per_year,args.close_archive)
        closes.to_csv(out/"published_dk_close_panel.csv",index=False)
        mt=train.merge(closes,on="event_id",validate="one_to_one");me=test.merge(closes,on="event_id",validate="one_to_one")
        report["market_coverage"]=dict(attempted=len(receipts),matched=len(closes),train_n=len(mt),test_n=len(me),
            authenticated_quote_clocks=0,minimum_games_each=MIN_GAMES,minimum_slates_each=MIN_SLATES,
            status="PUBLISHED_CLOSE_UNTIMED_ONLY")
        for arm in ("D","D_SPLINE"):
            if not adequate(mt) or not adequate(me):
                report[arm]=dict(status="HOLD_INSUFFICIENT_MATCHED_DK_HISTORICAL_PANEL",fit=False)
            else:
                try:
                    _,s,p=evaluate_arm(arm,mt,me);report[arm]=s
                    p.to_csv(out/(arm+"_2025_holdout.csv"),index=False)
                except ValueError as e:
                    report[arm]=dict(status="HOLD",reason=str(e),fit=False)
        report["status"]="RESEARCH_READBACK_COMPLETE_WITH_LIMITATIONS"
    except Exception as e:
        report.update(status="HOLD_STUDY_FAILURE",reason=type(e).__name__+": "+str(e))
        dump(out/"report.json",report);raise
    dump(out/"report.json",report)
    print(json.dumps(report,sort_keys=True,allow_nan=False))

if __name__=="__main__":main()
