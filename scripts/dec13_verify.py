"""Single-date hosted research successor. Retain independent original cutoffs and real issuance clocks."""
from pathlib import Path
import os, traceback
from scripts.daily_nfl_recovery import bind_product_runtime
binding_record=bind_product_runtime("nfl-research")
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
expected={'2026_14_ATL_CLE': 'c0669ff9cc75bcc52eec8c64241307a3de3f884aaa314b405a998769e1f63836', '2026_14_CHI_MIA': '3f4bba7c806bf43ec5de55a4a7ea12ce1bc763a65e6149b933eff4e761f101a6', '2026_14_DEN_NYJ': 'b1a3dd6c4c9913ad11d2525cdf92d7666ebaaa46d09a9380a3a589d4bfd34f74', '2026_14_HOU_WAS': '12cff4d2f8022b5398437ecbc2b087c93fa14511dc51befa956ef473ee24b2af', '2026_14_IND_PHI': '828e998ebd6151649694b2d5f36bf306699ead978337f3f7ec319d0b4c18bcaa', '2026_14_KC_CIN': 'NFL_AFFIRMATIVE_EMPTY_FITTED_ADAPTER_REQUIRED:CIN', '2026_14_NO_CAR': '307b9bcc9d48de66b0a608b36326d6d73e60c1b6acfdbb71c8a81c8b901d0c6a', '2026_14_TB_BAL': 'c5c658fbef4b76df722d4742fa6e6fb2f81bae0c9f0c95d740aad52d04ba2db8', '2026_14_TEN_DET': '306b0957aaf2bf98f901ba407e396a8c4ca5cebb0320888f5988b2cf77ba1d97', '2026_14_LAC_LV': '9e693a09c4a95e0da4e0767735669161b97db339c3bc29e6fc670c457d46e7b9', '2026_14_LA_SF': '4725b2de45b4a2490343fe74fb33c8e9da0ebf8e72a948ee761430dc5b8abf31', '2026_14_NYG_SEA': '2c2ac271b06b2557716536de52a997bbb8daaff8b9900a771427bdd5fd6e5242', '2026_14_BUF_GB': 'NFL_REPORT_EDITION_STALE'}
assert p.scheduled_ids(events,"2026-12-13")==scheduled==set(expected)
observed={}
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
        observed[eid]=parent["distribution_sha256"]
    except Exception as exc:
        traceback.print_exc()
        observed[eid]=str(exc)
    print(eid,observed[eid],expected[eid],flush=True)
comparisons={k:dict(expected=expected[k],observed=v,match=v==expected[k]) for k,v in observed.items()}
d.write(Path("comparison-"+os.environ["SHARD"]+".json"),dict(comparisons=comparisons,product_runtime=binding_record,
        original=binding,verified_commit=os.environ["GITHUB_SHA"],run=os.environ["GITHUB_RUN_ID"],
        cutoff=cutoff,action_authority=False))
assert comparisons and all(r["match"] for r in comparisons.values())
