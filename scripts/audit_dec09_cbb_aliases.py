"""Read-only proof against exact retained Dec 9 pregame source bytes; no inference."""
import argparse
from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
from zipfile import ZipFile

SHA="0ccb1d71f12125c30f39b9ce1eb98bbbd9ace67fd563b1aa18febcc53ce1fb15"
EXPECTED={"CBB:401911044":6649886,"CBB:401911047":6649944,"CBB:401921013":6652332,"CBB:401926736":6653959}
NEUTRAL={"CBB:401921688":6655716,"CBB:401926230":6655770}
PREFIX="native-preview/reconciliation/"
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--archive",type=Path,required=True)
    ap.add_argument("--checkout",type=Path,required=True)
    ap.add_argument("--output",type=Path,required=True)
    a=ap.parse_args()
    sys.path.insert(0,str(a.checkout.resolve()))
    from scripts import capture_cbb_daily as c
    def read(z,n):return json.loads(z.read(PREFIX+n))
    if hashlib.sha256(a.archive.read_bytes()).hexdigest()!=SHA:raise ValueError("ORIGINAL_ARCHIVE_DIGEST")
    with ZipFile(a.archive) as z:
        m=read(z,"manifest.json")
        cv=read(z,"coverage.json")
        sl=read(z,"schedule-20261209.json")
        day=datetime.fromisoformat("2026-12-09").date()
        members={v["team"]["id"] for group in read(z,sl["division_source"]["file"])["children"] for v in group["standings"]["entries"]}
        events={};official={}
        for r in m["sources"]:
            raw=z.read(PREFIX+r["file"])
            if hashlib.sha256(raw).hexdigest()!=r["sha256"]:raise ValueError("SOURCE_DIGEST")
            if "scoreboard?" in r["url"]:
                for e in json.loads(raw)["events"]:
                    if datetime.fromisoformat(e["date"]).astimezone(c.PACIFIC).date()==day:
                        events[e["id"]]=(c.normalize(e,members),e,r)
            elif r["url"].startswith(c.NCAA):
                for n in c.ncaa_events(raw):
                    if datetime.fromtimestamp(n["startTimeEpoch"],c.PACIFIC).date()==day:official[n["contestId"]]=(n,r)
        matches,claims=c.candidate_claims(events,official)
        old={r["event_id"]:r for r in cv["events"]}
        results=[]
        if len(events)!=54 or set(old)!={"CBB:"+e for e in events}:raise ValueError("FIXTURE_CENSUS")
        for eid,(row,e,rec) in events.items():
            key=row["event_id"]; candidates=matches[eid]
            n=nr=None
            if len(candidates)==1 and claims[candidates[0]]==1 and c.match_ncaa(e,official[candidates[0]][0]):
                n,nr=official[candidates[0]]
            new=c.reconcile_event(e,rec,n,nr)
            before=old[key]
            if key in EXPECTED:
                if before["ncaa_contest_id"] is not None or new["ncaa_contest_id"]!=EXPECTED[key] or new["ncaa_orientation"]!="DIRECT" or not new["tip_accepted"] or new["status"]!="PENDING":raise ValueError("EXPECTED_ALIAS_NOT_RESOLVED:"+key)
            else:
                if (new["ncaa_contest_id"],new["status"])!=(before["ncaa_contest_id"],before["status"]):raise ValueError("UNRELATED_EVENT_CHANGED:"+key)
            if key in NEUTRAL and (new["ncaa_contest_id"] is not None or candidates!=[NEUTRAL[key]]):raise ValueError("NEUTRAL_GATE_WEAKENED")
            results.append({"event_id":key,"before":before["status"],"after":new["status"],"before_contest":before["ncaa_contest_id"],"after_contest":new["ncaa_contest_id"],"candidates":candidates,"both_d1":row["both_d1"],"tip_delta_seconds":new.get("tip_delta_seconds")})
        report={"status":"PASS","archive_sha256":SHA,"observed":len(results),"alias_identity_repairs":4,"unrelated_unchanged":50,"neutral_venue_holds":2,"d1_identity_pending_after":sum(r["after"]=="PENDING" and r["both_d1"] for r in results),"results":results,"action_authority":False,"registration_eligible":False}
        a.output.mkdir(parents=True,exist_ok=False)
        (a.output/"identity-audit.json").write_text(json.dumps(report,indent=2,sort_keys=True)+"\n")
        print("IDENTITY_AUDIT "+json.dumps({k:v for k,v in report.items() if k!="results"},sort_keys=True))
if __name__=="__main__":main()
