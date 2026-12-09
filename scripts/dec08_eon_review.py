"""Hosted, noncanonical review of the immutable December 8 reconstruction."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
import argparse, csv, hashlib, html, json, math, statistics
from zipfile import ZipFile
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor
from scripts.recovery_capture import capture, ROUTES, save_json
from scripts.nhl_history_applicability import receipt
from scripts import daily_card_workflow as daily

PT=ZoneInfo("America/Los_Angeles")
SLATE="2026-12-08"
REPORT_SHA="e73fb79b8a5e360fb07aebb4612de7ea40b35e0bdc1bc29e90f88e1816acc6a5"
REG_SHA="cf210e13cd0d12247ce22dfd87afb148b0de4aaf758d0dd934bc0105cbd7eb8e"
LEAGUES=("cbb","nba","nhl")
ROUTES=dict(ROUTES,cbb="basketball/mens-college-basketball")
def stamp(s):
    t=datetime.fromisoformat(s.replace("Z","+00:00"))
    if t.utcoffset() is None: raise ValueError("CLOCK_OFFSET_REQUIRED")
    return t.astimezone(timezone.utc)
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def require(ok,msg):
    if not ok: raise ValueError(msg)
def avg(vals): return statistics.mean(vals) if vals else None
def implied(o):
    require(type(o) is int and abs(o)>=100,"PRICE_INVALID")
    return 100/(o+100) if o>0 else -o/(100-o)
def outcome(diff): return "W" if diff>0 else "L" if diff<0 else "P"
def record(outcomes):
    c=Counter(outcomes)
    return {"W":c["W"],"L":c["L"],"P":c["P"],"TIE":c["TIE"],"n":len(outcomes)}
def point_summary(rows,key,actual):
    errs=[r[key]-r[actual] for r in rows]
    return dict(n=len(errs),mae=avg([abs(x) for x in errs]),signed_error=avg(errs),rmse=math.sqrt(avg([x*x for x in errs])) if errs else None)
def acquire(day,leagues,root):
    d=date.fromisoformat(day); specs=[]
    for l in leagues:
        for delta in (-1,0,1):
            s=(d+timedelta(days=delta)).strftime("%Y%m%d")
            url=f"https://site.api.espn.com/apis/site/v2/sports/{ROUTES[l]}/scoreboard?dates={s}&limit=1000"
            if l=="cbb":url+="&groups=50"
            specs.append((l,"schedule",url,2))
    with ThreadPoolExecutor(max_workers=6) as ex: fetched=list(ex.map(lambda s:capture(root,s),specs))
    records=[]; ev=defaultdict(list)
    for (rec,body),(l,_,url,_) in zip(fetched,specs):
        records.append(rec)
        try:
            if rec["status"]!="CAPTURED" or rec.get("url")!=url or rec.get("final_url")!=url:raise ValueError("SOURCE_CAPTURE")
            checked=receipt(root,rec,datetime.now(timezone.utc))
            require(checked==body and isinstance(body.get("events"),list) and len(body["events"])<1000 and not body.get("errors") and not body.get("error"),"SOURCE_CENSUS")
            seen=set()
            for e in body["events"]:
                if stamp(e["date"]).astimezone(PT).date().isoformat()!=day:continue
                eid=l.upper()+":"+str(e["id"]);require(eid not in seen,"DUPLICATE_EVENT");seen.add(eid)
                ev[eid].append((e,rec))
        except Exception as e:
            rec["review_failure"]=type(e).__name__+":"+str(e)
    save_json(root/"source-receipts.json",records)
    return ev,records
def provider_final(r,copies):
    if not copies:return None,"FINAL_SOURCE_MISSING"
    observations=[]; pending=[]
    for e,s in copies:
        try:
            require(len(e["competitions"])==1,"COMPETITION_COUNT")
            c=e["competitions"][0]
            require(str(c["id"])==r["event_id"].split(":")[1] and stamp(c["date"])==stamp(e["date"])==stamp(r["start_time_utc"]),"EVENT_OR_TIP_MISMATCH")
            sides={x["homeAway"]:x for x in c["competitors"]}
            require(len(c["competitors"])==2 and set(sides)=={"home","away"},"SIDE_IDENTITY")
            require(all(sides[k]["team"]["displayName"]==r[k+"_team"] for k in ("home","away")),"TEAM_NAME_MISMATCH")
            require(str(sides["home"]["team"]["id"])!=str(sides["away"]["team"]["id"]),"SELF_MATCH")
            status=c["status"]["type"]
            if status.get("completed") is not True or status.get("state")!="post" or status.get("name")!="STATUS_FINAL":
                pending.append(status.get("name"));continue
            scores=[]
            for k in ("home","away"):
                x=sides[k]["score"];x=x["value"] if isinstance(x,dict) else x
                v=float(x);require(math.isfinite(v) and v>=0 and v==int(v),"SCORE_INVALID");scores.append(int(v))
            require(scores[0]!=scores[1],"UNSUPPORTED_FINAL_TIE")
            observations.append((tuple(scores),s["raw_sha256"],s["retrieved_at_utc"],status.get("detail")))
        except Exception as e:return None,"FINAL_IDENTITY_REFUSED:"+str(e)
    if not observations:return None,"NOT_FINAL:"+",".join(sorted(set(map(str,pending))))
    if len({x[0] for x in observations})!=1 or pending:return None,"CONFLICTING_PROVIDER_FINAL_STATUS"
    h,a=observations[0][0]
    return dict(home_score=h,away_score=a,source_hashes=sorted({x[1] for x in observations}),observed_at=max(x[2] for x in observations),provider_details=observations[0][3],source_status="ESPN_EXACT_EVENT_FINAL",independent_final_crosscheck=False),None
def probability(r):
    p=float(r["home_win_probability"]);s=float(r["sim_home_win_probability"])
    require(0<=p<=1 and 0<=s<=1,"WIN_PROBABILITY")
    return p,s
def compare_contract(r,product):
    cs=[q for q in r["contracts"] if q["product"]==product]
    if not cs:return None
    sides=("OVER","UNDER") if product=="total" else ("HOME","AWAY")
    require(len(cs)==2 and {q["side"] for q in cs}==set(sides) and len({q["provider"] for q in cs})==1 and all(q["observed"] is None for q in cs),"PAIR_IDENTITY_OR_CLOCK")
    a,b=[next(q for q in cs if q["side"]==side) for side in sides]
    if product=="margin":require(a["line"]==-b["line"],"SPREAD_PAIR")
    elif product=="total":require(a["line"]==b["line"],"TOTAL_PAIR")
    else:require(a["line"] is None and b["line"] is None,"ML_PAIR")
    for q in (a,b):
        p=q["probabilities"]; counts=q["simulation_counts"]
        require(all(math.isfinite(p[k]) and 0<=p[k]<=1 for k in ("win","push","loss")) and abs(sum(p[k] for k in ("win","push","loss"))-1)<1e-8 and sum(counts.values())==r["draw_count"],"MASS_OR_DRAW_COUNT")
    pa,pb=a["probabilities"],b["probabilities"]
    require(abs(pa["win"]-pb["loss"])<1e-8 and abs(pb["win"]-pa["loss"])<1e-8 and abs(pa["push"]-pb["push"])<1e-8,"COMPLEMENT")
    actual=r["actual_margin"] if product=="moneyline" else r["actual_margin"]+a["line"] if product=="margin" else r["actual_total"]-a["line"]
    y=outcome(actual); selected=a if pa["win"]>pb["win"] else b if pb["win"]>pa["win"] else None
    sc=a if a["simulation_counts"]["win"]>b["simulation_counts"]["win"] else b if b["simulation_counts"]["win"]>a["simulation_counts"]["win"] else None
    def settle(q):
        return "TIE" if q is None else "P" if y=="P" else "W" if (q["side"]==sides[0])==(y=="W") else "L"
    qa,qb=implied(a["american_odds"]),implied(b["american_odds"])
    market=qa/(qa+qb);p=pa["win"]/(pa["win"]+pa["loss"]) if pa["win"]+pa["loss"]>0 else None
    sim=a["simulation_counts"]["win"]/(a["simulation_counts"]["win"]+a["simulation_counts"]["loss"]) if a["simulation_counts"]["win"]+a["simulation_counts"]["loss"]>0 else None
    return dict(product=product,book=a["provider"],line=a["line"],side=selected["side"] if selected else None,selection_line=selected["line"] if selected else None,
                selected_probability=selected["probabilities"]["win"] if selected else None,model_outcome=settle(selected),simulation_side=sc["side"] if sc else None,simulation_outcome=settle(sc),
                home_or_over_outcome=y,home_or_over_p=p,simulation_p=sim,market_p=market,
                market_outcome=settle(a if market>.5 else b if market<.5 else None),
                quote_time_status="QUOTE_TIME_UNVERIFIED",settlement_scope="MATHEMATICAL_ARCHIVED_LINE_ONLY_OPERATOR_TERMS_UNVERIFIED",
                model_brier=(p-(y=="W"))**2 if y!="P" and p is not None else None,
                simulation_brier=(sim-(y=="W"))**2 if y!="P" and sim is not None else None,
                market_brier=(market-(y=="W"))**2 if y!="P" else None)
def summary(rows,allrows):
    eligible=[r for r in rows if r["status"]=="RETROSPECTIVE" and r.get("final")]
    x=dict(observed=len(rows),modeled=sum(r["status"]=="RETROSPECTIVE" for r in rows),final_modeled=len(eligible),unresolved_modeled=sum(r["status"]=="RETROSPECTIVE" and not r.get("final") for r in rows),
        model_winner=record([r["winner_result"] for r in eligible]),simulation_winner=record([r["sim_winner_result"] for r in eligible]),
        winner_brier=avg([r["winner_brier"] for r in eligible]),simulation_brier=avg([r["simulation_brier"] for r in eligible]),
        winner_log_loss=avg([r["winner_log_loss"] for r in eligible if r["winner_log_loss"] is not None]),
        zero_probability_observations=sum(r["winner_log_loss"] is None for r in eligible),
        margin=point_summary(eligible,"projected_home_margin","actual_margin"),total=point_summary(eligible,"projected_total","actual_total"),
        margin_law_mean=point_summary(eligible,"margin_law_mean","actual_margin"),total_law_mean=point_summary(eligible,"total_law_mean","actual_total"),
        margin_90pct_in_range=sum(r["margin_in_range"] for r in eligible),total_90pct_in_range=sum(r["total_in_range"] for r in eligible),
        winner_score_disagreement=sum(r["winner_score_disagreement"] for r in eligible),markets={})
    if x["zero_probability_observations"]:x["winner_log_loss"]=None
    for product in ("moneyline","margin","total"):
        cs=[c for r in eligible for c in r["scored_contracts"] if c["product"]==product]
        decisive=[c for c in cs if c["model_brier"] is not None]
        x["markets"][product]=dict(available_pairs=sum(sum(q["product"]==product for q in r["contracts"])==2 for r in rows),scored_pairs=len(cs),model=record([c["model_outcome"] for c in cs]),simulation=record([c["simulation_outcome"] for c in cs]),market=record([c["market_outcome"] for c in cs]),decisive_n=len(decisive),model_brier=avg([c["model_brier"] for c in decisive]),market_brier=avg([c["market_brier"] for c in decisive]),delta_brier=avg([c["model_brier"]-c["market_brier"] for c in decisive]),clock="UNTIMED_DESCRIPTIVE_ONLY")
    bands=[]
    for lo,hi in ((.5,.6),(.6,.7),(.7,.8),(.8,.9),(.9,1.00001)):
        b=[r for r in eligible if lo<=max(r["home_win_probability"],1-r["home_win_probability"])<hi]
        bands.append(dict(band=f"{lo:.0%}-{min(hi,1):.0%}",n=len(b),wins=sum(r["winner_result"]=="W" for r in b),mean_p=avg([max(r["home_win_probability"],1-r["home_win_probability"]) for r in b])))
    x["winner_bands"]=bands
    return x
def run(args):
    require(sha(args.source)==REPORT_SHA and sha(args.registration)==REG_SHA,"ARCHIVE_SHA")
    with ZipFile(args.source) as z: original=json.loads(z.read("card.json")); verification=json.loads(z.read("verification.json"))
    with ZipFile(args.registration) as z:
        reg=json.loads(z.read("persistence.json")); manifest=json.loads(z.read("manifest.json"))
        for n,h in manifest.items():require(hashlib.sha256(z.read(n)).hexdigest()==h,"REGISTRATION_MEMBER_SHA")
    require(original["slate_date"]==SLATE and original["original_native_forecasts"]==0 and original["original_registered_picks"]==0 and reg["registered_event_models"]==0 and reg["verified_priced_contracts"]=={},"SCHEDULED_ZERO_IDENTITY")
    require(len(original["fixtures"])==68 and len({r["event_id"] for r in original["fixtures"]})==68,"COHORT_IDENTITY")
    require(sum(r["status"]=="RETROSPECTIVE" for r in original["fixtures"])==55,"RECONSTRUCTION_CENSUS")
    args.output.mkdir(parents=True,exist_ok=False)
    ev,receipts=acquire(SLATE,LEAGUES,args.output/"sources")
    rows=[]
    for orig in original["fixtures"]:
        r=dict(orig)
        final,reason=provider_final(r,ev.get(r["event_id"],[]))
        r.update(final=final,final_hold=reason,qualification="RETROSPECTIVE_ONLY" if r["status"]=="RETROSPECTIVE" else "OUTSIDE_SCOPE",scored_contracts=[])
        if r["status"]=="RETROSPECTIVE":
            require(stamp(r["feature_cutoff_utc"])<stamp(r["start_time_utc"])<=stamp(r["generated_at_utc"]),"RETROSPECTIVE_CLOCK")
            if final:
                p,s=probability(r);y=int(final["home_score"]>final["away_score"])
                m=final["home_score"]-final["away_score"];t=final["home_score"]+final["away_score"]
                r.update(actual_margin=m,actual_total=t,
                         winner_result="TIE" if p==.5 else "W" if (p>.5)==bool(y) else "L",
                         sim_winner_result="TIE" if s==.5 else "W" if (s>.5)==bool(y) else "L",
                         winner_brier=(p-y)**2,simulation_brier=(s-y)**2,
                         winner_log_loss=-math.log(p if y else 1-p) if (p if y else 1-p)>0 else None,
                         margin_law_mean=r["laws"]["margin"]["mean"],total_law_mean=r["laws"]["total"]["mean"],
                         margin_in_range=r["margin_p05"]<=m<=r["margin_p95"],total_in_range=r["total_p05"]<=t<=r["total_p95"],
                         winner_score_disagreement=(p>.5)!=(r["projected_home_margin"]>0))
                for product in ("moneyline","margin","total"):
                    c=compare_contract(r,product)
                    if c:r["scored_contracts"].append(c)
        rows.append(r)
    agg={l:summary([r for r in rows if r["league"]==l],rows) for l in LEAGUES}
    report=dict(schema="dec08.retrospective_eon.v1",date=SLATE,review_at_utc=datetime.now(timezone.utc).isoformat(),
         source_card_sha256=REPORT_SHA,original_registered=0,original_issued=0,canonical_grades=0,official_units=0,
         action_authority=False,quote_time_unverified_sides=sum(len(r["contracts"]) for r in rows),source_failures=[r for r in receipts if r.get("review_failure")],
         result_scope="ESPN_EXACT_EVENT_FINAL_ONLY_NOT_INDEPENDENT_CANONICAL_GRADE",aggregate=agg,
         total_observed=68,total_modeled=55,matched_final_modeled=sum(a["final_modeled"] for a in agg.values()),
         source_census=original["coverage_notes"],rows=rows)
    save_json(args.output/"review.json",report)
    columns=["league","event_id","away_team","home_team","status","qualification","final_hold","actual_away","actual_home","model_favorite","simulation_favorite","winner_result","sim_winner_result","projected_home_margin","actual_margin","margin_law_mean","margin_p05","margin_p95","projected_total","actual_total","total_law_mean","total_p05","total_p95","margin_result","total_result","margin_line","total_line"]
    table=[]
    for r in rows:
        d={k:r.get(k) for k in columns}
        d["actual_away"]=(r["final"] or {}).get("away_score");d["actual_home"]=(r["final"] or {}).get("home_score")
        for c in r["scored_contracts"]:
            if c["product"] in ("margin","total"):
                d[c["product"]+"_result"]=c["model_outcome"];d[c["product"]+"_line"]=c["selection_line"]
        table.append(d)
    with (args.output/"fixtures.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=columns);w.writeheader();w.writerows(table)
    def fmt(x):
        if x is None:return "—"
        if isinstance(x,float):return f"{x:.3f}"
        return str(x)
    def rec(x):return f'{x["W"]}–{x["L"]}–{x["P"]}'+(f' ({x["TIE"]} equal)' if x["TIE"] else "")
    h=["<!doctype html><meta charset=utf-8><title>Dec 8 retrospective review</title><style>body{font:15px system-ui;margin:30px;color:#18232d;background:#f6f8fa}h1,h2{color:#172d44}table{border-collapse:collapse;width:100%;background:white;font-size:13px}th,td{padding:7px;border-bottom:1px solid #dbe2ea;text-align:left;vertical-align:top}th{background:#19334e;color:white}details{background:white;margin:8px 0;padding:12px}summary{cursor:pointer;font-weight:600}.warn{background:#fff1dc;border:1px solid #d9a64a;padding:15px}</style><h1>December 8 end-of-night research review</h1><p class=warn>Scheduled issuance failed. Zero registered forecasts. Every reconstructed prediction was generated after start. This is a retrospective outcome comparison, not official performance or authenticated closing-line evaluation. Provider final scores are identity-checked, not independently canonical-graded.</p>"]
    h.append("<h2>Per-league summary</h2><table><tr><th>League</th><th>Modeled / final</th><th>Native winner</th><th>Simulation winner</th><th>Margin MAE</th><th>Total MAE</th><th>ATS W-L-P</th><th>Total W-L-P</th></tr>")
    for l,s in agg.items():
        h.append("<tr>"+"".join("<td>"+html.escape(fmt(v))+"</td>" for v in (l.upper(),f"{s['modeled']} / {s['final_modeled']}",rec(s["model_winner"]),rec(s["simulation_winner"]),s["margin"]["mae"],s["total"]["mae"],rec(s["markets"]["margin"]["model"]),rec(s["markets"]["total"]["model"])))+"</tr>")
    h.append("</table><h2>Every retained fixture</h2>")
    for r in rows:
        h.append("<details><summary>"+html.escape(f'{r["league"].upper()} · {r["away_team"]} @ {r["home_team"]} · {r["qualification"]}')+"</summary>")
        f=r.get("final");h.append("<p>"+html.escape(f'Final: {f["away_score"]}–{f["home_score"]}' if f else str(r["final_hold"]))+"</p>")
        if r["status"]=="RETROSPECTIVE":
            h.append("<p>"+html.escape(f'Model favorite {r["model_favorite"]} · Sim favorite {r["simulation_favorite"]} · Home win probability {r["home_win_probability"]:.2%} · Sim {r["sim_home_win_probability"]:.2%} · Home margin {r["projected_home_margin"]:.2f} · Total {r["projected_total"]:.2f} · 90% outcome intervals margin [{r["margin_p05"]},{r["margin_p95"]}], total [{r["total_p05"]},{r["total_p95"]}]')+"</p>")
            if r["scored_contracts"]:
                h.append("<table><tr><th>Market</th><th>Archived side/line</th><th>Mathematical result</th><th>Native probability</th></tr>")
                for c in r["scored_contracts"]:h.append("<tr>"+"".join("<td>"+html.escape(fmt(v))+"</td>" for v in (c["product"],f'{c["side"]} {fmt(c["selection_line"])}',c["model_outcome"],c["selected_probability"]))+"</tr>")
                h.append("</table>")
        h.append("</details>")
    (args.output/"index.html").write_text("\n".join(h))
    save_json(args.output/"manifest.json",daily.manifest(args.output))
    print("EON_SUMMARY "+json.dumps({k:v for k,v in report.items() if k not in ("rows","source_census")},sort_keys=True,allow_nan=False))
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--source",type=Path,required=True);p.add_argument("--registration",type=Path,required=True);p.add_argument("--output",type=Path,required=True);run(p.parse_args())
