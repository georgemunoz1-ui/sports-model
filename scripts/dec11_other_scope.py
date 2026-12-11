"""Hosted scope-only discovery for the five other leagues; do not invent empty slates."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import json,sys
from scripts.recovery_capture import capture,save_json,ROUTES
from scripts.nhl_history_applicability import receipt
from scripts.daily_card_workflow import manifest
DAY="2026-12-11"; PT=ZoneInfo("America/Los_Angeles");root=Path(sys.argv[1]);root.mkdir(parents=True,exist_ok=False)
specs=[]
for l in ("cfb","nfl","mlb","wnba","mls","nba","nhl","cbb"):
    groups=("80","81") if l=="cfb" else ("50",) if l=="cbb" else (None,)
    for group in groups:
        for offset in (-1,0,1):
            d=date.fromisoformat(DAY)+timedelta(days=offset)
            route="basketball/mens-college-basketball" if l=="cbb" else ROUTES[l]
            u=f"https://site.api.espn.com/apis/site/v2/sports/{route}/scoreboard?dates={d:%Y%m%d}&limit=1000"+(f"&groups={group}" if group else "")
            specs.append((l,"schedule",u,2))
with ThreadPoolExecutor(max_workers=6) as ex: captures=list(ex.map(lambda s:capture(root,s),specs))
rows={l:{"events":{},"failed_sources":[]} for l in ("cfb","nfl","mlb","wnba","mls","nba","nhl","cbb")}
records=[]
for spec,(r,b) in zip(specs,captures):
    l,_,url,_=spec;records.append(r)
    try:
        if r.get("url")!=url or r.get("final_url")!=url:raise ValueError("SOURCE_URL")
        data=receipt(root,r,datetime.now(timezone.utc))
        if data!=b or data.get("error") or data.get("errors") or not isinstance(data.get("events"),list) or len(data["events"])>=1000:raise ValueError("SOURCE_CENSUS")
        for e in data["events"]:
            stamp=datetime.fromisoformat(e["date"].replace("Z","+00:00"))
            if stamp.astimezone(PT).date().isoformat()!=DAY:continue
            eid=str(e["id"]); comp=e["competitions"][0]
            side={v["homeAway"]:v["team"]["displayName"] for v in comp["competitors"]}
            item={"event_id":l.upper()+":"+eid,"start_utc":stamp.isoformat(),"home":side["home"],"away":side["away"],"status":comp["status"]["type"]["name"]}
            old=rows[l]["events"].get(eid)
            if old is not None and old!=item:raise ValueError("CONFLICTING_EVENT")
            rows[l]["events"][eid]=item
    except Exception as e:rows[l]["failed_sources"].append({"url":url,"reason":str(e)})
for l,r in rows.items():
    r["count"]=len(r["events"]);r["scope"]="CAPTURED_PROVIDER_ONLY"
    r["disposition"]="ACQUISITION_UNVERIFIED" if r["failed_sources"] else "SCHEDULED_EVENTS_REQUIRE_NATIVE_EXECUTION" if r["count"] else "NO_SCHEDULED_EVENTS_IN_CAPTURED_PROVIDER_SCOPE"
    r["native_forecast_count"]=0
out={"date":DAY,"sources":records,"leagues":rows,"action_authority":False,"official_units":0}
save_json(root/"census.json",out);save_json(root/"manifest.json",manifest(root))
print("SLATE_CENSUS "+json.dumps(rows,sort_keys=True))
