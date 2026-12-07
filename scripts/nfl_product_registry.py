"""Append-only registration and independent settlement of issued NFL research contracts."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import canonical_results
from scripts import daily_card_workflow as daily
from scripts.nfl_contract_products import check, encoded, readback, receipt_path
from scripts.recovery_capture import write_once
from scripts.register_mlb_calibration import atomic_json, registry_lock


def read_registry(root):
    path = root/"registry.json"
    if not path.exists():
        return {}
    doc = daily.read(path)
    check(doc["schema"] == "nfl.contract_registry.v1", "NFL_PRODUCT_REGISTRY_SCHEMA")
    return doc["products"]


def enroll(stage, stage_receipt, artifact, context, canonical):
    index_path = daily.inside(stage, stage_receipt["nfl_product_index"])
    check(daily.digest(index_path) == stage_receipt["nfl_product_index_sha256"], "NFL_REGISTRATION_INDEX_HASH")
    index = daily.read(index_path)
    binding = index["binding"]
    check(index["schema"] == "nfl.scheduled_research_contracts.v1" and index["action_authority"] is False and
          binding["run"] == str(context["run_id"]) and binding["code"] == context["source_sha"] and
          binding["native_card_sha256"] == stage_receipt["card_sha256"] and
          len({r["product_key"] for r in index["receipts"]}) == len(index["receipts"]), "NFL_PRODUCT_SOURCE_STAGE")
    canonical = canonical/"nfl_products"
    source_dir = index_path.parent
    added, existing, held, read_files = [], [], [], {}
    with registry_lock(canonical/"registry.json"):
        products = read_registry(canonical)
        candidates = []
        for ref in index["receipts"]:
            key = ref["product_key"]
            r = readback(source_dir,ref)
            check(r["source"]["repository"] == context["repository"] and
                  daily.instant(r["issued_utc"]) <= daily.instant(artifact["created_at"]), "NFL_PRODUCT_SOURCE_CHRONOLOGY")
            current = products.get(key)
            if current:
                first = readback(canonical,current["ref"])
                check(first["terms"] == r["terms"] and first["source"] == r["source"], "NFL_PRODUCT_KEY_CONFLICT")
                if current["ref"]["receipt_sha256"] != ref["receipt_sha256"]:
                    held.append({**ref,"reason":"FIRST_REGISTERED_CONTRACT_RETAINED"})
                else:
                    existing.append(key)
                continue
            if daily.now() >= daily.instant(r["start_time_utc"]):
                held.append({**ref,"reason":"REGISTRATION_NOT_PREGAME"})
                continue
            checkpoint = daily.read(daily.inside(source_dir,"commits/"+key+"/commit.json"))
            check(checkpoint["ref"] == ref and checkpoint["binding"] == binding,"NFL_PRODUCT_REGISTRATION_CHECKPOINT")
            # Preserve evidence from the verified GitHub archive before making a registry entry visible.
            for rel,sha in checkpoint["evidence"].items():
                path = daily.inside(source_dir,rel)
                check(daily.digest(path) == sha, "NFL_PRODUCT_REGISTRATION_EVIDENCE")
                write_once(canonical/"sources"/sha, path.read_bytes())
            candidates.append((ref,r,checkpoint["evidence"]))
        registered = daily.now().isoformat()
        for ref,r,evidence in candidates:
            key = ref["product_key"]
            if daily.instant(registered) >= daily.instant(r["start_time_utc"]):
                held.append({**ref,"reason":"REGISTRATION_NOT_PREGAME"})
                continue
            check(daily.instant(artifact["created_at"]) <= daily.instant(registered), "NFL_PRODUCT_ARTIFACT_FROM_FUTURE")
            write_once(receipt_path(canonical,key),receipt_path(source_dir,key).read_bytes())
            products[key] = {"ref":ref, "artifact_id":artifact["id"], "artifact_digest":artifact["digest"],
                             "run_id":context["run_id"],"code_sha":context["source_sha"],
                             "registered_at_utc":registered,"evidence":evidence}
            added.append(key)
        if added:
            atomic_json(canonical/"registry.json",{"schema":"nfl.contract_registry.v1","products":products})
        # Reopen persisted membership, receipt bytes and source evidence, including exact retries.
        reopened = read_registry(canonical)
        for key in added+existing:
            entry = reopened[key]
            readback(canonical,entry["ref"])
            read_files[f"nfl_products/receipts/{key}.json"] = entry["ref"]["receipt_sha256"]
            for sha in entry["evidence"].values():
                check(daily.digest(canonical/"sources"/sha) == sha, "NFL_REGISTERED_SOURCE_READBACK")
                read_files[f"nfl_products/sources/{sha}"] = sha
        if reopened:
            read_files["nfl_products/registry.json"] = daily.digest(canonical/"registry.json")
    return {"added":added,"existing":existing,"held":held, "issued_holds":index["holds"],"readback_files":read_files}


def settle(r, final):
    check(r["event_id"] == final["event_id"] and final["league"] == "NFL"
          and (r["home_team"],r["away_team"]) == (final["home_team"],final["away_team"])
          and daily.instant(r["start_time_utc"]) == daily.instant(final["start_time_utc"])
          and final["score_period"] == "FULL_GAME" and final["settlement"] == "FULL_GAME_INCLUDING_OVERTIME",
          "NFL_PRODUCT_FINAL_IDENTITY")
    home,away = final["home_score"],final["away_score"]
    check(all(type(x) is int and x >= 0 for x in (home,away)), "NFL_FINAL_SCORE")
    kind,line = r["product"],r["terms"]["line"]
    diff = home-away if kind == "moneyline" else home-away+line if kind == "margin" else home+away-line
    result = "win" if diff > 0 else "loss" if diff < 0 else "push"
    mass = r["probabilities"]
    decisive = mass["win"]+mass["loss"]
    return {"outcome":result,"home_score":home,"away_score":away, "refunded":result=="push",
            "decisive_brier":None if result=="push" or decisive==0 else (mass["win"]/decisive-int(result=="win"))**2,
            "three_class_brier":sum((p-int(result==k))**2 for k,p in mass.items())}


def grade(canonical, observations):
    root = canonical/"nfl_products"
    results = {r["event_id"]:r for r in observations}
    check(len(results) == len(observations),"DUPLICATE_NFL_RESULT")
    added,existing,holds = [],[],[]
    with registry_lock(root/"registry.json"):
        for key,entry in read_registry(root).items():
            r = readback(root,entry["ref"])
            final = results.get(r["event_id"])
            if not final or final["status"] != "FINAL":
                holds.append({"product_key":key, "reason":final.get("reason",final["status"]) if final else "MISSING_RESULT"})
                continue
            canonical_results.verify_result_source(final)
            check(final["provider_event_id"] == r["quote"]["provider_event_id"], "NFL_RESULT_PROVIDER_ID_MISMATCH")
            raw = json.loads(Path(final["raw_path"]).read_bytes())
            events = [e for e in raw["events"] if str(e.get("id")) == final["provider_event_id"]]
            check(len(events)==1 and events[0]["season"]["type"]==2,"NFL_PRODUCT_REGULAR_SEASON_REQUIRED")
            value = settle(r,final)
            path = root/"grades"/(key+".json")
            subject = {"product_key":key,"receipt_sha256":entry["ref"]["receipt_sha256"],"event_id":r["event_id"],
                       "product":r["product"], "terms":r["terms"],"settled":value,"action_authority":False}
            if path.exists():
                old = daily.read(path)
                check(all(old.get(k)==v for k,v in subject.items()), "NFL_CONTRACT_GRADE_CONFLICT")
                existing.append(key)
            else:
                write_once(path,encoded({**subject,"graded_utc":daily.now().isoformat(),"source_sha256":final["source_sha256"],
                                         "source_url":final["source_url"],"fetched_at_utc":final["fetched_at_utc"]}))
                added.append(key)
    return {"added":added,"existing":existing,"holds":holds,"action_authority":False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=Path("data/grading/canonical"))
    p.add_argument("--output",required=True,type=Path)
    args = p.parse_args()
    path = args.root/"nfl_products"
    events = {}
    for entry in read_registry(path).values():
        r = readback(path,entry["ref"])
        events[r["event_id"]] = canonical_results._identity(r)
    observations = canonical_results.acquire_results(events.values(),args.output)
    result = grade(args.root,observations)
    daily.write(args.output/"contract-grading.json",result)
    if any(row["status"] == "BLOCKED" for row in observations):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
