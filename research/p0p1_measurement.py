"""P0/P1 candidate validation. Pure functions; no dispatch, fitting or release."""
from datetime import datetime, timezone
from math import isfinite
import re
from collections import defaultdict

def need(ok,reason):
    if not ok: raise ValueError(reason)
def time(s):
    x=datetime.fromisoformat(s.replace("Z","+00:00"))
    need(x.tzinfo is not None,"NAIVE_TIME");return x.astimezone(timezone.utc)
def hash_ok(s):return isinstance(s,str) and re.fullmatch("[a-f0-9]{64}",s) is not None

def recovery_intent(day,asof,deadline,next_start,*,missing_verified,active_run,consumed_keys,owner_authorized):
    """Decision receipt only. A watchdog must separately verify artifacts and execute.
    No new timer/dispatch; a late historical run is never made prospective."""
    key="daily-delivery/"+day
    state="HOLD"
    if owner_authorized is True and missing_verified is True and active_run is False and key not in consumed_keys:
        if time(deadline)<=time(asof)<time(next_start):state="ELIGIBLE_INTENT_ONLY"
    return {"incident_key":key,"state":state,"dispatch_performed":False,"action_authority":False}

def archival_candidate(job,proof):
    """A missing legacy artifact cannot be marked complete. Approval/dependencies need independent proof."""
    missing=job["units_total"]-job["units_done"]
    need(missing>0 and job["status"]!="COMPLETE","RECOVERY_ACCOUNTING")
    checks={"owner_decision":hash_ok(proof.get("owner_decision_sha256")),
            "backup_scope":hash_ok(proof.get("backup_search_manifest_sha256")),
            "dependency_isolation":hash_ok(proof.get("dependency_audit_sha256")),
            "negative_controls":hash_ok(proof.get("negative_tests_receipt_sha256"))}
    return {"job_id":job["job_id"],"units_done":job["units_done"],"units_total":job["units_total"],
            "missing_units":missing,"original_deadline":job["deadline_utc"],"original_status":job["status"],
            "candidate_status":"PROOF_REVIEW_REQUIRED" if all(checks.values()) else "BLOCKED_EXTERNAL_EVIDENCE",
            "checks":checks,"health_override":False,"terminal_closure":False}

def paired_contract(candidate,verified_digests):
    """Structural candidate only, requiring upstream verified immutable receipts.
    Historical spreadsheets and rounded displayed directions do not qualify."""
    need(candidate["league"]=="CBB" and candidate["event_id"].startswith("CBB:"),"EVENT_SCOPE")
    need(candidate["home_id"]!=candidate["away_id"],"TEAM_IDENTITY")
    start=time(candidate["start"]);cut=time(candidate["cutoff"])
    q=candidate["quote"];n=candidate["native"];p=candidate["pace"]
    need(cut<start and time(q["observed"])<=time(q["retrieved"])<=cut,"QUOTE_CLOCK")
    need(q["quote_time_verified"] is True and q["settlement"]=="FULL_GAME_INCLUDING_OVERTIME","QUOTE_SCOPE")
    need(type(q["home_line"]) in (int,float) and isfinite(q["home_line"]) and
         q["home_line"]==-q["away_line"] and float(2*q["home_line"]).is_integer(),"QUOTE_SIGN")
    need(q["event_id"]==candidate["event_id"] and q["home_id"]==candidate["home_id"] and q["away_id"]==candidate["away_id"],"QUOTE_IDENTITY")
    need(q["home_line"]!=0,"PICKEM_CONTROL_UNDEFINED")
    for r in (q,n,p):
        d=r["receipt_sha256"];need(hash_ok(d) and d in verified_digests,"UNVERIFIED_RECEIPT")
    for r in (n,p):
        need(r["event_id"]==candidate["event_id"] and r["home_id"]==candidate["home_id"] and r["away_id"]==candidate["away_id"],"PARENT_EVENT_ID")
        need(r["quote_sha256"]==q["receipt_sha256"] and time(r["cutoff"])<=time(r["writer"])<=cut,"PARENT_QUOTE_OR_CLOCK")
        need(hash_ok(r["fit_sha256"]) and type(r["home_margin"]) in (int,float) and isfinite(r["home_margin"]),"PARENT_FIT")
    need(n["fit_sha256"]!=p["fit_sha256"] or n["model_id"]!=p["model_id"],"DISTINCT_ARM_ID")
    def direction(r):
        x=r["home_margin"]+q["home_line"];return int(x>0)-int(x<0)
    return {"event_id":candidate["event_id"],"date":candidate["date"],"home_line":q["home_line"],
            "native_side":direction(n),"pace_side":direction(p),"designated_home_side":1,
            "underdog_side":1 if q["home_line"]>0 else -1,"neutral":candidate["neutral"],
            "status":"STRUCTURALLY_VERIFIED_CANDIDATE_NOT_ENROLLED","official_units":0}

def paired_metrics(rows):
    """Compare already frozen directions on the same line; no selections or reweighting."""
    seen=set();counts=defaultdict(lambda:{"n":0,"native":0,"pace":0,"home":0,"underdog":0})
    for r in rows:
        need(r["event_id"] not in seen,"DUPLICATE_EVENT");seen.add(r["event_id"])
        need(r["native_side"] in (-1,0,1) and r["pace_side"] in (-1,0,1),"DIRECTION_DOMAIN")
        # Exclude unresolved rows from every group before assigning a cover side.
        margin, line = r.get("actual_home_margin"), r.get("home_line")
        if not all(type(x) in (int, float) and isfinite(x) for x in (margin, line)):
            continue
        v = margin + line
        if not isfinite(v) or v == 0 or not r["native_side"] or not r["pace_side"]:
            continue
        actual=1 if v>0 else -1
        keys=["all","disagree" if r["native_side"]!=r["pace_side"] else "agree","neutral" if r["neutral"] else "non_neutral","day:"+r["date"]]
        for k in keys:
            x=counts[k];x["n"]+=1;x["native"]+=r["native_side"]==actual;x["pace"]+=r["pace_side"]==actual
            x["home"]+=actual==1;x["underdog"]+=actual==r["underdog_side"]
    return dict(counts)

def scoring_opportunity_accounting(possessions,turnovers,inclusive_oreb,points):
    for x in (possessions,turnovers,inclusive_oreb,points):
        need(type(x) in (int,float) and isfinite(x) and x>=0,"ACCOUNTING_DOMAIN")
    need(turnovers<=possessions,"TURNOVER_DENOMINATOR")
    opportunities=possessions-turnovers+inclusive_oreb;need(opportunities>0,"NO_OPPORTUNITIES")
    return {"opportunities":opportunities,"points_per_opportunity":points/opportunities,
            "denominator":"POSSESSIONS_MINUS_TURNOVERS_PLUS_INCLUSIVE_OREB","prediction":False}

def incremental_feature_contract(features,cutoff):
    """Forbid reapplying raw Four Factors as multipliers to a fitted ORtg prediction."""
    need(features["method"] in ("JOINT_FITTED_FEATURES","OUT_OF_SAMPLE_INCREMENTAL_RESIDUAL"),"DOUBLE_COUNTING_UNVALIDATED")
    need(features["denominator"]=="COMMON_POSSESSION_AND_OPPORTUNITY_ACCOUNTING","DENOMINATOR_MISMATCH")
    for r in features["inputs"]:
        need(hash_ok(r["source_sha256"]) and time(r["available_at"])<=time(r["retrieved_at"])<=time(cutoff),"FEATURE_CLOCK")
    return "SPECIFICATION_ONLY_NO_FIT"

def rotation_branch(league,n_ot,minutes,out_ids):
    need(league in {"nba","wnba","cbb"} and type(n_ot) is int and n_ot>=0,"ROTATION_SCOPE")
    duration=(48 if league=="nba" else 40)+5*n_ot
    need(all(type(x) in (int,float) and isfinite(x) and 0<=x<=duration for x in minutes.values()),"INDIVIDUAL_MINUTE_BUDGET")
    need(all(minutes.get(p,0)==0 for p in out_ids),"OUT_PLAYER_MINUTES")
    need(abs(sum(minutes.values())-5*duration)<1e-8,"TEAM_MINUTE_BUDGET")
    return {"team_minutes":5*duration,"overtime_periods":n_ot,"status":"CONSERVATION_ONLY"}
