"""Separate current research display lane; never a qualified native or registration card."""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
import hashlib
import json
import math
import os
import subprocess

import numpy as np
from models.current import baseline, common
from models.current.linear import predict
from models.common import discrete_research as D
from scripts import daily_card_workflow as daily
from scripts.daily_fixture_coverage import fixture_disposition
from pipelines.cards import forecast_review as review
from scripts.availability_preview_gate import gate_reason, require_verified_source

PREVIEW_IDS={l:f"{l}.availability_fallback.team_history.preview.v1.research" for l in ("nba","nhl")}

@contextmanager
def package_environment(path):
    key="SPORTS_RESEARCH_PACKAGE_DIR"
    old=os.environ.get(key)
    os.environ[key]=str(path.resolve())
    try: yield
    finally:
        if old is None: os.environ.pop(key,None)
        else: os.environ[key]=old

def admission(fixture,event,hold,cutoff):
    if fixture["reason"]:
        return fixture["reason"]
    if daily.instant(fixture["start_time_utc"])<=cutoff:
        return "POST_START"
    if event is None:
        return "NATIVE_PACKAGE_EVENT_MISSING"
    if any(str(event.get(k))!=str(fixture.get(k)) for k in ("event_id","home_id","away_id","home_team","away_team")) or daily.instant(event["start_time_utc"])!=daily.instant(fixture["start_time_utc"]):
        return "NATIVE_PACKAGE_EVENT_IDENTITY"
    if hold is None:
        raise ValueError(gate_reason(None, cutoff))
    if any(str(hold.get(k))!=str(fixture.get(k)) for k in ("event_id","home_team","away_team")) or daily.instant(hold["start_time_utc"])!=daily.instant(fixture["start_time_utc"]):
        return "AVAILABILITY_HOLD_IDENTITY"
    refusal = gate_reason(hold, cutoff)
    if refusal is not None:
        raise ValueError(refusal)
    return None

def quantiles(x,p):
    c=np.cumsum(p)
    return {str(q):int(x[min(len(x)-1,int(np.searchsorted(c,q)))]) for q in (.05,.1,.25,.5,.75,.9,.95)}

def numerical_preview(league,event,package,cutoff,out):
    draw_count=daily.draws_per_event(league)
    pkg,ph=package
    common.current(pkg,cutoff)
    if pkg["model_id"]!=baseline.IDS[league]:
        raise ValueError("FALLBACK_PARENT_ID")
    x=baseline.feature(pkg["team_state"],event,pkg["prior"])
    fit=pkg["fitted_model"]
    v=[x[k] for k in baseline.FEATURES]
    p=float(baseline.probabilities(fit,v,league)[1])
    m=float(predict(fit["margin"],v))
    t=float(predict(fit["total"],v))
    if not all(map(math.isfinite,(p,m,t))) or not 0<=p<=1:
        raise ValueError("FALLBACK_NUMERIC_DOMAIN")
    mid=PREVIEW_IDS[league]
    identity=D.digest(dict(model_id=mid,fit=pkg["model_sha256"],event=event,features=x,cutoff=cutoff,n=draw_count))
    rng=np.random.Generator(np.random.PCG64(int(identity[:16],16)))
    draws=rng.binomial(1,p,draw_count).astype("u1")
    out.mkdir(parents=True,exist_ok=False)
    np.save(out/"winner_draws.npy",draws,allow_pickle=False)
    winner=dict(model_id=mid,parent_model_id=pkg["model_id"],model_state_sha256=pkg["model_sha256"],input_sha256=D.digest(x),
                home_probability=p,away_probability=1-p,simulation_home_probability=float(draws.mean()),draw_count=draw_count,
                draw_sha256=daily.digest(out/"winner_draws.npy"),seed=int(identity[:16],16),model_home_margin=m,model_total=t,
                features=x,package_sha256=ph)
    row={**event,"model_id":pkg["model_id"],"model_state_config_hash":pkg["model_sha256"]}
    laws={}; failures={}
    try:
        manifest=json.loads((review.FITS/"manifest.json").read_bytes())
        products=review.fitted_products(league,row,{"as_of_utc":cutoff},package,manifest)
    except Exception as e:
        products={}
        failures["margin_total"]=type(e).__name__+":"+str(e)
    for product,law in products.items():
        try:
            support,masses=D.validate(law)
            sampled,sim=D.simulate(law,draws=draw_count)
            np.save(out/(product+"_draws.npy"),sampled,allow_pickle=False)
            path=out/(product+"_law.json")
            daily.write(path,law)
            laws[product]=dict(model_id=law["model_id"],settlement=law["settlement"],
                   mean=float(support@masses),quantiles=quantiles(support,masses),
                   distribution_sha256=law["distribution_sha256"],law_file_sha256=daily.digest(path),
                   draw_file_sha256=daily.digest(out/(product+"_draws.npy")),simulation=sim,
                   support=law["support"],masses=law["masses"],
                   reference_ladder=review.reference_ladder(law))
        except Exception as e:
            failures[product]=type(e).__name__+":"+str(e)
    daily.write(out/"manifest.json",daily.manifest(out))
    daily.verify_manifest(out)
    return winner,laws,failures

def verify_numeric_row(row,root,league):
    if row["state"]!="AVAILABILITY_FALLBACK":
        if "winner" in row or "laws" in row: raise ValueError("HELD_NUMERICAL_ROW")
        return
    if row["action_authority"] or row["registration_eligible"] or row["primary_eligible"]:
        raise ValueError("FALLBACK_AUTHORITY")
    if not daily.instant(row["input_cutoff_utc"])<=daily.instant(row["issued_utc"])<daily.instant(row["start_time_utc"]):
        raise ValueError("FALLBACK_WRITER_CLOCK")
    path=root/"draws"/row["event_id"].replace(":","_")
    daily.verify_manifest(path)
    draw_count=daily.draws_per_event(league)
    w=row["winner"]
    if league=="nba" and (w.get("draw_count")!=draw_count or w.get("model_id")!=PREVIEW_IDS[league]):
        raise ValueError("FALLBACK_WINNER_DRAW_IDENTITY")
    arr=np.load(path/"winner_draws.npy",allow_pickle=False)
    if arr.shape!=(draw_count,) or not np.isin(arr,[0,1]).all() or daily.digest(path/"winner_draws.npy")!=w["draw_sha256"] or abs(float(arr.mean())-w["simulation_home_probability"])>1e-12:
        raise ValueError("FALLBACK_WINNER_DRAW_READBACK")
    for product,rec in row["laws"].items():
        if league=="nba" and rec["simulation"].get("count")!=draw_count:
            raise ValueError("FALLBACK_PMF_DRAW_COUNT")
        law=daily.read(path/(product+"_law.json"))
        support,masses=D.validate(law)
        arr=np.load(path/(product+"_draws.npy"),allow_pickle=False)
        if law["distribution_sha256"]!=rec["distribution_sha256"] or daily.digest(path/(product+"_law.json"))!=rec["law_file_sha256"] or arr.shape!=(draw_count,) or not np.isin(arr,support).all() or daily.digest(path/(product+"_draws.npy"))!=rec["draw_file_sha256"] or hashlib.sha256(arr.astype("<i8").tobytes()).hexdigest()!=rec["simulation"]["draw_sha256"]:
            raise ValueError("FALLBACK_PMF_DRAW_READBACK")

def write_fallback(league,day,packages,current,captured,holds,out):
    if league not in PREVIEW_IDS: raise ValueError("FALLBACK_LEAGUE")
    out=Path(out);out.mkdir(parents=True,exist_ok=False)
    reports=daily.read(current/"report.json")["sources"]
    cutoff=daily.now()
    stamp=cutoff.isoformat()
    rows=[]
    with package_environment(packages):
        package=common.load(league)
        pkg,_=package
        common.current(pkg,stamp)
        if day not in pkg["covered_dates"]: raise ValueError("FALLBACK_DATE_NOT_ACQUIRED")
        emap={e["event_id"]:e for e in pkg["events"] if e["slate_date"]==day}
        hmap={h["event_id"]:h for h in holds}
        if len(hmap)!=len(holds): raise ValueError("DUPLICATE_AVAILABILITY_HOLD")
        inventory=[fixture_disposition(league,rec,day,cutoff,root=current,sources=reports) for rec in captured.values()]
        inventory=sorted((r for r in inventory if r),key=lambda r:(r["start_time_utc"],r["event_id"]))
        ids={r["event_id"] for r in inventory}
        if len(ids)!=len(inventory) or set(emap)-ids or set(hmap)-ids: raise ValueError("FALLBACK_CENSUS")
        for f in inventory:
            event=emap.get(f["event_id"]);hold=hmap.get(f["event_id"])
            row={**f,"state":"UNAVAILABLE","qualification":"NO_PICK","action_authority":False,"primary_eligible":False,"registration_eligible":False}
            reason=admission(f,event,hold,cutoff)
            if reason:
                row["reason"]=reason
            else:
                row["primary_hold"]=hold["reason"]
                row["availability_source_hold"]=hold.get("source_hold")
                try:
                    # This arm uses NO player/goalie adjustments. It is not a
                    # probabilistic starter model and does not claim widened/calibrated intervals.
                    if daily.now()>=daily.instant(event["start_time_utc"]):raise ValueError("POST_START")
                    # Reuse the primary both-team receipt, report-TTL and capture-TTL
                    # verifier. Missing/stale evidence cannot reach a numerical preview.
                    require_verified_source(league,event,hold,cutoff,out.parent/"availability")
                    folder=out/"draws"/f["event_id"].replace(":","_")
                    winner,laws,failures=numerical_preview(league,event,package,stamp,folder)
                    issued=daily.now()
                    if issued>=daily.instant(event["start_time_utc"]):raise ValueError("POST_START_DURING_INFERENCE")
                    quotes=review.scoreboard_context(league,captured,[event])["events"].get(f["event_id"],[])
                    contracts=[]
                    for q in quotes:
                        if daily.instant(q["retrieved"])>cutoff:continue
                        if q["product"]=="moneyline":
                            p=winner["home_probability"] if q["side"]=="HOME" else winner["away_probability"]
                            probs={"win":p,"push":0.,"loss":1-p}
                        elif q["product"] in laws:
                            law=daily.read(folder/(q["product"]+"_law.json"))
                            probs=review.score_contract(law,q)
                        else:continue
                        contracts.append({"quote":q,"probabilities":probs,"quote_time_status":"QUOTE_TIME_UNVERIFIED","qualification":"NO_PICK"})
                    row.update(state="AVAILABILITY_FALLBACK",reason=None,flags=["NO_PLAYER_AVAILABILITY_FEATURES","NOT_GOALIE_CONDITIONED","NO_JOINT_SCORE_LAW","NO_PRIMARY_OR_REGISTRATION_AUTHORITY"],input_cutoff_utc=stamp,issued_utc=issued.isoformat(),winner=winner,laws=laws,law_failures=failures,contracts=contracts)
                    verify_numeric_row(row,out,league)
                except Exception as exc:
                    for k in ("winner","laws","contracts","issued_utc","input_cutoff_utc"):row.pop(k,None)
                    row.update(state="UNAVAILABLE",reason=type(exc).__name__+":"+str(exc))
            rows.append(row)
    # Publication clock is separate from per-event issuance; no row published after start.
    final=daily.now()
    for row in rows:
        if row["state"]=="AVAILABILITY_FALLBACK" and final>=daily.instant(row["start_time_utc"]):
            for k in ("winner","laws","contracts","issued_utc","input_cutoff_utc"):row.pop(k,None)
            row.update(state="UNAVAILABLE",reason="POST_START_BEFORE_PREVIEW_PUBLICATION")
    counts=Counter(r["state"] for r in rows)
    result=dict(schema="sports.pregame_coverage_preview.v1",league=league.upper(),date=day,generated_at_utc=final.isoformat(),input_cutoff_utc=stamp,
                observed_fixtures=len(rows),forecast_count=counts["AVAILABILITY_FALLBACK"],primary_forecast_count=0,registered_count=0,market_input=False,
                action_authority=False,official_units=0,canonical_registration=False,qualification="NO_PICK",scope="CAPTURED_PROVIDER_CENSUS",
                product_counts={p:sum(r["state"]=="AVAILABILITY_FALLBACK" and p in r.get("laws",{}) for r in rows) for p in ("margin","total")},rows=rows)
    daily.write(out/"preview.json",result)
    lines=[f"# {day} {league.upper()} pregame research coverage preview","", "Availability-free baseline; not a starter-probability model. No registered forecasts or wagering authority.","","| Matchup | State | Model favorite | Margin point | Total point | Retained laws |","|---|---|---|---:|---:|---|"]
    for r in rows:
        w=r.get("winner")
        name=(r["home_team"] if w["home_probability"]>=.5 else r["away_team"])+" "+f"{max(w['home_probability'],w['away_probability']):.1%}" if w else "—"
        margin=f"{w['model_home_margin']:.2f}" if w else "—";total=f"{w['model_total']:.2f}" if w else "—"
        lines.append(f"| {r['away_team']} @ {r['home_team']} | {r['state'] if w else r.get('reason')} | {name} | {margin} | {total} | {', '.join(r.get('laws',{})) or '—'} |")
    (out/"preview.md").write_text("\n".join(lines)+"\n")
    return result

def capture_preview(league,day,root):
    from scripts.recovery_capture import capture
    from scripts.nhl_history_applicability import receipt,SCOPE_SHA256
    from urllib.parse import urlparse
    root.mkdir(parents=True,exist_ok=False)
    recs=[];events={}
    for offset in (-1,0,1):
        d=date.fromisoformat(day)+timedelta(days=offset)
        url=f"{daily.SCHEDULE_BASE}{daily.ROUTES[league]}/scoreboard?dates={d:%Y%m%d}&limit=1000"
        rec,body=capture(root,(league,"schedule",url,2))
        checked=receipt(root,rec,daily.now())
        if rec["url"]!=url or rec["final_url"]!=url or body!=checked or not isinstance(body.get("events"),list) or len(body["events"])>=1000 or body.get("error") or body.get("errors"):
            raise ValueError("PREVIEW_SCHEDULE_CAPTURE")
        recs.append(rec)
        ids=set()
        for e in body["events"]:
            eid=str(e["id"])
            if eid in ids or eid in events and events[eid]["event"]!=e:
                raise ValueError("PREVIEW_DUPLICATE_OR_CONFLICT")
            ids.add(eid)
            events[eid]={"event":e,"source_sha256":rec["raw_sha256"],"retrieved_at_utc":rec["retrieved_at_utc"]}
    report=dict(date=daily.now().astimezone(daily.PACIFIC).date().isoformat(),target_preview_date=day,timezone=daily.PACIFIC.key,covered_dates=[day],sources=recs,
                pending_requests=0,source_capture_only=True,action_authority=False)
    if league=="nhl":report["season_scope_sha256"]=SCOPE_SHA256
    daily.write(root/"report.json",report);daily.write(root/"events.json",{league:events})
    daily.write(root/"manifest.json",daily.manifest(root));daily.verify_manifest(root)
    return events

def pilot(league,day,root,checkout=None):
    root=Path(root).resolve();root.mkdir(parents=True,exist_ok=False)
    start=daily.now()
    if date.fromisoformat(day) not in (start.astimezone(daily.PACIFIC).date(),start.astimezone(daily.PACIFIC).date()+timedelta(days=1)):
        raise ValueError("LIVE_OR_NEXT_PACIFIC_SLATE_ONLY")
    if os.environ.get("GITHUB_ACTIONS")!="true":
        raise ValueError("HOSTED_ONLY")
    if league=="cbb":
        out=root/"native-preview";out.mkdir()
        result=daily.cbb(day,Path(checkout).resolve(),out)
        return {"status":result["status"],"league":"CBB","date":day,"native_verified_forecasts":result["native_forecast_count"],"observed_fixtures":result["native_scheduled"],"retained_paired_draws_verified":result["retained_paired_draws_verified"],"fixture_dispositions":result["fixture_dispositions"],"card":"native-preview/native/card.json","card_sha256":result["card_sha256"],"action_authority":False,"official_units":0,"canonical_registration":False}
    current=root/"current";captured=capture_preview(league,day,current)
    history=root/"history";packages=root/"packages"
    if league=="nhl":
        daily.capture_nhl_history(history);extra=["--season-scope",daily.SCOPE]
    else:
        daily.run("capture_team_histories","--league","nba","--nba-current-bundle",current,"--output",history)
        extra=["--nba-acquisition-scope",history/"nba_acquisition_scope.json"]
    daily.verify_manifest(history)
    # Preview uses explicit source-bound covered date and per-row schedule/clock
    # checks. Do not pass live-day-only fixture_date or alter the native date gate.
    daily.run("prepare_initial_baselines","--league",league,"--history",history,"--current",current,"--output",packages,*extra)
    availability=root/"availability"
    daily.run("capture_availability_reports","--package",packages/league/"package.json","--date",day,"--output",availability,allowed=(0,1))
    from scripts.capture_availability_reports import preflight_holds
    pkg=daily.read(packages/league/"package.json")
    bundle=daily.read(availability/"bundle.json")
    # Separate coverage experiment, not evaluation or enrollment of an availability fit.
    holds=preflight_holds(bundle,pkg["events"],day,league,fit_enrolled=False)
    daily.write(root/"availability-holds.json",holds)
    result=write_fallback(league,day,packages,current,captured,holds,root/"fallback-preview")
    return {k:v for k,v in result.items() if k!="rows"}|{"status":"PREVIEW_WRITTEN","preview":"fallback-preview/preview.json","preview_sha256":daily.digest(root/"fallback-preview/preview.json"),"fixture_dispositions":[{"event_id":r["event_id"],"state":r["state"],"reason":r.get("reason")} for r in result["rows"]]}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--league",choices=("cbb","nba","nhl"),required=True)
    p.add_argument("--date",required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--checkout",type=Path)
    args=p.parse_args()
    try:
        result=pilot(args.league,args.date,args.output,args.checkout)
        daily.write(args.output/"pilot.json",result)
        print("PREVIEW_RESULT "+json.dumps(result,sort_keys=True),flush=True)
    except Exception as e:
        args.output.mkdir(parents=True,exist_ok=True)
        daily.write(args.output/"failure.json",{"status":"PREVIEW_FAILED","league":args.league,"date":args.date,"reason":type(e).__name__+":"+str(e),"action_authority":False})
        raise

if __name__=="__main__":
    main()
