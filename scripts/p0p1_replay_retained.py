"""Hosted retained-archive replay only: no model/simulation execution."""
import json,os,subprocess,zipfile
from pathlib import Path
from scripts.research_coverage_readback import digest,need,read,build
p=read(Path("research/p0p1-dec13-pins.json"))
root=Path("retained");root.mkdir()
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
subprocess.run(["python","-m","scripts.research_coverage_readback","--inputs",str(root),"--date",p["day"],"--run-id",p["run"],"--attempt",p["attempt"],"--producer-sha",p["commit"],"--output","output"],check=True)
r=read(Path("output/research-coverage.json"))
need(r["stages"]["cbb"]["winner_rows_readback"]==28 and r["stages"]["cbb"]["paired_score_draws_readback"]==2800000,"CBB_REPLAY")
for l,n in (("nba",6),("nhl",4)):
    s=r["stages"][l];need(s["winner_rows_readback"]==0 and len(s["fixture_rows"])==n and s["provider_identity_match"] is True,"HOLD_REPLAY:"+l)
need(r["stages"]["raw-operational"]["receipt_status"]=="ACQUIRED","SOURCE_REPLAY")
need(r["stages"]["nfl"]["winner_rows_readback"] is None,"UNKNOWN_MUST_NOT_BECOME_ZERO")
print("PINNED_READBACK_PASS",r["verified_winner_rows"],r["verified_paired_score_draws"])
