"""December 11 hosted research readback; never an aggregate release or registry."""
import csv, json, os, sys
from collections import Counter
from html import escape
from pathlib import Path
from scripts import daily_card_workflow as d, forecast_provenance as p
from scripts.card_summary_evidence import event_reviews, summary_row
from scripts.card_simulation_view import panel, render
from scripts.ranking_approvals import research_only
from scripts.visible_card import visible_values, COLUMNS
from scripts.nfl_contract_products import rendered_products, display_products

def main():
    inputs,census,out=map(Path,sys.argv[1:])
    out.mkdir(parents=True,exist_ok=False)
    day=os.environ["DATE"]; run=os.environ["GITHUB_RUN_ID"]; attempt=os.environ["GITHUB_RUN_ATTEMPT"]
    if day!="2026-12-11" or os.environ.get("GITHUB_ACTIONS")!="true":
        raise ValueError("DATED_HOSTED_RESEARCH_ONLY")
    stages={}; board=[]; panels=[]; native={}; reasons=[]
    for league in ("raw-operational","raw-recovery",*d.LEAGUES):
        root=inputs/f"evidence-{league}-{day}-{run}-{attempt}"
        entry={"status":"MISSING_ARTIFACT","forecast_rows":0}
        stages[league]=entry
        try:
            hashes=d.verify_manifest(root,"stage_manifest.json")
            r=d.read(root/"stage_receipt.json")
            if (r["stage"],r["date"],r["run_id"],r["run_attempt"],r["code_sha"],r["action_authority"])!=(league,day,run,attempt,os.environ["GITHUB_SHA"],False):
                raise ValueError("STAGE_IDENTITY")
            entry.update(status=r["status"],receipt_sha256=d.digest(root/"stage_receipt.json"),
                manifest_sha256=d.digest(root/"stage_manifest.json"),receipt=r)
            if league.startswith("raw-"):
                d.check_stage_status(root,r,hashes)
                continue
            reasons.extend(p.stage_findings(league,root,r))
            d.check_stage_status(root,r,hashes)
            if not r.get("card"):
                if r.get("fallback_preview"):
                    # Never mix an explicitly separate fallback with verified primary rows.
                    fallback=d.inside(root,r["fallback_preview"])
                    if d.digest(fallback)!=r["fallback_preview_sha256"]:
                        raise ValueError("FALLBACK_HASH")
                    value=d.read(fallback)
                    if value["action_authority"] is not False or value["canonical_registration"] is not False:
                        raise ValueError("FALLBACK_SCOPE")
                    from scripts.availability_fallback_preview import verify_numeric_row
                    for row in value["rows"]:
                        if row["state"]=="AVAILABILITY_FALLBACK":
                            verify_numeric_row(row,fallback.parent)
                    entry["fallback"]=value
                    d.write(out/f"{league}-fallback-only.json",value)
                continue
            path=d.inside(root,r["card"])
            if d.digest(path)!=r["card_sha256"]: raise ValueError("CARD_HASH")
            card=d.read(path);research_only(card);d.check_generated_ids(r,card)
            generated={x["event_id"] for x in card["forecasts"] if x.get("forecast_status")=="FORECAST_GENERATED"}
            eligible=set(r["verified_event_ids"])
            if generated!=eligible:raise ValueError("VERIFIED_EVENT_SET")
            saved=d.read(root/"stage-provenance.json")
            if d.digest(root/"stage-provenance.json")!=r["provenance_sha256"] or saved!=p.stage_evidence(root,r,card):
                raise ValueError("PROVENANCE_READBACK")
            review=path.with_name("forecast_review.json")
            if league in ("cbb","nfl") and (root/"forecast_review.json").is_file():review=root/"forecast_review.json"
            supp=d.read(review) if review.is_file() else None
            reviews=event_reviews(card,supp)
            # Preserve exact native and review files as evidence, no rerun.
            native[league]={"card":card,"review":supp}
            d.write(out/f"{league}-native.json",card)
            if supp is not None:d.write(out/f"{league}-review.json",supp)
            local=[]; local_panels=[]
            issued=rendered_products(root,r,out,pending_files=[]) if league=="nfl" else {}
            for row in card["forecasts"]:
                eid=row["event_id"]
                try:
                    item=reviews.get(eid,{}) if eid in eligible else {}
                    visible=summary_row(league,row,item,path.parent,eid in eligible,card.get("as_of_utc"))
                    visible=display_products(visible,issued.get(eid,[]),item.get("contracts",[]))
                    visible_values(visible)
                    v=panel(league,row,item,card,r,root,hashes)
                    local.append({**visible,"model_id":row.get("model_id"),"native_status":row.get("forecast_status"),
                         "reason":row.get("reason"),"qualification":"NO_PICK","exact_contracts":item.get("contracts",[])})
                    local_panels.append(v)
                except Exception as exc:
                    reasons.append(dict(stage=league,event_id=eid,gate="readback",reason=str(exc)))
            board.extend(local);panels.extend(local_panels)
            entry["forecast_rows"]=sum(x["verified_pregame"] for x in local)
            entry["readback_rows"]=len(local)
            entry["retained_native_forecasts"]=len(eligible)
        except Exception as exc:
            entry["readback_error"]=type(exc).__name__+":"+str(exc)
            reasons.append(dict(stage=league,gate="readback",reason=entry["readback_error"]))
    try:
        d.verify_manifest(census)
        scope=d.read(census/"census.json")
        if scope["date"]!=day or scope["action_authority"] is not False:raise ValueError("CENSUS_SCOPE")
        d.write(out/"provider-census.json",scope)
    except Exception as exc: scope={"error":str(exc)}
    # Independent census inventory is separate from admitted numerical readback.
    # Use exact event identity, never an approximate name match to substitute a forecast.
    inventory=[]
    by_id={r["event_id"]:r for r in board}
    for league,v in scope.get("leagues",{}).items():
        stage=stages.get(league,{})
        dispositions={x.get("event_id"):x for x in stage.get("receipt",{}).get("fixture_dispositions",[]) if isinstance(x,dict)}
        for event in v.get("events",{}).values():
            eid=event["event_id"]; native_row=by_id.get(eid); reason=dispositions.get(eid,{})
            if native_row and native_row.get("verified_pregame"):
                disposition="VERIFIED_RESEARCH_FORECAST"
            else:
                disposition="HOLD"
            inventory.append({**event,"league":league.upper(),"disposition":disposition,
              "reason":(native_row or {}).get("reason") or reason.get("reason") or stage.get("readback_error") or stage.get("receipt",{}).get("reason") or stage.get("status","MISSING_STAGE"),
              "native_event_id":eid if native_row else None,
              "canonical_registration":False,"action_authority":False})
    # Also retain native rows whose identity was not independently observed; flag the discrepancy.
    seen={r["event_id"] for r in inventory}
    for row in board:
        if row["event_id"] not in seen:
            inventory.append({"event_id":row["event_id"],"league":row["league"],"start_utc":row["start_utc"],
              "disposition":"CENSUS_IDENTITY_UNRECONCILED","reason":"NATIVE_ROW_NOT_IN_INDEPENDENT_PROVIDER_CENSUS",
              "canonical_registration":False,"action_authority":False})
    inventory.sort(key=lambda r:(r.get("start_utc",""),r["league"],r["event_id"]))
    d.write(out/"fixture-inventory.json",inventory)
    with (out/"fixture-inventory.csv").open("x",newline="") as f:
        fields=["league","event_id","start_utc","away","home","status","disposition","reason","native_event_id","canonical_registration","action_authority"]
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore");w.writeheader();w.writerows(inventory)
    board.sort(key=lambda x:(x["start_utc"],x["league"],x["event_id"]))
    panels.sort(key=lambda x:(x["start"],x["league"],x["event"]))
    d.write(out/"board.json",board);d.write(out/"simulation-view.json",panels)
    (out/"simulation-view.html").write_text(render(day,panels))
    fields=[k for k,_ in COLUMNS]+["model_id","native_status","reason","qualification","exact_contracts"]
    with (out/"board.csv").open("x",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction="ignore");w.writeheader()
        for row in board:w.writerow({**row,"exact_contracts":json.dumps(row["exact_contracts"],sort_keys=True)})
    def e(v):return escape(str(v))
    html=["<!doctype html><meta charset='utf-8'><title>December 11 research readback</title><style>body{font:15px system-ui;color:#182e42;max-width:100rem;margin:2rem auto;padding:0 1rem}table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #ccd8df;padding:.5rem;text-align:left;vertical-align:top}th{background:#e8eff3}small{overflow-wrap:anywhere}</style>",
       "<h1>December 11 · hosted research readback</h1><p>RED/HOLD · NO_PICK · 0 official units. Not production or canonical registration. Missing stages remain held. Market overlay OFF.</p>",
       "<p><a href='simulation-view.html'>Native retained simulation view</a></p><h2>Stage coverage</h2><table><tr><th>League/stage</th><th>Receipt</th><th>Verified visible forecast rows</th><th>Failure / hold</th></tr>"]
    for k,v in stages.items():
        html.append("<tr>"+"".join("<td>"+e(x)+"</td>" for x in (k,v["status"],v["forecast_rows"],v.get("readback_error") or v.get("receipt",{}).get("reason") or ""))+"</tr>")
    html.append("</table><h2>Native winner / spread / total evidence</h2><table><tr>"+"".join("<th>"+e(label)+"</th>" for _,label in COLUMNS)+"</tr>")
    for row in board:html.append("<tr>"+"".join("<td>"+e(v)+"</td>" for v in visible_values(row))+"</tr>")
    html.append("</table><h2>Complete captured fixture inventory</h2><p>Independently captured scope only. A HOLD has no numerical forecast. An unreconciled identity is not admitted.</p><table><tr><th>League</th><th>Away</th><th>Home</th><th>Event ID</th><th>Start UTC</th><th>Disposition</th><th>Reason</th></tr>")
    for r in inventory:
        html.append("<tr>"+"".join("<td>"+e(r.get(k,""))+"</td>" for k in ("league","away","home","event_id","start_utc","disposition","reason"))+"</tr>")
    html.append("</table><h2>Held or unavailable evidence</h2><pre>"+e(json.dumps(reasons,indent=2))+"</pre>")
    (out/"research-board.html").write_text("".join(html))
    result={"schema":"sports.dec11.research_readback.v1","date":day,"run":run,"attempt":attempt,"code_sha":os.environ["GITHUB_SHA"],
      "status":"RESEARCH_READBACK_ONLY","production_delivery_verified":False,"canonical_registration":False,"market_overlay":False,
      "action_authority":False,"official_units":0,"qualification":"NO_PICK","jobs":json.loads(os.environ["JOB_RESULTS"]),
      "stages":stages,"provider_census":scope,"fixture_inventory_count":len(inventory),"fixture_inventory_dispositions":dict(Counter(r["disposition"] for r in inventory)),"row_count":len(board),"visible_verified_forecasts":sum(r["verified_pregame"] for r in board),
      "simulation_status":dict(Counter(r["status"] for r in panels)),"verified_paired_draws":sum(r.get("count",0) for r in panels if r["status"]=="VERIFIED_SCORE_DRAWS"),"findings":reasons}
    d.write(out/"readback.json",result);d.write(out/"manifest.json",d.manifest(out))
    print("DEC11_READBACK "+json.dumps({k:result[k] for k in ("date","status","row_count","visible_verified_forecasts","simulation_status","verified_paired_draws")}),flush=True)
    for l,v in stages.items():
        r=v.get("receipt",{})
        print("DEC11_STAGE "+json.dumps(dict(league=l,status=v["status"],visible=v["forecast_rows"],native=r.get("native_forecast_count"),scheduled=r.get("native_scheduled"),fallback=r.get("fallback_forecast_count"),reason=v.get("readback_error") or r.get("reason"),fixture_dispositions=r.get("fixture_dispositions",[])),sort_keys=True),flush=True)
if __name__=="__main__":main()
