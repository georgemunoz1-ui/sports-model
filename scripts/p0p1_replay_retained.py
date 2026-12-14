"""Hosted retained-archive replay only: no model/simulation execution."""
import argparse,json,os,subprocess,zipfile
from pathlib import Path
from scripts.research_coverage_readback import digest,need,read,STAGES,UNKNOWN


def verify_replay(p,r):
    first=p["run"]=="49090234978"
    need(first or p["run"]=="49090955464","UNREVIEWED_RUN")
    need((r["date"],r["source_run_id"],r["source_run_attempt"],r["source_code_sha"])==
         (p["day"],p["run"],p["attempt"],p["commit"]),"REPLAY_IDENTITY")
    stages=r["stages"]
    expected=set(STAGES) if first else {"raw-operational","cbb","nba","nhl"}
    need(len(p["artifacts"])==len(expected) and {x["stage"] for x in p["artifacts"]}==expected,"ARCHIVE_CENSUS")
    need(set(stages)==set(STAGES) and {k for k,v in stages.items() if v["receipt_status"]!=UNKNOWN}==expected,
         "STAGE_CENSUS")
    need(stages["raw-operational"]["receipt_status"]=="ACQUIRED","SOURCE_REPLAY")
    count=26 if first else 28
    cbb=stages["cbb"]
    need(cbb["winner_rows_readback"]==count and cbb["paired_score_draws_readback"]==count*100000,"CBB_REPLAY")
    for league,n in (("nba",6),("nhl",4)):
        s=stages[league]
        need(s["receipt_status"]=="AVAILABILITY_FIT_UNENROLLED" and s["winner_rows_readback"]==0
             and len(s["fixture_rows"])==n and s["provider_identity_match"] is True,"HOLD_REPLAY:"+league)
    nfl=stages["nfl"]
    if first:
        need(nfl["receipt_status"]=="PARTIAL_NATIVE_OUTPUT" and nfl["winner_rows_readback"]==13
             and nfl["winner_draws_readback"]==1300000 and nfl["paired_score_draws_readback"] is None,"NFL_REPLAY")
        need(stages["raw-recovery"]["receipt_status"]=="ACQUIRED" and
             stages["cfb"]["receipt_status"]=="BLOCKED_OR_FAILED" and stages["cfb"]["winner_rows_readback"] is None,
             "INITIAL_STAGE_RECEIPTS")
        for league in ("mlb","wnba","mls"):
            need(stages[league]["receipt_status"]=="NO_SCHEDULED_EVENTS_IN_CAPTURED_PROVIDER_SCOPE"
                 and stages[league]["winner_rows_readback"]==0,"EMPTY_PROVIDER_REPLAY:"+league)
    else:
        need(all(stages[k]["winner_rows_readback"] is None for k in set(STAGES)-expected),
             "UNKNOWN_MUST_NOT_BECOME_ZERO")
    need(r["verified_winner_rows"] is None and r["verified_paired_score_draws"] is None
         and r["observed_winner_rows"]==count+(13 if first else 0)
         and r["observed_paired_score_draws"]==count*100000,"REPLAY_TOTALS")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--pins",default="research/p0p1-dec13-pins.json")
    parser.add_argument("--output",default="output")
    a=parser.parse_args()
    p=read(Path(a.pins))
    root=Path("retained-"+p["run"]);root.mkdir()
    for item in p["artifacts"]:
        path=Path(str(item["id"])+".zip")
        with path.open("xb") as f:subprocess.run(["gh","api",f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/artifacts/{item['id']}/zip"],stdout=f,check=True)
        need(digest(path)==item["sha"],"ARCHIVE_HASH:"+item["stage"])
        target=root/f"evidence-{item['stage']}-{p['day']}-{p['run']}-{p['attempt']}"
        with zipfile.ZipFile(path) as z:
            need(len(set(z.namelist()))==len(z.namelist()),"DUPLICATE_ARCHIVE_MEMBER")
            for name in z.namelist():
                need(not name.startswith("/") and ".." not in Path(name).parts and not (z.getinfo(name).external_attr>>16 & 0o170000)==0o120000,"UNSAFE_ARCHIVE_MEMBER")
            z.extractall(target)
    subprocess.run(["python","-m","scripts.research_coverage_readback","--inputs",str(root),"--date",p["day"],"--run-id",p["run"],"--attempt",p["attempt"],"--producer-sha",p["commit"],"--output",a.output],check=True)
    r=read(Path(a.output)/"research-coverage.json")
    verify_replay(p,r)
    print("PINNED_READBACK_PASS",p["run"],r["observed_winner_rows"],r["observed_paired_score_draws"])


if __name__=="__main__":
    main()
