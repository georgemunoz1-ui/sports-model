"""Issue independently clocked research contracts alongside the pinned NFL winner card."""
import copy
import json
import math
import os
from contextlib import contextmanager
from zoneinfo import ZoneInfo
from pathlib import Path
from tempfile import TemporaryDirectory

from models.common import discrete_research as D
from scripts import canonical_results, daily_card_workflow as daily
from scripts import card_admission as gate
from scripts.recovery_capture import write_once

PRODUCTS = ("moneyline", "margin", "total")
SIDES = {"moneyline": "HOME", "margin": "HOME", "total": "OVER"}
SETTLEMENT = "FULL_GAME_OT_REGULAR"


def encoded(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def quotes_for_event(native, captures, cutoff, *, paired=False, new_issue=False):
    """Require provider regular-season identity, both team codes and exact kickoff."""
    from pipelines.cards import forecast_review

    matches = []
    for eid, source in captures.items():
        game = source["event"]
        if daily.instant(game["date"]) != daily.instant(native["start_time_utc"]):
            continue
        comp = game["competitions"][0]
        teams = {t["homeAway"]: t for t in comp["competitors"]}
        if not all(canonical_results._team_matches(teams[s]["team"], native[s+"_team"], "NFL") for s in ("home","away")):
            continue
        year, week, *_ = native["event_id"].split("_")
        check((game["season"]["year"], game["season"]["type"], game["week"]["number"]) ==
              (int(year), 2, int(week)), "NFL_PROVIDER_WEEK_OR_PHASE")
        check(daily.instant(source["retrieved_at_utc"]) <= daily.instant(cutoff), "QUOTE_CAPTURE_AFTER_CUTOFF")
        provider_event = {**native, "event_id": "NFL:"+eid, "home_id": teams["home"]["id"], "away_id": teams["away"]["id"]}
        packet = forecast_review.scoreboard_context("nfl", {eid: source}, [provider_event])
        matches.append((eid, packet["events"].get("NFL:"+eid, [])))
    check(len(matches) == 1, "NFL_EXACT_PROVIDER_MATCH_REQUIRED")
    eid, quotes = matches[0]
    if paired:
        return [dict(q, provider_event_id=eid) for q in quotes]
    selected = {}
    from research.accuracy_v2.live_margin import ingest
    for provider in ({q["provider"] for q in quotes} if new_issue else ()):
        group = [q for q in quotes if q["provider"] == provider]
        ml = {q["side"]:q["american_odds"] for q in group if q["product"]=="moneyline"}
        spreads = [q["line"] for q in group if q["product"]=="margin" and q["side"]=="AWAY"]
        if set(ml)=={"HOME","AWAY"} and len(spreads)==1:
            def implied(price):
                return 100/(price+100) if price>0 else -price/(100-price)
            check(ingest(implied(ml["AWAY"]),implied(ml["HOME"]),spreads[0])=="OK",
                  "CONFLICT_UNRESOLVED")
    for product, side in SIDES.items():
        sides = ("OVER", "UNDER") if product == "total" else ("HOME", "AWAY")
        groups = {}
        for quote in quotes:
            if quote["product"] == product:
                groups.setdefault(quote["provider"], []).append(quote)
        for provider in sorted(groups):
            pair = groups[provider]
            if len(pair) != 2 or {q["side"] for q in pair} != set(sides):
                continue
            a, b = pair
            if product == "margin" and a["line"] != -b["line"] or product == "total" and a["line"] != b["line"]:
                continue
            q = next(q for q in pair if q["side"] == side)
            selected[product] = {**q, "provider_event_id": eid}
            break
    return selected


@contextmanager
def producer_environment(package_dir, seed_id):
    keys = {"NFL_CONTEXT_PACKAGE": str(package_dir/"event_package.json"),
            "SPORTS_RESEARCH_DRAW_OUTPUT": str(package_dir/"draws"), "NFL_WEEKLY_STATE_SEED_SHA256": seed_id}
    previous = {k: os.environ.get(k) for k in keys}
    try:
        os.environ.update(keys)
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def designation_child(package, event, cutoff, status, root, seed, quote):
    from models.nfl.contextual.model import load_artifact
    from pipelines.cards import forecast_review
    from pipelines.cards.adapters import nfl
    from scripts.generate_card_force import normalize
    from scripts.nfl_official_status import attach_capture, forecast_with_designations

    local = copy.deepcopy(package)
    packet = local["event_inputs"][event["event_id"]]
    # This version admits only the frozen designation-only scenario. The input package remains immutable.
    packet["context"].pop("weather", None)
    attach_capture(local, event, status/"weekly", root)
    model = load_artifact(nfl.DATA/"model_packed.json")
    state = {"model":model, "recovered":daily.read(nfl.DATA/"recovered_parameters.json"), "package":local, "cutoff":cutoff}
    with producer_environment(root, seed):
        row = normalize(event, forecast_with_designations(nfl, event, state, model_id=gate.COMBINED))
    created = daily.now().isoformat()
    card = {"league":"NFL", "as_of_utc":cutoff, "generated_at_utc":created, "forecasts":[row]}
    context = {"league":"nfl", "phase":"pregame", "events":{event["event_id"]:[quote]}}
    review = forecast_review.build(card, source_root=root, context=context)["rows"][0]
    gate.input_gate("nfl", row, review, root, True, cutoff=cutoff, issued_utc=created)
    check(len(review["contracts"]) == 1, "NFL_TOTAL_EXACT_CONTRACT_REQUIRED")
    law = review["products"]["total"]
    write_once(root/"selected_parent.json", encoded(row))
    write_once(root/"selected_law.json", encoded(law))
    return law, review["contracts"][0]["probabilities"], review["contracts"][0]["total_receipt"], review["total_location_check"]


def selected_product(row, product, quote, cutoff, native_review, state, event_dir):
    if product == "total":
        package, event, status, seed = state
        check(status is not None, "NFL_WEEKLY_STATUS_UNAVAILABLE")
        law, probabilities, child, location = designation_child(package, event, cutoff, status, event_dir, seed, quote)
        parent = {"model_id": gate.DESIGNATION_TOTAL, "run_id": child["selected_run_id"],
                  "distribution_sha256": law["distribution_sha256"], "provenance": law["provenance"],
                  "receipt": child, "total_location_check": location}
    else:
        details = row["diagnostics"]
        write_once(event_dir/"selected_parent.json", encoded(row))
        check(row["model_id"] == gate.QB_DIRECT and details["selected_arm"] == "qb", "NFL_WINNER_PARENT_REQUIRED")
        parent = {"model_id": row["model_id"], "run_id":details["identity"], "input_sha256":row["input_snapshot_hash"],
                  "fit_sha256":row["model_state_config_hash"], "row_sha256":D.digest(row)}
        if product == "margin":
            from pipelines.cards import forecast_review

            law = native_review["products"].get("margin")
            check(law is not None, "NFL_MARGIN_LAW_UNAVAILABLE:"+str(native_review.get("distribution_unavailable")))
            probabilities = forecast_review.score_contract(law, quote)
            write_once(event_dir/"selected_law.json", encoded(law))
            parent.update(model_id=law["model_id"], distribution_sha256=law["distribution_sha256"],
                          provenance=law["provenance"])
        else:
            from models.nfl.contextual.model import load_artifact
            from pipelines.cards.adapters import nfl

            fitted = load_artifact(nfl.DATA/"model_packed.json")
            check(D.digest(fitted) == row["model_state_config_hash"], "NFL_WINNER_FIT_BINDING")
            p = details["prediction"]["home_win"]
            tie = fitted["simulation_v2"]["tie_rate"]
            check(0 <= p <= 1 and 0 <= tie < 1, "NFL_WINNER_TIE_REFUND_LAW")
            probabilities = {"win":p*(1-tie), "push":tie, "loss":(1-p)*(1-tie)}
            parent.update(native_decisive_home=p, fitted_tie_rate=tie)
    return parent, {k:probabilities[k] for k in ("win","push","loss")}


def product_key(receipt):
    return D.digest({k:receipt[k] for k in ("league","event_id","product","source","terms")})


def issue(row, product, quote, cutoff, parent, probabilities, issued, source):
    terms = {"period":SETTLEMENT, "side":SIDES[product], "line":quote["line"],
             "push_policy":"STAKE_REFUNDED", "decisive_scoring":"EXCLUDE_PUSH"}
    r = {"schema":"nfl.research_contract.v1","league":"NFL","event_id":row["event_id"],
         "home_team":row["home_team"], "away_team":row["away_team"], "start_time_utc":row["start_time_utc"],
         "product":product, "terms":terms,"source":{**source, "provider":quote["provider"], "procedure":parent["model_id"]},
         "input_cutoff_utc":cutoff,"issued_utc":issued, "model_parent":parent,
         "probabilities":probabilities,"quote":quote, "close_source":"retrieval_only" if not quote["observed"] else "missing",
         "clv":None,"sportsbook_terms_verified":False,"certified_calibration_eligible":False,
         "action_authority":False,"official_units":0}
    r["product_key"] = product_key(r)
    validate(r)
    return r


def validate(r):
    canonical_results._identity(r)
    check(r["schema"] == "nfl.research_contract.v1" and r["product_key"] == product_key(r)
          and r["action_authority"] is False and r["official_units"] == 0, "NFL_PRODUCT_IDENTITY")
    product, q, terms = r["product"], r["quote"], r["terms"]
    check(r["source"]["procedure"] == r["model_parent"]["model_id"] and r["league"] == "NFL"
          and bool(q["provider"]) and r["source"]["provider"] == q["provider"]
          and q["product"] == product and q["side"] == terms["side"] == SIDES[product]
          and q["line"] == terms["line"] and q["settlement"] == terms["period"] == SETTLEMENT
          and type(q["american_odds"]) is int and abs(q["american_odds"]) >= 100
          and terms["push_policy"] == "STAKE_REFUNDED" and terms["decisive_scoring"] == "EXCLUDE_PUSH",
          "NFL_PRODUCT_SETTLEMENT")
    if product == "moneyline":
        check(terms["line"] is None, "NFL_MONEYLINE_HAS_LINE")
    else:
        line = D.finite(terms["line"])
        check(line*2 == round(line*2) and (product != "total" or line >= 0), "NFL_PRODUCT_LINE")
    check((q["home"],q["away"],daily.instant(q["event_start"])) ==
          (r["home_team"],r["away_team"],daily.instant(r["start_time_utc"])), "NFL_QUOTE_EVENT")
    D.source_hash(q["source_sha256"])
    check(daily.instant(q["retrieved"]) <= daily.instant(r["input_cutoff_utc"]) <= daily.instant(r["issued_utc"])
          < daily.instant(r["start_time_utc"]), "NFL_PRODUCT_ISSUANCE_CLOCK")
    check((q["observed"] is None and q["clock_basis"] == "RETRIEVAL_ONLY" and r["close_source"] == "retrieval_only")
          or (q["observed"] is not None and daily.instant(q["observed"]) <= daily.instant(q["retrieved"])), "NFL_QUOTE_CLOCK")
    p = r["probabilities"]
    check(set(p) == {"win","push","loss"} and all(0 <= D.finite(v) <= 1 for v in p.values())
          and math.isclose(sum(p.values()),1,abs_tol=1e-10), "NFL_PRODUCT_MASS")
    check(r["clv"] is None and r["sportsbook_terms_verified"] is False and r["certified_calibration_eligible"] is False, "NFL_PRODUCT_RESEARCH_ONLY")


def receipt_path(root, key):
    D.source_hash(key)
    return root/"receipts"/(key+".json")


def readback(root, ref):
    path = receipt_path(root, ref["product_key"])
    check(daily.digest(path) == ref["receipt_sha256"], "NFL_PRODUCT_READBACK")
    r = daily.read(path)
    validate(r)
    check((r["product_key"],r["event_id"],r["product"]) == (ref["product_key"],ref["event_id"],ref["product"]),
          "NFL_PRODUCT_INDEX_MISMATCH")
    return r


def commit_product(root, r, evidence, binding):
    key = r["product_key"]
    folder = root/"commits"/key
    folder.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder.parent, prefix=".pending-") as temp:
        work = Path(temp)/"product"
        work.mkdir()
        write_once(work/"receipt.json", encoded(r))
        ref = {"event_id":r["event_id"], "product":r["product"], "product_key":key,
               "receipt_sha256":daily.digest(work/"receipt.json")}
        write_once(work/"commit.json", encoded({"binding":binding,"ref":ref,"evidence":evidence}))
        work.rename(folder)
    return ref


def restore_commit(folder, root, binding):
    rec = daily.read(folder/"commit.json")
    check(rec["binding"] == binding and folder.name == rec["ref"]["product_key"], "NFL_PRODUCT_RESUME_BINDING")
    raw = (folder/"receipt.json").read_bytes()
    check(daily.digest(folder/"receipt.json") == rec["ref"]["receipt_sha256"], "NFL_PRODUCT_CHECKPOINT_HASH")
    for rel, sha in rec["evidence"].items():
        p = daily.inside(folder.parent.parent, rel)
        check(daily.digest(p) == sha, "NFL_PRODUCT_EVIDENCE_HASH")
        write_once(root/rel,p.read_bytes())
    write_once(receipt_path(root,folder.name),raw)
    readback(root,rec["ref"])
    if folder.parent.parent != root:
        copied = commit_product(root, daily.read(folder/"receipt.json"), rec["evidence"], binding)
        check(copied == rec["ref"], "NFL_RESTORED_RECEIPT_ENCODING")
    return rec["ref"]


def status_directory(inputs, day):
    status = inputs.parent.parent/"official-status"
    if not (status/"capture_result.json").is_file():
        return None
    daily.verify_manifest(status,"stage_manifest.json")
    report = daily.read(status/"capture_result.json")
    if report["status"] != "CAPTURED_SOURCE_ONLY":
        return None
    check(report["date"] == day and report["run_id"] == os.environ["GITHUB_RUN_ID"]
          and report["run_attempt"] == os.environ["GITHUB_RUN_ATTEMPT"]
          and report["source_code_sha"] == os.environ["GITHUB_SHA"]
          and report["operational_stage_manifest_sha256"] == daily.digest(inputs.parent/"stage_manifest.json"),
          "NFL_STATUS_STAGE_BINDING")
    return status


def _daily_events(package, day, card):
    """Keep the weekly package intact. Require native and Pacific day agreement."""
    events, seen = {}, set()
    for event in package["events"]:
        key = event["event_id"]
        check(isinstance(key, str) and key and key not in seen, "NFL_WEEKLY_EVENT_ID")
        seen.add(key)
        pt_day = daily.instant(event["start_time_utc"]).astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()
        check((event["gameday"] == day) == (pt_day == day), "NFL_PRODUCT_DATE_CONFLICT")
        if pt_day == day:
            events[key] = event
    card_ids = [r["event_id"] for r in card["forecasts"]]
    check(events and len(set(card_ids)) == len(card_ids) and set(card_ids) <= events.keys(),
          "NFL_PRODUCT_DAY_CENSUS")
    return events


def build_stage(day, inputs, stage, card, qb_review, prior=None):
    root = stage/"nfl-products"
    root.mkdir()
    package_path = stage/"inference-checkpoints/session/event_package.json"
    head = daily.read(package_path.with_name("session.json"))
    package = daily.read(package_path)
    check(head["package_sha256"] == daily.digest(package_path) and
          daily.instant(head["as_of_utc"]) == daily.instant(card["as_of_utc"]), "NFL_PRODUCT_NATIVE_SESSION")
    events = _daily_events(package, day, card)
    review = {r["event_id"]:r for r in qb_review["rows"]}
    cutoff = card["as_of_utc"]
    operational = inputs/"operational"
    acquisition_error = None
    try:
        daily.verify_manifest(operational)
        _, captures = daily.captured_schedule(operational,"nfl",day,cutoff=daily.instant(cutoff))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        captures, acquisition_error = {}, str(exc)
    status_error = None
    try:
        status = status_directory(inputs,day)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        status, status_error = None, str(exc)
    binding = {"native_card_sha256":daily.digest(stage/"card/diagnostic_card.json"), "package_sha256":head["package_sha256"],
               "operational_manifest_sha256":daily.digest(operational/"manifest.json") if (operational/"manifest.json").is_file() else None, "code":os.environ["GITHUB_SHA"],
               "run":os.environ["GITHUB_RUN_ID"], "status_manifest":daily.digest(status/"stage_manifest.json") if status else None}
    source = {"repository":os.environ["GITHUB_REPOSITORY"]}
    records, holds = {}, []
    # Earlier registered receipts stay immutable. New contracts require the
    # independent, cutoff-bound weekly check on both sides.
    from research.accuracy_v2.hosted import personnel_gate
    personnel = daily.read(stage/"nfl-personnel.json")
    check(personnel["date"]==day and personnel["cutoff_utc"]==cutoff
          and personnel["action_authority"] is False, "NFL_PERSONNEL_BINDING")
    if prior is not None:
        for folder in sorted((prior/"nfl-products/commits").glob("*")):
            if folder.is_dir() and not folder.name.startswith("."):
                ref = restore_commit(folder,root,binding)
                key = (ref["event_id"], ref["product"])
                check(key[0] in events and key[1] in PRODUCTS and key not in records,
                      "NFL_RESUMED_PRODUCT_CENSUS")
                records[key] = ref
    for row in card["forecasts"]:
        if row["forecast_status"] != "FORECAST_GENERATED":
            continue
        event_id = row["event_id"]
        event = events[event_id]
        try:
            if acquisition_error is not None:
                raise ValueError(acquisition_error)
            quotes = quotes_for_event(event,captures,cutoff,new_issue=True)
            quote_error = None
        except (KeyError,ValueError,TypeError) as exc:
            quotes, quote_error = {}, str(exc)
        for product in PRODUCTS:
            if (event_id,product) in records:
                continue
            try:
                check(daily.now() < daily.instant(event["start_time_utc"]), "NFL_PRODUCT_ISSUE_AFTER_START")
                personnel_gate(personnel["events"][event_id], (row["away_team"],row["home_team"]))
                check(product in quotes, quote_error or "TWO_SIDED_EXACT_QUOTE_REQUIRED")
                if product == "total" and status_error:
                    raise ValueError(status_error)
                quote = quotes[product]
                work = root/"evidence"/event_id/product
                work.mkdir(parents=True, exist_ok=True)
                quote_source = operational/"raw"/(D.source_hash(quote["source_sha256"])+".json")
                check(daily.digest(quote_source) == quote["source_sha256"], "NFL_RAW_QUOTE_BYTES")
                quote_path = root/"quote-sources"/(quote["source_sha256"]+".json")
                write_once(quote_path,quote_source.read_bytes())
                state = (package,event,status,head["binding"]["seed_id"])
                parent, p = selected_product(row,product,quote,cutoff,review[event_id],state,work)
                receipt = issue(row,product,quote,cutoff,parent,p,daily.now().isoformat(),source)
                evidence = {str(x.relative_to(root)):daily.digest(x) for x in work.rglob("*") if x.is_file()}
                evidence[str(quote_path.relative_to(root))] = quote["source_sha256"]
                for filename in ("manifest.json", "report.json"):
                    path = root/"operational-source"/filename
                    write_once(path, (operational/filename).read_bytes())
                    evidence[str(path.relative_to(root))] = daily.digest(path)
                ref = commit_product(root,receipt,evidence,binding)
                records[(event_id,product)] = restore_commit(root/"commits"/ref["product_key"],root,binding)
            except (OSError,ValueError,KeyError,TypeError) as exc:
                holds.append({"event_id":event_id,"product":product,"reason":str(exc)})
    generated = {r["event_id"] for r in card["forecasts"] if r["forecast_status"] == "FORECAST_GENERATED"}
    for event_id in sorted(events.keys() - generated):
        for product in PRODUCTS:
            holds.append({"event_id":event_id, "product":product, "reason":"NFL_NATIVE_PARENT_UNAVAILABLE"})
    refs = list(records.values())
    daily.write(root/"index.json", {"schema":"nfl.scheduled_research_contracts.v1","binding":binding,"receipts":refs,
                                  "holds":holds,"action_authority":False,"full_product_coverage":bool(refs) and not holds})
    return {"nfl_product_index":"nfl-products/index.json","nfl_product_index_sha256":daily.digest(root/"index.json"),
            "nfl_product_count":len(refs),"nfl_held_product_count":len(holds)}


def rendered_products(root, stage, archive=None, *, verify_only=False, pending_files=None):
    if not stage.get("nfl_product_index"):
        return {}
    path = daily.inside(root,stage["nfl_product_index"])
    check(daily.digest(path) == stage["nfl_product_index_sha256"], "NFL_CONTRACT_BOARD_INDEX_HASH")
    index = daily.read(path)
    by_event = {}
    native = daily.read(root/"card/diagnostic_card.json")
    native_rows = {r["event_id"]:r for r in native["forecasts"] if r["forecast_status"] == "FORECAST_GENERATED"}
    check(index["binding"]["native_card_sha256"] == daily.digest(root/"card/diagnostic_card.json"), "NFL_BOARD_NATIVE_CARD")
    def archive_member(source, required_sha, relative):
        check(daily.digest(source) == required_sha, "NFL_CONTRACT_ARCHIVE_SOURCE")
        if pending_files is not None:
            pending_files.append((source, archive / relative, required_sha))
            return
        if not verify_only:
            write_once(archive/relative,source.read_bytes())
        check(daily.digest(daily.inside(archive,relative)) == required_sha, "NFL_CONTRACT_ARCHIVE_READBACK")
    for ref in index["receipts"]:
        r = readback(path.parent,ref)
        fields = {**ref, "model_id":r["source"]["procedure"],"issued_utc":r["issued_utc"],
                  "input_cutoff_utc":r["input_cutoff_utc"],"terms":r["terms"],
                  "probabilities":r["probabilities"],"quote":r["quote"],"close_source":r["close_source"]}
        if archive is not None:
            from scripts.nfl_product_registry import verify_product_evidence
            key = ref["product_key"]
            checkpoint = daily.read(path.parent/"commits"/key/"commit.json")
            check(checkpoint["ref"] == ref and checkpoint["binding"] == index["binding"], "NFL_BOARD_PRODUCT_COMMIT")
            verify_product_evidence(path.parent,checkpoint["evidence"],r,index["binding"],
                                    native_rows[r["event_id"]],native["as_of_utc"])
            fields["receipt_path"] = f"native/nfl/contracts/receipts/{key}.json"
            archive_member(receipt_path(path.parent,key),ref["receipt_sha256"],fields["receipt_path"])
            if r["product"] in {"margin","total"}:
                rel = f'evidence/{r["event_id"]}/{r["product"]}/selected_law.json'
                sha = checkpoint["evidence"][rel]
                fields.update(law_path=f"native/nfl/contracts/laws/{sha}.json", law_sha256=sha)
                archive_member(daily.inside(path.parent,rel),sha,fields["law_path"])
        if r["product"] == "total":
            selected = daily.read(daily.inside(path.parent, f'evidence/{r["event_id"]}/total/selected_parent.json'))
            team_sources = {t["normalized"]["sha256"]: t["source_url"] for t in selected["availability_execution"]["teams"]}
            consumed = r["model_parent"]["provenance"]
            fields["consumed_inputs"] = {**consumed, "observations": [
                {**obs, "source_url": team_sources[obs["observation_id"]]} for obs in consumed["observations"]]}
            fields["total_location_check"] = r["model_parent"]["total_location_check"]
        by_event.setdefault(r["event_id"],[]).append(fields)
    return by_event


def display_products(visible, refs, original=()):
    if not refs:
        return visible
    from scripts.quote_clock_counts import quote_counts
    def snapshot_key(q):
        return tuple(q.get(k) for k in ("product","side","line","settlement","provider","source_sha256","observed","retrieved","american_odds"))
    known = {snapshot_key(c["snapshot"]) for c in original}
    extra = quote_counts([{"snapshot":r["quote"]} for r in refs if snapshot_key(r["quote"]) not in known])
    visible = {**visible, "nfl_contract_receipts": refs, **{k:visible[k]+v for k,v in extra.items()}}
    for ref in refs:
        kind, terms, p = ref["product"], ref["terms"], ref["probabilities"]
        name = "Over" if kind == "total" else visible["home"]
        line = "" if kind == "moneyline" else f' {terms["line"]:+g}' if kind == "margin" else f' {terms["line"]:g}'
        label = (f'{name}{line} ({ref["quote"]["american_odds"]:+d}), {p["win"]:.1%} win, {p["push"]:.1%} push, '
                 f'{p["loss"]:.1%} loss; {terms["period"]}; research contract')
        if kind == "total" and ref["total_location_check"]["status"] == "REVIEW":
            label += f'; REVIEW: combined law minus QB direct {ref["total_location_check"]["law_minus_qb_points"]:+.2f} points'
        if kind == "moneyline":
            visible["model_favorite"] += " · Home contract: " + label
        else:
            visible["spread_forecast" if kind == "margin" else "total_forecast"] = label
    return visible


def build_joint_stage(day, inputs, stage, card):
    """Shadow only. No issuance, product-index mutation or inferred joint draws."""
    from research.accuracy_v2 import nfl_joint as joint
    from scripts.daily_nfl_recovery import verify_recovered_winner_scope

    cutoff = card["as_of_utc"]
    operational = inputs / "operational"
    card_path = stage / "card/diagnostic_card.json"
    personnel_path = stage / "nfl-personnel.json"
    schedule_path = stage / "schedule.json"
    rows = {r["event_id"]: r for r in card["forecasts"]}
    events = {key: r for key, r in rows.items()}
    personnel, results, errors = {}, {}, {}
    exceptions = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError)
    try:
        schedule = daily.read(schedule_path)
        census = {e["event_id"]: e for e in schedule["games"]}
        events.update(census)
        check(schedule["date"] == day and len(rows) == len(card["forecasts"])
              and len(census) == len(schedule["games"]) and rows.keys() <= census.keys(), "QB_CENSUS")
        native = daily.read(stage / "card/fresh_run_receipt.json")
        check(native["forecast_consumption_verified"] is True
              and native["card_sha256"] == daily.digest(card_path) and card == daily.read(card_path)
              and card["card_date"] == day and native["market_overlay_enabled"] is False
              and native["action_authority"] is False, "QB_NATIVE_RECEIPT")
        verify_recovered_winner_scope(card, native)
        report = daily.read(personnel_path)
        check(report["schema"] == "sports.nfl.personnel_evidence.v1" and report["date"] == day
              and report["cutoff_utc"] == cutoff and report["action_authority"] is False
              and report["events"].keys() == rows.keys(), "QB_PERSONNEL_SCOPE")
        personnel = report["events"]
        pool = joint.qb_pool()
        daily.verify_manifest(operational)
        _, captures = daily.captured_schedule(operational, "nfl", day, cutoff=daily.instant(cutoff))
    except exceptions as exc:
        errors["source"] = str(exc)
    for key, event in sorted(events.items()):
        evidence = personnel.get(key, {})
        if not isinstance(evidence, dict):
            evidence = {}
        out = results[key] = dict(event_id=key, model_id=joint.MODEL, status="HOLD",
                                  qualification="NO_PICK", action_authority=False,
                                  personnel_reasons=evidence.get("reasons", ["PERSONNEL_UNAVAILABLE"]),
                                  diagnostic_status="HOLD", markets={})
        try:
            check(not errors, errors.get("source"))
            row = rows.get(key)
            check(row and row["forecast_status"] == "FORECAST_GENERATED", "QB_PARENT_UNAVAILABLE")
            check(daily.instant(cutoff) <= daily.instant(card["generated_at_utc"])
                  <= daily.now() < daily.instant(event["start_time_utc"]), "QB_NOT_PREGAME")
            p = joint.validate_parent(row, event, cutoff)
            teams = evidence["teams"]
            check(evidence["weekly_verified"] is True, "QB_WEEKLY_UNVERIFIED")
            check(set(teams) == {event["home_team"],event["away_team"]}
                  and all(t["qb_linked"] is True and t["scheduled_qb_out"] is False
                          and t["scheduled_qb_inactive"] is not True and not t.get("inactive_qb_unresolved")
                          for t in teams.values()), "QB_UNLINKED_OR_INACTIVE")
            quotes = quotes_for_event(event, captures, cutoff, paired=True)
            pairs, comparison = joint.paired_quotes(quotes, event, cutoff, p["home_win"])
            quoted = list(pairs.values())
            sha = D.source_hash(quoted[0]["source_sha256"])
            check(daily.digest(operational/"raw"/(sha+".json")) == sha, "DK_SOURCE_DIGEST")
            out.update(comparison=comparison, quotes=quoted)
            settled = joint.settle(p, pool, pairs)
            created = daily.now()
            check(created < daily.instant(event["start_time_utc"]), "QB_CLOCK_CROSSED")
            out.update(**settled, diagnostic_status="AVAILABLE", computed_utc=created.isoformat(),
                       parent_identity=row["diagnostics"]["identity"], parent_sha256=D.digest(row),
                       input_sha256=row["input_snapshot_hash"], fit_sha256=row["model_state_config_hash"])
        except exceptions as exc:
            out["reason"] = str(exc)
    path = stage / "nfl-joint.json"
    daily.write(path, dict(schema="nfl.same_arm_shadow.v1", date=day, cutoff_utc=cutoff,
                           model_id=joint.MODEL, parent_model_id=joint.MODEL_ID,
                           native_card_sha256=daily.digest(card_path), pool_sha256=joint.POOL_SHA,
                           personnel_sha256=daily.digest(personnel_path) if personnel_path.exists() else None,
                           events=results, errors=errors, qualification="NO_PICK", market_overlay=False,
                           registration_eligible=False, publication_eligible=False, official_units=0,
                           predictive_validation="HOLD", action_authority=False,
                           injury_inputs_consumed=False, research_only=True))
    count = sum(r["diagnostic_status"] == "AVAILABLE" for r in results.values())
    return dict(nfl_joint_path=path.name, nfl_joint_sha256=daily.digest(path),
                nfl_joint_count=count, nfl_joint_hold_count=len(results)-count)
