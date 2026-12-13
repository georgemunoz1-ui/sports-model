"""Single-date hosted research successor. Retain independent original cutoffs and real issuance clocks."""
from pathlib import Path
import os, traceback
from scripts import nfl_contract_products as p
from scripts import daily_card_workflow as d
from scripts.daily_nfl_recovery import CODE_PINS, WEEK12_SEED_ID
from models.nfl.contextual.weekly_state import code_identity

base = Path("artifact")
status = Path("official-status")
op = Path("inputs/2026-12-13/operational")
out = Path("successor")
out.mkdir()
assert code_identity()==CODE_PINS
for folder in [base,status,Path("inputs")]:
    d.verify_manifest(folder,"stage_manifest.json")
session=base/"inference-checkpoints/session"
native=base/"card/diagnostic_card.json"
idx=d.read(base/"nfl-products/index.json")
binding=idx["binding"]
header=d.read(session/"session.json")
package=d.read(session/"event_package.json")
card=d.read(native)
cutoff=card["as_of_utc"]
assert d.instant(cutoff)==d.instant(header["as_of_utc"])
assert d.digest(native)==binding["native_card_sha256"]
assert d.digest(session/"event_package.json")==header["package_sha256"]==binding["package_sha256"]
assert d.digest(status/"stage_manifest.json")==binding["status_manifest"]
assert d.digest(op/"manifest.json")==binding["operational_manifest_sha256"]
assert binding["run"]=="49090234978" and header["binding"]["seed_id"]==WEEK12_SEED_ID
assert d.read(status/"capture_result.json")["operational_stage_manifest_sha256"]==d.digest(Path("inputs/stage_manifest.json"))
_,captures=d.captured_schedule(op,"nfl","2026-12-13",d.instant(cutoff))
events={e["event_id"]:e for e in package["events"]}
scheduled={e["event_id"] for e in d.read(status/"capture_result.json")["scheduled_fixtures"]}
rows={r["event_id"]:r for r in card["forecasts"] if r["forecast_status"]=="FORECAST_GENERATED"}
assert len(rows)==13 and scheduled==set(rows)
bound=dict(parent=binding,code=os.environ["GITHUB_SHA"],run=os.environ["GITHUB_RUN_ID"],
           attempt=os.environ["GITHUB_RUN_ATTEMPT"],original_stage_sha256=d.digest(base/"stage_receipt.json"))
proof=dict(schema="research.total_successor.v1",binding=bound,receipts=[],holds=[],action_authority=False,canonical_registration=False)
for eid in sorted(rows)[int(os.environ["SHARD"])::4]:
    row,event=rows[eid],events[eid]
    print("Verifying",eid,flush=True)
    work=out/"evidence"/eid/"total"
    work.mkdir(parents=True)
    try:
        assert Path(package["event_inputs"][eid]["context"]["weekly_state"]["store"])==(base/"state").resolve()
        assert d.now()<d.instant(event["start_time_utc"])
        quote=p.quotes_for_event(event,captures,cutoff)["total"]
        source=op/"raw"/(quote["source_sha256"]+".json")
        assert d.digest(source)==quote["source_sha256"]
        parent,prob=p.selected_product(row,"total",quote,cutoff,None,(package,event,status,WEEK12_SEED_ID),work)
        receipt=p.issue(row,"total",quote,cutoff,parent,prob,d.now().isoformat(),{"repository":os.environ["GITHUB_REPOSITORY"]})
        evidence={str(x.relative_to(out)):d.digest(x) for x in work.rglob("*") if x.is_file()}
        ref=p.commit_product(out,receipt,evidence,bound)
        proof["receipts"].append(p.restore_commit(out/"commits"/ref["product_key"],out,bound))
    except Exception as exc:
        traceback.print_exc()
        proof["holds"].append(dict(event_id=eid,product="total",reason=str(exc)))
    d.write(out/("index-"+os.environ["SHARD"]+"-"+eid+".json"),proof)
    print(eid,len(proof["receipts"]),proof["holds"],flush=True)
d.write(out/("index-"+os.environ["SHARD"]+".json"),proof)
