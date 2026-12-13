"""Hosted retained-archive replay only: no model/simulation execution."""
import argparse,json,os,subprocess,zipfile
from pathlib import Path
from scripts.research_coverage_readback import digest,need,read,build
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
expected=28 if p["run"]=="49090955464" else 26
need(r["stages"]["cbb"]["winner_rows_readback"]==expected and r["stages"]["cbb"]["paired_score_draws_readback"]==expected*100000,"CBB_REPLAY")
for l,n in (("nba",6),("nhl",4)):
    s=r["stages"][l];need(s["winner_rows_readback"]==0 and len(s["fixture_rows"])==n and s["provider_identity_match"] is True,"HOLD_REPLAY:"+l)
need(r["stages"]["raw-operational"]["receipt_status"]=="ACQUIRED","SOURCE_REPLAY")
if p["run"]=="49090955464":
    need(r["stages"]["nfl"]["winner_rows_readback"] is None,"UNKNOWN_MUST_NOT_BECOME_ZERO")
else:
    # Never coalesce these two source runs into one forecast population.
    need(all(r["stages"][k]["receipt_status"]!="MISSING_OR_INVALID_ARTIFACT" for k in ("raw-recovery","cfb","mlb","wnba","mls")),"INITIAL_STAGE_RECEIPTS")
    print("NFL_READBACK",json.dumps({k:v for k,v in r["stages"]["nfl"].items() if k!="fixture_rows"}))
print("PINNED_READBACK_PASS",r["verified_winner_rows"],r["verified_paired_score_draws"])
