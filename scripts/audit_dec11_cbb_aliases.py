"""Dec 11 identity-only regression against the immutable hosted CBB archive.

No forecasts, model fits, result settlements, or registrations are produced.
"""
import argparse
import copy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

ARCHIVE_SHA = "34c8cdf92ee8a744c5e758c8c100877d62f5b23663f6ec57f5986964c447f259"
PIN = "7efcddbba8d7b5fcc410cb6c4120be1fce44c522"
TARGET = "CBB:401911710"
CONTEST = 6656257
ALIASES = {"2634": ("Tennessee St.", "tennessee-st"),
           "2710": ("Western Ill.", "western-ill")}
PREFIX = "reconciliation/"

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", type=Path, required=True)
    ap.add_argument("--checkout", type=Path, required=True)
    ap.add_argument("--patch", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    a = ap.parse_args()
    require(sha(a.archive.read_bytes()) == ARCHIVE_SHA, "ORIGINAL_ARCHIVE_DIGEST")
    require(subprocess.check_output(["git","rev-parse","HEAD"], cwd=a.checkout, text=True).strip()==PIN, "PIN")
    require(subprocess.check_output(["git","diff","--cached","--name-only"], cwd=a.checkout, text=True).splitlines()==["scripts/capture_cbb_daily.py"], "PATCH_SCOPE")
    sys.path.insert(0, str(a.checkout.resolve()))
    from scripts import capture_cbb_daily as c
    with ZipFile(a.archive) as z:
        def read(n): return json.loads(z.read(PREFIX+n))
        original = z.read("cbb_reviewed_identity.patch").decode()
        add = '+    "2634": ("Tennessee St.", "tennessee-st"),\n+    "2710": ("Western Ill.", "western-ill"),\n'
        expected = original.replace("@@ -83,6 +83,12 @@", "@@ -83,6 +83,14 @@").replace('+    "2453": ("North Ala.", "north-ala"),\n', '+    "2453": ("North Ala.", "north-ala"),\n'+add).replace("@@ -639,6 +645,16 @@", "@@ -639,6 +647,16 @@")
        require(add in expected and a.patch.read_text()==expected, "ONLY_EXACT_TWO_ALIASES_ALLOWED")
        stage=json.loads(z.read("stage_manifest.json"))
        for name,digest in stage.items():
            require(sha(z.read(name))==digest, "STAGE_DIGEST:"+name)
        m,cv,sl=read("manifest.json"),read("coverage.json"),read("schedule-20261211.json")
        require(m["date"]==cv["date"]==sl["date"]=="20261211", "ARCHIVED_COMPACT_DATE")
        require(sha(z.read(PREFIX+"coverage.json"))==m["coverage_sha256"], "COVERAGE_DIGEST")
        require(sha(z.read(PREFIX+sl["division_source"]["file"]))==sl["division_source"]["sha256"], "DIVISION_DIGEST")
        members={v["team"]["id"] for g in read(sl["division_source"]["file"])["children"] for v in g["standings"]["entries"]}
        events={}; official={}
        day=datetime.fromisoformat("2026-12-11").date()
        for rec in m["sources"]:
            raw=z.read(PREFIX+rec["file"])
            require(sha(raw)==rec["sha256"],"SOURCE_DIGEST:"+rec["file"])
            if "scoreboard?" in rec["url"]:
                for event in json.loads(raw)["events"]:
                    if datetime.fromisoformat(event["date"]).astimezone(c.PACIFIC).date()!=day:
                        continue
                    key=event["id"]
                    row=c.normalize(event,members)
                    if key in events:
                        require(row==events[key][0], "CONFLICTING_ESPN_IDENTITY:"+key)
                    events[key]=(row,event,rec)
            elif rec["url"].startswith(c.NCAA):
                for n in c.ncaa_events(raw):
                    if datetime.fromtimestamp(n["startTimeEpoch"],c.PACIFIC).date()!=day:
                        continue
                    key=n["contestId"]
                    if key in official:
                        require(n==official[key][0], "CONFLICTING_NCAA_CONTEST:"+str(key))
                    official[key]=(n,rec)
        prior={r["event_id"]:r for r in cv["events"]}
        require(len(events)==len(prior)==17 and set(prior)=={"CBB:"+k for k in events}, "FIXTURE_CENSUS")
        require(all(c.REVIEWED_NCAA_ALIASES.get(k)==v for k,v in ALIASES.items()),"ALIAS_NOT_APPLIED")
        require(CONTEST in official,"NCAA_CONTEST_MISSING")
        row,e,er=events[TARGET.split(":")[1]]
        n,nr=official[CONTEST]
        require(row["away_id"]=="2634" and row["home_id"]=="2710" and row["both_d1"] and row["neutral_site"] is False, "TARGET_IDENTITY_OR_SCOPE")
        require(row["start_time_utc"]=="2026-12-12T00:00:00+00:00" and n["startTimeEpoch"]==1797033600,"TARGET_TIP")
        def replay():
            matches,claims=c.candidate_claims(events,official)
            result={}
            for eid,(r,event,rec) in events.items():
                ids=matches[eid]
                candidate=source=None
                if len(ids)==1 and claims[ids[0]]==1 and c.match_ncaa(event,official[ids[0]][0]):
                    candidate,source=official[ids[0]]
                j=c.reconcile_event(event,rec,candidate,source)
                result[r["event_id"]]=(j,ids)
            return result
        for key in ALIASES: del c.REVIEWED_NCAA_ALIASES[key]
        try:
            before=replay()
        finally:
            c.REVIEWED_NCAA_ALIASES.update(ALIASES)
        after=replay()
        rows=[]
        for key in sorted(prior):
            old=prior[key]
            b,bids=before[key]; q,qids=after[key]
            require((b["ncaa_contest_id"],b["status"],bids)==(old["ncaa_contest_id"],old["status"],old["candidate_contest_ids"]), "BASELINE_NOT_REPRODUCED:"+key)
            if key==TARGET:
                require(old["status"]=="IDENTITY_NOT_CROSS_CHECKED" and old["identity_hold_reason"]=="NO_NCAA_TEAM_PAIR_MATCH" and not bids, "OLD_HOLD")
                require(q["ncaa_contest_id"]==CONTEST and qids==[CONTEST] and q["ncaa_orientation"]=="DIRECT" and q["tip_accepted"] and q["status"]=="PENDING","EXPECTED_ALIAS_NOT_RESOLVED")
            else:
                require((q,qids)==(b,bids),"UNRELATED_EVENT_CHANGED:"+key)
            rows.append({"event_id":key,"before_status":b["status"],"after_status":q["status"],"before_contest":b["ncaa_contest_id"],"after_contest":q["ncaa_contest_id"],"before_candidates":bids,"after_candidates":qids})
        # Narrow negative controls, including the old venue rule.
        for key,(short,seo) in ALIASES.items():
            team={"id":key}; pair={"nameShort":short,"seoname":seo}
            require(c.same_team(team,pair),"ALIAS_EXACT")
            require(not c.same_team({"id":"999999999"},pair),"WRONG_ID")
            require(not c.same_team(team,{**pair,"nameShort":"unreviewed"}),"WRONG_SHORT")
            require(not c.same_team(team,{**pair,"seoname":"unreviewed"}),"WRONG_SEO")
        rev=copy.deepcopy(n)
        for t in rev["teams"]: t["isHome"]=not t["isHome"]
        require(c.candidate_orientation(e,rev)=="REVERSED" and not c.match_ncaa(e,rev),"REVERSE_NON_NEUTRAL")
        late={**n,"startTimeEpoch":n["startTimeEpoch"]+1800}
        require(c.reconcile_event(e,er,late,nr)["status"]=="TIP_RECONCILIATION_REQUIRED","TIP_SHIFT")
        duplicated={**events,"999999999":(row,e,er)}
        _,claims=c.candidate_claims(duplicated,official)
        require(claims[CONTEST]==2,"DUPLICATE_CLAIM")
        report={"schema":"sports.research.dec11_identity_audit.v1","status":"PASS","run_id":"48786704716","artifact_id":16523042422,"archive_sha256":ARCHIVE_SHA,"patch_sha256":sha(a.patch.read_bytes()),"base_commit":PIN,"stage_manifest_entries_verified":len(stage),"raw_source_receipts_verified":len(m["sources"]),"census":len(rows),"identity_repairs":1,"unrelated_unchanged":16,"target":TARGET,"ncaa_contest_id":CONTEST,"negative_controls":["WRONG_ID","WRONG_SHORT","WRONG_SEO","REVERSE_NON_NEUTRAL","TIP_SHIFT","DUPLICATE_CLAIM"],"rows":rows,"forecast_generated":False,"registration_eligible":False,"action_authority":False,"official_units":0}
    a.output.mkdir(parents=True,exist_ok=False)
    (a.output/"identity-audit.json").write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
    print(json.dumps({k:v for k,v in report.items() if k!="rows"},sort_keys=True))
if __name__=="__main__":
    main()
