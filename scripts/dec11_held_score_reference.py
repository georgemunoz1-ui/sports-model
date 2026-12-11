"""Independent historical-score reference, NOT native fallback, issuance or fit.
No production gate is called, changed or waived. Never populate held native rows.
Equal mixture of last 5/10/up-to-15 actual final score pairs from each team.
The sample law is a descriptive reference distribution, not calibrated forecast.
"""
import datetime as dt, hashlib, json, os, re, sys
from pathlib import Path
from zipfile import ZipFile
from collections import Counter
from html import escape
import numpy as np
from scripts.recovery_capture import capture

DAY="2026-12-11"
BASE_RUN="48819464402"
PINS={
"census":("16538884708","5b51d2d4d229aee28df465339a6eb8513de5809a96cf7bf8ca81d0cab865aa76","manifest.json"),
"nba":("16539878685","e5b11b56622cccdeca1edee74670e35a52c892999d9ad03e24859591a0c26586","stage_manifest.json"),
"nhl":("16539248640","936ebf998f576eb9853ba7cc03f28f552cf971ea1b0ed9cf466ffb1a5211b600","stage_manifest.json"),
"cfb":("16539778825","b2453a4e53d15ccc3e6487653a64c96a9e7667f8e687c2a54c48b9dfd4ac141d","stage_manifest.json")}
TARGETS={"nba":{"401909456"},"nhl":{"401892905","401892906","401892907","401892908"},"cfb":{"401934111"}}
N={"nba":150000,"nhl":100000,"cfb":150000}
def need(x,reason):
    if not x: raise ValueError(reason)
def sha(x):return hashlib.sha256(x).hexdigest()
def clock():return dt.datetime.now(dt.timezone.utc)
def instant(t):return dt.datetime.fromisoformat(t.replace("Z","+00:00"))
def write(p,x):
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open("x") as f:json.dump(x,f,sort_keys=True,indent=2,allow_nan=False)
def read(z,n):return json.loads(z.read(n))
def openpin(root,key):
    aid,h,m=PINS[key];path=root/(key+".zip")
    need(sha(path.read_bytes())==h,"ARCHIVE_SHA:"+key)
    z=ZipFile(path);manifest=read(z,m)
    need(len(z.namelist())==len(set(z.namelist())) and set(z.namelist())==set(manifest)|{m},"ARCHIVE_MEMBER_CENSUS:"+key)
    for n,d in manifest.items():need(sha(z.read(n))==d,"MANIFEST:"+key+":"+n)
    return z,len(manifest)
def sides(e):
    c,=e["competitions"]
    s={x["homeAway"]:x for x in c["competitors"]}
    need(set(s)=={"home","away"} and len(c["competitors"])==2 and str(c["id"])==str(e["id"]),"EVENT_IDENTITY")
    return c,s
def score(x):
    v=x["score"]
    if isinstance(v,dict):v=v["value"]
    n=int(v);need(n>=0 and float(v)==n,"SCORE_DOMAIN")
    return n
def finals(data,tid,cutoff,receipt):
    need(str(data["team"]["id"])==tid,"TEAM_SOURCE_ID")
    need(isinstance(data["events"],list),"SOURCE_EVENTS")
    out={}
    for e in data["events"]:
        c,s=sides(e);start=instant(e["date"])
        if not c["status"]["type"]["completed"] or start>=cutoff:continue
        # Only prior completed, non-tied final scores.
        m={str(x["team"]["id"]):x for x in s.values()}
        need(tid in m and len(m)==2,"TEAM_EVENT_ID")
        opp=next(k for k in m if k!=tid);pf,pa=score(m[tid]),score(m[opp])
        need(pf!=pa and bool(m[tid]["winner"])==(pf>pa),"FINAL_WINNER_CONFLICT")
        item={"event_id":str(e["id"]),"start":start.isoformat(),"team_id":tid,"opponent_id":opp,
              "opponent":m[opp]["team"]["displayName"],"pf":pf,"pa":pa,
              "venue":"neutral" if c.get("neutralSite") else ("home" if str(s["home"]["team"]["id"])==tid else "away"),
              "source_sha256":receipt["raw_sha256"],"source_url":receipt["url"],"retrieved_at_utc":receipt["retrieved_at_utc"]}
        need(item["event_id"] not in out,"DUPLICATE_TEAM_EVENT")
        out[item["event_id"]]=item
    return out
def archived_history(z,league,tid,cutoff):
    rep=read(z,"history/report.json")
    pattern="/teams/"+tid+"/schedule?season=2027&seasontype=2"
    r,=[x for x in rep["sources"] if x["url"].endswith(pattern)]
    need(r["status"]=="CAPTURED" and r["url"]==r["final_url"] and r["http_status"]==200,"HISTORY_RECEIPT")
    raw=z.read("history/"+r["raw_path"])
    need(sha(raw)==r["raw_sha256"] and instant(r["retrieved_at_utc"])<=cutoff,"HISTORY_SOURCE_HASH_OR_TIME")
    return sorted(finals(json.loads(raw),tid,cutoff,r).values(),key=lambda x:(x["start"],x["event_id"]))
def football_history(root,tid,cutoff):
    allrows={};receipts=[]
    for phase in (2,3):
        url="https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams/"+tid+"/schedule?season=2026&seasontype="+str(phase)
        r,data=capture(root,("cfb","team_season_schedule",url,2))
        receipts.append(r)
        write(root/("receipt-"+tid+"-"+str(phase)+".json"),r)
        need(r["status"]=="CAPTURED" and r["url"]==r["final_url"] and r["http_status"]==200 and instant(r["retrieved_at_utc"])<cutoff,"FCS_SOURCE_RECEIPT")
        need(sha((root/r["raw_path"]).read_bytes())==r["raw_sha256"],"FCS_RAW_HASH")
        for k,v in finals(data,tid,cutoff,r).items():
            if k in allrows:need(allrows[k]["pf"]==v["pf"] and allrows[k]["pa"]==v["pa"] and allrows[k]["start"]==v["start"],"FCS_CONFLICT")
            else:allrows[k]=v
    rows=sorted(allrows.values(),key=lambda x:(x["start"],x["event_id"]))
    expected={"147":(13,12),"2382":(13,11)}[tid]
    need((len(rows),sum(x["pf"]>x["pa"] for x in rows))==expected,"FCS_SEASON_CENSUS:"+tid)
    return rows
def mixture(home,away,windows):
    pool=[];weights=[]
    for w in windows:
        for a,flip in ((home,False),(away,True)):
            n=min(w,len(a));need(n>=5,"INSUFFICIENT_HISTORY")
            for g in a[-n:]:
                pool.append((g["pa"],g["pf"]) if flip else (g["pf"],g["pa"]))
                weights.append(1/(len(windows)*2*n))
    support,idx=np.unique(np.array(pool,dtype=np.int64),axis=0,return_inverse=True)
    p=np.bincount(idx,weights=np.asarray(weights),minlength=len(support));p=p/p.sum()
    need(np.all(support[:,0]!=support[:,1]),"TIED_FINAL_REFERENCE")
    return support,p
def pmf(x,p):
    a,b=np.unique(x,return_inverse=True);v=np.bincount(b,weights=p,minlength=len(a))
    return {"support":a.tolist(),"mass":v.tolist(),"mean":float(a@v),"quantiles":{str(q):int(a[min(len(a)-1,np.searchsorted(np.cumsum(v),q))]) for q in (.05,.1,.25,.5,.75,.9,.95)}}
def probs(x,p,sim):
    return {"model":{"win":float(p[x>0].sum()),"push":float(p[x==0].sum()),"loss":float(p[x<0].sum())},
            "simulation":{"win":float((sim>0).mean()),"push":float((sim==0).mean()),"loss":float((sim<0).mean())}}
def main():
    need(os.environ.get("GITHUB_ACTIONS")=="true","HOSTED_ONLY")
    root,out=map(Path,sys.argv[1:]);out.mkdir(exist_ok=False)
    zz={};checks={}
    for k in PINS:zz[k],checks[k]=openpin(root,k)
    census=read(zz["census"],"census.json");need(census["date"]==DAY,"CENSUS_DATE")
    raw_events={};sources={}
    for r in census["sources"]:
        l=r["league"]
        if l not in TARGETS:continue
        need(r["status"]=="CAPTURED" and r["url"]==r["final_url"],"CENSUS_SOURCE")
        raw=zz["census"].read(r["raw_path"]);need(sha(raw)==r["raw_sha256"],"CENSUS_HASH")
        for e in json.loads(raw)["events"]:
            k=(l,str(e["id"]))
            if k[1] not in TARGETS[l]:continue
            c,s=sides(e)
            need(c["status"]["type"]["name"]=="STATUS_SCHEDULED" and instant(e["date"])>clock(),"STARTED_EVENT")
            if k in raw_events:
                old,_=sides(raw_events[k]);need(e["date"]==raw_events[k]["date"] and old["id"]==c["id"],"CENSUS_EVENT_CONFLICT")
            else:raw_events[k]=e;sources[k]=r
    need(len(raw_events)==6,"TARGET_CENSUS")
    rows=[]
    for (l,eid),e in sorted(raw_events.items()):
        c,s=sides(e); h,a=str(s["home"]["team"]["id"]),str(s["away"]["team"]["id"])
        start=instant(e["date"]);need(clock()<start,"POST_START")
        try:
            if l=="cfb":
                H=football_history(out/"fcs-source",h,start)
                A=football_history(out/"fcs-source",a,start)
            else:
                H=archived_history(zz[l],l,h,start);A=archived_history(zz[l],l,a,start)
            # Current writer-clock, not kickoff, is the actual analysis cutoff.
            now=clock();need(now<start,"POST_START")
            need(all(instant(g["start"])<now and instant(g["retrieved_at_utc"])<=now for g in H+A),"HISTORY_LOOKAHEAD")
            need(all((now-instant(g["retrieved_at_utc"])).total_seconds()<=21600 for g in H+A),"HISTORY_TTL")
            support,p=mixture(H,A,(5,10,15));n=N[l]
            seed=int(sha(json.dumps({"event":eid,"history":[g["source_sha256"] for g in H+A],"method":"historical_final_score_mixture_v1","n":n},sort_keys=True).encode())[:16],16)
            rng=np.random.default_rng(seed);idx=rng.choice(len(p),size=n,p=p);draw=support[idx]
            d=out/(l.upper()+"_"+eid);d.mkdir()
            np.save(d/"paired_final_scores.npy",draw,allow_pickle=False)
            np.save(d/"home_margin.npy",draw[:,0]-draw[:,1],allow_pickle=False)
            np.save(d/"total.npy",draw.sum(axis=1),allow_pickle=False)
            m=support[:,0]-support[:,1];t=support.sum(axis=1);sm=draw[:,0]-draw[:,1];st=draw.sum(axis=1)
            law={"support_home_away":support.tolist(),"masses":p.tolist(),"margin":pmf(m,p),"total":pmf(t,p)}
            write(d/"law.json",law);write(d/"history.json",{"home":H,"away":A})
            win=probs(m,p,sm);odds=[v for v in c.get("odds",[]) if str(v.get("provider",{}).get("id"))=="100"]
            contract=None
            if len(odds)==1:
                o=odds[0]
                try:
                    line=float(o["pointSpread"]["home"]["close"]["line"]);total=float(o["overUnder"])
                    contract={"home_line":line,"total_line":total,"home_spread_reference":probs(m+line,p,sm+line),"over_reference":probs(t-total,p,st-total),
                    "quote_time_verified":False,"source_sha256":sources[(l,eid)]["raw_sha256"],"retrieved_at_utc":sources[(l,eid)]["retrieved_at_utc"],"status":"REFERENCE_THRESHOLD_ONLY_NOT_SETTLEMENT_CERTIFIED"}
                except (KeyError,ValueError,TypeError):pass
            sens={}
            for w in (5,10,15):
                sp,pr=mixture(H,A,(w,));sens[str(w)]={"home_win":float(pr[sp[:,0]>sp[:,1]].sum()),"home_mean":float(sp[:,0]@pr),"away_mean":float(sp[:,1]@pr),"n_home":min(w,len(H)),"n_away":min(w,len(A))}
            actual=np.load(d/"paired_final_scores.npy",allow_pickle=False)
            need(np.array_equal(actual,draw) and np.array_equal(np.load(d/"home_margin.npy"),sm) and np.array_equal(np.load(d/"total.npy"),st),"DRAW_READBACK")
            row={"event_id":l.upper()+":"+eid,"league":l,"home":s["home"]["team"]["displayName"],"away":s["away"]["team"]["displayName"],"start":e["date"],"computed_at_utc":now.isoformat(),
            "native_disposition":"HOLD","status":"DESCRIPTIVE_REFERENCE_ONLY_NOT_NATIVE_FORECAST","model_id":l+".historical_final_score_mixture.v1.diagnostic",
            "home_score":float(support[:,0]@p),"away_score":float(support[:,1]@p),"winner":win,"margin":law["margin"],"total":law["total"],"unique_score_pairs":len(support),
            "draw_count":n,"seed":seed,"draw_sha256":sha((d/"paired_final_scores.npy").read_bytes()),"law_sha256":sha((d/"law.json").read_bytes()),
            "history_counts":{"home":len(H),"away":len(A)},"sensitivity":sens,"reference_lines":contract,"neutral_site":bool(c.get("neutralSite")),"action_authority":False,"registration_eligible":False}
            write(d/"summary.json",row);rows.append(row)
        except Exception as exc:
            rows.append({"event_id":l.upper()+":"+eid,"league":l,"home":s["home"]["team"]["displayName"],"away":s["away"]["team"]["displayName"],"native_disposition":"HOLD","status":"REFERENCE_UNAVAILABLE","reason":type(exc).__name__+":"+str(exc),"draw_count":0})
    result={"schema":"sports.held_fixture_descriptive_reference.v1","date":DAY,"source_run":BASE_RUN,"hosted_run":os.environ["GITHUB_RUN_ID"],"code_sha":os.environ["GITHUB_SHA"],"source_manifest_entries":checks,"method":"Equal-weight mixture of each team's oriented actual final-score pairs over L5/L10/L15 (capped at available games); no fitting, no venue/player/goalie/opponent-strength adjustment; no synthetic tied finals; score laws represent historical reference only.","rows":rows,"draw_count":sum(r["draw_count"] for r in rows),"native_forecasts":0,"action_authority":False,"official_units":0,"registration_eligible":False}
    write(out/"reference.json",result)
    write(out/"manifest.json",{str(p.relative_to(out)):sha(p.read_bytes()) for p in sorted(out.rglob("*")) if p.is_file()})
    for r in rows:print("REFERENCE "+json.dumps({k:v for k,v in r.items() if k not in ("margin","total")},sort_keys=True),flush=True)
    print("REFERENCE_RESULT "+json.dumps({"rows":len(rows),"computed":sum(r["draw_count"]>0 for r in rows),"draws":result["draw_count"],"source_manifest_entries":checks}),flush=True)
if __name__=="__main__":main()
