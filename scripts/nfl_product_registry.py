"""Append-only registration and independent settlement of issued NFL research contracts."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import canonical_results
from scripts import daily_card_workflow as daily
from scripts.nfl_contract_products import check, encoded, readback, receipt_path, quotes_for_event
from models.common import discrete_research as D
from scripts.recovery_capture import write_once
from scripts.register_mlb_calibration import atomic_json, registry_lock


def read_registry(root):
    path = root/"registry.json"
    if not path.exists():
        return {}
    doc = daily.read(path)
    check(doc["schema"] == "nfl.contract_registry.v1", "NFL_PRODUCT_REGISTRY_SCHEMA")
    entries = doc["products"]
    check(all(k == v["ref"]["product_key"] for k,v in entries.items()), "NFL_PRODUCT_INDEX_KEY")
    return entries


def registered_receipt(root, ref):
    """Restore the event-keyed readback from the content committed by the registry transaction."""
    sha = D.source_hash(ref["receipt_sha256"])
    blob = root/"sources"/sha
    check(daily.digest(blob) == sha, "NFL_REGISTERED_RECEIPT_CONTENT")
    write_once(receipt_path(root,ref["product_key"]),blob.read_bytes())
    return readback(root,ref)


def verify_product_evidence(root, evidence, r, binding, native_row, cutoff):
    """Reparse the retained quote and price its exact terms from the retained parent."""
    from pipelines.cards import forecast_review
    from scripts import card_admission as gate
    event_id, product = r["event_id"], r["product"]
    folder = root/"evidence"/event_id/product
    def file(path):
        rel = str(path.relative_to(root))
        check(evidence.get(rel) == daily.digest(path), "NFL_REQUIRED_PRODUCT_EVIDENCE:" + rel)
        return daily.read(path)
    manifest = file(root/"operational-source/manifest.json")
    check(binding["operational_manifest_sha256"] == evidence["operational-source/manifest.json"],
          "NFL_CAPTURE_MANIFEST_BINDING")
    report = file(root/"operational-source/report.json")
    check(manifest["report.json"] == evidence["operational-source/report.json"], "NFL_CAPTURE_REPORT_BINDING")
    q = r["quote"]
    sha, pid = q["source_sha256"], q["provider_event_id"]
    body = file(root/"quote-sources"/(sha+".json"))
    check(evidence["quote-sources/"+sha+".json"] == sha, "NFL_RAW_PRICE_EVIDENCE")
    sources = [rec for rec in report["sources"] if rec.get("kind") == "schedule" and rec.get("league") == "nfl"
               and rec.get("status") == "CAPTURED" and rec.get("http_status") == 200
               and rec.get("raw_sha256") == sha and manifest.get(rec["raw_path"]) == sha
               and rec["url"].startswith(daily.SCHEDULE_BASE + daily.ROUTES["nfl"] + "/scoreboard?dates=")
               and rec["retrieved_at_utc"] == q["retrieved"]]
    matches = [e for e in body["events"] if str(e["id"]) == pid]
    check(sources and len(matches) == 1, "NFL_RAW_PRICE_SOURCE")
    capture = {pid: {"event":matches[0],"retrieved_at_utc":q["retrieved"],"source_sha256":sha}}
    check(quotes_for_event(native_row,capture,cutoff).get(product) == q, "NFL_RAW_QUOTE_REPLAY")
    parent = file(folder/"selected_parent.json")
    details = r["model_parent"]
    check(parent["event_id"] == native_row["event_id"] == event_id and
          daily.instant(r["input_cutoff_utc"]) == daily.instant(cutoff), "NFL_PARENT_EVENT_CUTOFF")
    if product == "total":
        law = gate.verify_nfl_total(parent, {}, folder, cutoff=cutoff, issued_utc=r["issued_utc"])
        local_law = file(folder/"selected_law.json")
        p = forecast_review.score_contract(law,q)
        original = details["receipt"]
        location = gate.total_location_check(parent["diagnostics"]["arms"]["qb"]["prediction"]["total_points"],
                                             parent["projected_total"])
        check(law == local_law and law["provenance"] == details["provenance"] and
              details["run_id"] == law["provenance"]["selected_run_id"] and
              details["model_id"] == law["model_id"] and details["distribution_sha256"] == law["distribution_sha256"] and
              details["total_location_check"] == location and daily.instant(cutoff) <= daily.instant(original["issued_utc"])
              <= daily.instant(r["issued_utc"]) and original == gate.total_contract_receipt(law,q,p,original["issued_utc"]),
              "NFL_TOTAL_PARENT_REPLAY")
        trace = parent["availability_execution"]
        required = [trace["runtime_context"], *(t[k] for t in trace["teams"] for k in ("source","receipt","normalized"))]
        check(all(evidence.get(str((folder/v["path"]).relative_to(root))) == v["sha256"] for v in required),
              "NFL_TOTAL_PERMANENT_INPUT_EVIDENCE")
    else:
        check(parent == native_row and parent["model_id"] == gate.QB_DIRECT and details["row_sha256"] == D.digest(parent)
              and details["input_sha256"] == parent["input_snapshot_hash"] and details["run_id"] == parent["diagnostics"]["identity"]
              and details["fit_sha256"] == parent["model_state_config_hash"], "NFL_QB_NATIVE_PARENT")
        if product == "margin":
            law = file(folder/"selected_law.json")
            D.validate(law)
            check(law["distribution_sha256"] == details["distribution_sha256"] and details["provenance"] == law["provenance"]
                  and details["model_id"] == law["model_id"] and
                  law["provenance"]["parent_forecast_sha256"] == D.digest(parent["diagnostics"]), "NFL_MARGIN_NATIVE_LAW")
            from models.common import margin_challenger
            from models.nfl.contextual import margin_distribution
            fit = margin_distribution.load_config(gate.ROOT/"data/nfl/qb_margin_full_support_v1/runtime.json")
            model = fit["model"]
            event, used_cutoff, start, mean, features = margin_distribution._forecast_scope(
                parent["diagnostics"], fit["config"], fit["parent_model"])
            check(used_cutoff == daily.instant(cutoff) and all(D.stamp(fit[k]["created_at_utc"]) <= used_cutoff
                  for k in ("config","model","evaluation")), "NFL_MARGIN_FIT_CUTOFF")
            scale = {k:(abs(mean) if k == "absolute_parent_margin" else D.finite(features[k]))
                     for k in (model["state"].get("scaling") or {}).get("features", [])}
            recomputed = margin_challenger.predict(model, mean=mean, event_id=event_id, cutoff=parent["diagnostics"]["cutoff_utc"],
                start_time_utc=event["start_time_utc"], parent_model_id=gate.QB_DIRECT, information_set=model["information_set"],
                parent_forecast_sha256=D.digest(parent["diagnostics"]), scale_features=scale)
            check(recomputed == law, "NFL_MARGIN_FITTED_LAW_REPLAY")
            p = forecast_review.score_contract(law,q)
        else:
            from pipelines.cards.adapters import nfl
            from models.nfl.contextual.model import load_artifact
            model = load_artifact(nfl.DATA/"model_packed.json")
            home = parent["diagnostics"]["prediction"]["home_win"]
            tie = model["simulation_v2"]["tie_rate"]
            check(D.digest(model) == details["fit_sha256"] and details["native_decisive_home"] == home and
                  details["fitted_tie_rate"] == tie, "NFL_NATIVE_WINNER_FIT")
            p = {"win":home*(1-tie),"push":tie,"loss":(1-home)*(1-tie)}
    check(r["probabilities"] == {k:p[k] for k in ("win","push","loss")}, "NFL_CONTRACT_PROBABILITY_REPLAY")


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
    native_path = stage/"card/diagnostic_card.json"
    check(daily.digest(native_path) == binding["native_card_sha256"], "NFL_PERMANENT_PARENT_CARD")
    card = daily.read(native_path)
    native = {r["event_id"]:r for r in card["forecasts"] if r.get("forecast_status") == "FORECAST_GENERATED"}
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
                first = registered_receipt(canonical,current["ref"])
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
            verify_product_evidence(source_dir,checkpoint["evidence"],r,binding,native[r["event_id"]],card["as_of_utc"])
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
            # Receipt bytes and evidence are immutable content; only the atomic membership update
            # chooses a product revision. A crash before it cannot occupy an event/product key.
            write_once(canonical/"sources"/ref["receipt_sha256"],receipt_path(source_dir,key).read_bytes())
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
            registered_receipt(canonical,entry["ref"])
            read_files["nfl_products/sources/"+entry["ref"]["receipt_sha256"]] = entry["ref"]["receipt_sha256"]
            read_files[f"nfl_products/receipts/{key}.json"] = entry["ref"]["receipt_sha256"]
            for sha in entry["evidence"].values():
                check(daily.digest(canonical/"sources"/sha) == sha, "NFL_REGISTERED_SOURCE_READBACK")
                read_files[f"nfl_products/sources/{sha}"] = sha
        if reopened:
            read_files["nfl_products/registry.json"] = daily.digest(canonical/"registry.json")
    resolved = set(added+existing)
    coverage = {}
    for ref in index["receipts"]:
        record = coverage.setdefault(ref["event_id"], {"issued":[], "registered":[], "holds":[]})
        record["issued"].append(ref["product"])
        if ref["product_key"] in resolved:
            record["registered"].append(ref["product"])
    for h in [*held, *index["holds"]]:
        coverage.setdefault(h["event_id"], {"issued":[], "registered":[], "holds":[]})["holds"].append(
            {"product":h["product"],"reason":h["reason"]})
    for summary in coverage.values():
        summary["complete"] = set(summary["registered"]) == {"moneyline","margin","total"} and not summary["holds"]
    status = "THREE_CONTRACTS_READ_BACK" if coverage and all(v["complete"] for v in coverage.values()) else "INCOMPLETE"
    return {"status":status,"coverage":coverage,"added":added,"existing":existing,"held":held,
            "issued_holds":index["holds"],"readback_files":read_files}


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
            r = registered_receipt(root,entry["ref"])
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
        r = registered_receipt(path,entry["ref"])
        events[r["event_id"]] = canonical_results._identity(r)
    observations = canonical_results.acquire_results(events.values(),args.output)
    result = grade(args.root,observations)
    acquisition = daily.read(args.output/"report.json")
    result.update(source_status=acquisition["status"],source_counts=acquisition["counts"],
                  request_error_count=len(acquisition["request_errors"]),
                  request_errors=acquisition["request_errors"])
    daily.write(args.output/"contract-grading.json",result)
    if acquisition["status"] != "COMPLETED":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
