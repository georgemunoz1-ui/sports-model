"""Read-only daily evidence report. Never a production card or a registry writer."""
import argparse
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from collections import Counter
from zoneinfo import ZoneInfo
import numpy as np

LEAGUES=("cbb","nba","nhl","nfl","cfb","mlb","wnba","mls")
STAGES=("raw-operational","raw-recovery")+LEAGUES
PT=ZoneInfo("America/Los_Angeles")
def need(ok,reason):
    if not ok: raise ValueError(reason)
def stamp(s):
    t=datetime.fromisoformat(s.replace("Z","+00:00"))
    need(t.tzinfo is not None,"NAIVE_TIME")
    return t.astimezone(timezone.utc)
def digest(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for b in iter(lambda:f.read(1048576),b""):h.update(b)
    return h.hexdigest()
def read(p):return json.loads(Path(p).read_bytes())
def member(root,name,manifest):
    p=(root/name).resolve()
    need(name in manifest and p.is_relative_to(root.resolve()) and p.is_file() and not (root/name).is_symlink(),"UNBOUND_MEMBER:"+str(name))
    need(digest(p)==manifest[name],"MEMBER_DIGEST:"+name)
    return p
def manifest(root,name="stage_manifest.json"):
    m=read(root/name)
    need(isinstance(m,dict) and bool(m),"EMPTY_MANIFEST")
    actual={str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and p!=root/name}
    need(actual==set(m) and not any(p.is_symlink() for p in root.rglob("*")),"MEMBER_CENSUS")
    for n in m:member(root,n,m)
    return m
def receipt(root,label,day,run,attempt,sha):
    m=manifest(root);r=read(member(root,"stage_receipt.json",m))
    need((r["schema"],r["stage"],r["date"],str(r["run_id"]),str(r["run_attempt"]),r["code_sha"])==
         ("sports.daily_card_stage.v1",label,day,str(run),str(attempt),sha),"STAGE_IDENTITY")
    p=r["producer"]
    need((str(p["run_id"]),str(p["run_attempt"]),p["commit"],p["execution"])==(str(run),str(attempt),sha,"github_actions"),"PRODUCER_IDENTITY")
    need(r["action_authority"] is False and r["official_units"]==0 and r["qualification"]=="NO_PICK","AUTHORITY")
    need(stamp(r["started_at_utc"])<=stamp(r["finished_at_utc"]),"STAGE_CLOCK")
    return r,m
def identity(e):
    c,=e["competitions"]
    sides={v["homeAway"]:v["team"] for v in c["competitors"]}
    need(set(sides)=={"home","away"} and len(c["competitors"])==2 and str(c["id"])==str(e["id"]),"EVENT_IDENTITY")
    return (str(e["id"]),stamp(e["date"]),str(sides["home"]["id"]),str(sides["away"]["id"]))
def provider_inventory(root,r,m):
    prefix=r["bundle"]+"/";day=r["date"]
    need(prefix==day+"/operational/","BUNDLE_SCOPE")
    need(digest(member(root,prefix+"manifest.json",m))==r["bundle_manifest_sha256"],"BUNDLE_HASH")
    bm=read(root/(prefix+"manifest.json"))
    need(bm=={k[len(prefix):]:v for k,v in m.items() if k.startswith(prefix) and k!=prefix+"manifest.json"},"BUNDLE_MEMBER_CENSUS")
    report=read(member(root,prefix+"report.json",m))
    need(report["date"]==day and report["source_capture_only"] is True and report["action_authority"] is False,"SOURCE_SCOPE")
    events=read(member(root,prefix+"events.json",m));result={}
    for league,records in events.items():
        if league not in LEAGUES:continue
        # Three adjacent UTC scoreboard requests are the dated provider scope.
        wanted={(datetime.fromisoformat(day)+__import__("datetime").timedelta(days=i)).strftime("%Y%m%d") for i in (-1,0,1)}
        sources=[s for s in report["sources"] if s.get("league")==league and s.get("kind")=="schedule"
                 and any(("dates="+d+"&") in s.get("url","") for d in wanted)]
        bound={};clocks=[]
        for s in sources:
            need(s["status"]=="CAPTURED" and s["http_status"]==200 and s["url"]==s["final_url"],"SOURCE_FAILED:"+league)
            raw=member(root,prefix+s["raw_path"],m)
            need(digest(raw)==s["raw_sha256"],"SOURCE_HASH")
            body=read(raw);need(isinstance(body.get("events"),list) and not body.get("error") and not body.get("errors"),"SOURCE_SCHEMA")
            need(len(body["events"])<1000,"PAGINATION_UNPROVEN")
            t=stamp(s["retrieved_at_utc"])
            need(stamp(s["requested_at_utc"])<=t<=stamp(r["finished_at_utc"]),"SOURCE_CLOCK")
            clocks.append(t)
            for e in body["events"]:
                ident=identity(e)
                if ident[1].astimezone(PT).date().isoformat()!=day:continue
                if ident[0] in bound:need(bound[ident[0]]==ident,"SOURCE_EVENT_CONFLICT")
                bound[ident[0]]=ident
        observed={}
        for eid,rec in records.items():
            ident=identity(rec["event"])
            if ident[1].astimezone(PT).date().isoformat()!=day:continue
            need(str(eid)==ident[0],"NORMALIZED_EVENT_ID")
            observed[str(eid)]=ident
        need(bound==observed,"PROVIDER_CENSUS_MISMATCH:"+league)
        seen={d for d in wanted if any("dates="+d+"&" in s["url"] for s in sources)}
        result[league]={"scope":"CAPTURED_PROVIDER_ONLY","source_window_complete":seen==wanted,
                       "count":len(bound) if seen==wanted else None,"event_ids":sorted(bound),
                       "earliest_capture_utc":min(clocks).isoformat() if clocks else None}
    return result
def paired_stats(home,away,league):
    need(home.ndim==away.ndim==1 and home.shape==away.shape and 0<len(home)<=1000000 and
         all(a.dtype.kind in "iu" and int(a.min())>=0 and int(a.max())<=2**30 for a in (home,away)),"SCORE_ARRAY_DOMAIN")
    h,a=home.astype("int64"),away.astype("int64")
    if league in {"cbb","nba","wnba","nhl","mlb","cfb"}:need(np.all(h!=a),"FINAL_TIE_UNSUPPORTED")
    margin,total=h-a,h+a
    need(np.all((margin-total)%2==0) and np.all(np.abs(margin)<=total),"SCORE_LATTICE")
    _,count=np.unique(np.column_stack((h,a)),axis=0,return_counts=True)
    ess=float(len(h)**2/(count.astype("float64")@count.astype("float64")))
    return {"count":len(h),"distinct_pairs":len(count),"effective_support":ess,
            "home_win_sample":float((h>a).mean()),"tie_sample":float((h==a).mean()),
            "context_status":("STRUCTURAL_CONTEXT_ONLY" if len(count)>=250 else "LOW_SUPPORT_HOLD")
              if league in {"nba","cbb","wnba"} else "LEAGUE_SUPPORT_PROFILE_UNVALIDATED",
            "predictive_joint_scorecard_allowed":False,"new_quote_ladder_allowed":False,
            "ot_mechanism_verified":False}
def cdf_gap(values,law):
    support=np.asarray(law["support"]);p=np.asarray(law["masses"],dtype=float)
    need(support.ndim==1 and p.shape==support.shape and len(p)>0 and np.all(np.diff(support)>0)
         and np.isfinite(p).all() and (p>=0).all() and abs(p.sum()-1)<1e-8,"LAW_DOMAIN")
    need(np.isin(values,support).all(),"DRAW_OUTSIDE_LAW")
    s=np.sort(values);q=np.searchsorted(s,support,side="right")/len(s)
    return float(np.max(np.abs(q-np.cumsum(p))))
def read_card(root,r,m):
    from scripts.daily_card_workflow import check_generated_ids, verify_draws
    from scripts.card_simulation_view import samples
    from scripts.ranking_approvals import research_only
    path=member(root,r["card"],m);need(digest(path)==r["card_sha256"],"CARD_HASH")
    c=read(path);research_only(c)
    need((c.get("date") or c.get("card_date"))==r["date"],"CARD_DATE")
    need(c["league"].lower()==r["stage"],"CARD_LEAGUE")
    cutoff,writer=stamp(c["as_of_utc"]),stamp(c["generated_at_utc"])
    need(cutoff<=writer<=stamp(r["finished_at_utc"]),"CARD_CLOCK")
    check_generated_ids(r,c)
    ids={x["event_id"] for x in c["forecasts"]};eligible=set(r["verified_event_ids"])
    need(len(ids)==len(c["forecasts"]) and eligible<=ids,"CARD_EVENT_CENSUS")
    generated={x["event_id"] for x in c["forecasts"] if x.get("forecast_status")=="FORECAST_GENERATED"}
    need(eligible<=generated,"VERIFIED_ROW_NOT_GENERATED")
    if r["stage"]=="cbb":
        need({x["event_id"] for x in r["fixture_dispositions"]}==ids and
             len(r["fixture_dispositions"])==len(ids),"CBB_DISPOSITION_CENSUS")
        v=read(member(root,"verification.json",m))
        need(v["status"]=="PASS" and v["card_sha256"]==r["card_sha256"],"CBB_VERIFIER")
        tol=float(v["simultaneous_dkw_99pct_tolerance"]);need(0<tol<=.02,"VERIFIER_TOLERANCE")
    else:
        v=verify_draws(path,r["date"],r["stage"])
        need(set(v["verified_event_ids"])==eligible,"WINNER_READBACK_CENSUS")
    rows=[]
    for row in c["forecasts"]:
        eid=row["event_id"]
        rec={"event_id":eid,"away":row.get("away_team"),"home":row.get("home_team"),"start":row["start_time_utc"],
             "status":"NO_VERIFIED_PREGAME","reason":row.get("reason"),"winner_draws":None,"paired_scores":None}
        if eid in eligible:
            research_only(row)
            need(writer<stamp(row["start_time_utc"]),"WRITER_AFTER_START")
            rec["status"]="RETAINED_WINNER_EVIDENCE_READBACK"
            if r["stage"]=="cbb":
                h,a,n,*_=samples("cbb",row,r,root,m,c["as_of_utc"])
                rec["paired_scores"]=paired_stats(h,a,"cbb")
                need(n==100000==len(h) and abs(rec["paired_scores"]["home_win_sample"]-row["p_home_win_sim"])<1e-12,"CBB_WINNER_FREQUENCY")
                H,A=h.astype("int64"),a.astype("int64")
                for name,values in (("margin",H-A),("total",H+A)):
                    need(cdf_gap(values,row["distributions"][name])<=tol,"CBB_LAW_DIVERGENCE:"+eid)
                law=row["distributions"]["margin"]
                need(abs(sum(p for x,p in zip(law["support"],law["masses"]) if x>0)-row["p_home_win"])<1e-9,"CBB_WINNER_LAW")
                rec.update(winner_draws=n,home_win=row["p_home_win"],sim_home_win=row["p_home_win_sim"],
                           home_margin=row["home_margin"],total=row["total"],status="RETAINED_PAIRED_SCORE_READBACK")
            else:
                rec["winner_draws"]=c["simulation_count"]
                rec.update(model_winner=row.get("model_winner"),model_p=row.get("model_p"),sim_p=row.get("sim_p"))
                try:
                    h,a,n,*_=samples(r["stage"],row,r,root,m,c["as_of_utc"])
                    rec["paired_scores"]=paired_stats(h,a,r["stage"])
                    need(n==len(h),"JOINT_DRAW_COUNT")
                except (ValueError,KeyError,OSError,TypeError) as e:
                    rec["paired_score_reason"]=str(e)
        rows.append(rec)
    if r["stage"]=="cbb":
        need(sum((x["paired_scores"] or {}).get("count",0) for x in rows)==r["retained_paired_draws_verified"],"CBB_PAIRED_DRAW_CENSUS")
    return rows
def stage_report(root,label,day,run,attempt,sha):
    r,m=receipt(root,label,day,run,attempt,sha)
    s={"receipt_status":r["status"],"reason":r.get("reason"),"receipt_sha256":digest(root/"stage_receipt.json"),
       "manifest_sha256":digest(root/"stage_manifest.json"),"members":len(m),"producer_reported_forecasts":r.get("native_forecast_count"),
       "fixture_rows":[],"source_readiness":"FEATURE_READINESS_UNPROVEN","native_issuance":False}
    if label=="raw-operational":
        s["provider_inventory"]=provider_inventory(root,r,m)
    if r.get("card"):
        s["fixture_rows"]=read_card(root,r,m)
    if r.get("fixture_inventory"):
        p=member(root,r["fixture_inventory"],m);need(digest(p)==r["fixture_inventory_sha256"],"INVENTORY_HASH")
        inv=read(p);need(inv["date"]==day and inv["league"]==label and inv["action_authority"] is False,"INVENTORY_ID")
        need(len({x["event_id"] for x in inv["fixtures"]})==len(inv["fixtures"]),"DUPLICATE_INVENTORY")
        s["provider_fixture_ids"]=[x["event_id"] for x in inv["fixtures"]]
        if not s["fixture_rows"]:
            holds={}
            if r.get("availability_holds"):
                for h in read(member(root,r["availability_holds"],m)):holds[h["event_id"]]=h
            s["fixture_rows"]=[{"event_id":x["event_id"],"home":x["home_team"],"away":x["away_team"],"start":x["start_time_utc"],
                                "status":"NO_VERIFIED_PREGAME","reason":x.get("reason") or holds.get(x["event_id"],{}).get("reason") or r["status"],
                                "winner_draws":None,"paired_scores":None} for x in inv["fixtures"]]
    need(not (r.get("native_forecast_count",0) or 0)>0 or bool(r.get("card")),"REPORTED_FORECAST_WITHOUT_CARD")
    s["winner_draws_readback"]=sum(x["winner_draws"] or 0 for x in s["fixture_rows"])
    s["paired_score_draws_readback"]=sum((x["paired_scores"] or {}).get("count",0) for x in s["fixture_rows"])
    s["winner_rows_readback"]=sum(x["winner_draws"] is not None for x in s["fixture_rows"])
    return s
def build(inputs,day,run,attempt,sha,asof):
    # Unknown/missing stages remain unknown, not zero-game successes.
    stages={}
    for label in STAGES:
        p=inputs/f"evidence-{label}-{day}-{run}-{attempt}"
        try:stages[label]=stage_report(p,label,day,run,attempt,sha)
        except Exception as e:stages[label]={"receipt_status":"MISSING_OR_INVALID_ARTIFACT","reason":type(e).__name__+":"+str(e),
                                            "fixture_rows":[],"winner_rows_readback":None,"paired_score_draws_readback":None}
    provider=stages["raw-operational"].get("provider_inventory",{})
    for league in LEAGUES:
        p=provider.get(league);s=stages[league]
        s["provider_scope"]=p
        if p is not None and s.get("provider_fixture_ids") is not None:
            s["provider_identity_match"]=set(s["provider_fixture_ids"])=={league.upper()+":"+x for x in p["event_ids"]}
        if p and p["earliest_capture_utc"]:
            age=(stamp(asof)-stamp(p["earliest_capture_utc"])).total_seconds()
            s["source_age_seconds"]=age
            s["source_readiness"]="SOURCE_CAPTURE_FRESH_FEATURES_UNPROVEN" if 0<=age<=21600 else "SOURCE_CAPTURE_STALE_OR_FUTURE"
    return {"schema":"sports.daily_research_coverage_readback.v1","date":day,"source_run_id":str(run),"source_run_attempt":str(attempt),
            "source_code_sha":sha,"observed_at_utc":asof,"status":"RESEARCH_EVIDENCE_ONLY_NOT_DELIVERY",
            "full_slate_certified":False,"production_card":False,"registration_eligible":False,"feature_readiness_installed":False,
            "action_authority":False,"market_overlay":False,"official_units":0,"qualification":"NO_PICK","stages":stages,
            "verified_winner_rows":sum(s.get("winner_rows_readback") or 0 for s in stages.values()),
            "verified_paired_score_draws":sum(s.get("paired_score_draws_readback") or 0 for s in stages.values())}
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--inputs",type=Path,required=True);p.add_argument("--date",required=True);p.add_argument("--run-id",required=True)
    p.add_argument("--attempt",required=True);p.add_argument("--producer-sha",required=True);p.add_argument("--output",type=Path,required=True)
    a=p.parse_args();r=build(a.inputs,a.date,a.run_id,a.attempt,a.producer_sha,datetime.now(timezone.utc).isoformat())
    a.output.mkdir(parents=True,exist_ok=False)
    with (a.output/"research-coverage.json").open("x") as f:json.dump(r,f,indent=2,sort_keys=True,allow_nan=False)
    lines=["# Research evidence only — not a production card","",f"Source run {r['source_run_id']} · {r['date']}","",
           "| Stage | Receipt status | Winner rows read back | Paired draws read back |","|---|---|---:|---:|"]
    for k,s in r["stages"].items():
        lines.append("| "+k+" | "+s["receipt_status"]+" | "+str(s.get("winner_rows_readback"))+" | "+str(s.get("paired_score_draws_readback"))+" |")
    lines.extend(["","No release, registration, official units or delivery clearance. Unknown counts remain unknown."])
    (a.output/"research-coverage.md").write_text("\n".join(lines)+"\n")
    print(json.dumps({k:v for k,v in r.items() if k!="stages"}))
if __name__=="__main__":main()
