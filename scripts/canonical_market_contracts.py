"""Enroll and settle exact priced research products alongside immutable native winners."""

import argparse
from collections import defaultdict
from functools import cache
import json
import math
import os
import shutil
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from models.common import discrete_research as D
from models.current import availability
from pipelines.cards.forecast_review import BINARY_SETTLEMENT, score_contract, scoreboard_context
from pipelines.cards.selection_integration import settle_target
from research.accuracy_v2 import candidate
from scripts import canonical_cbb, canonical_forecasts, canonical_results, daily_card_workflow as daily
from scripts.card_market_directions import market_cells
from scripts.card_summary_evidence import event_reviews
from scripts.register_mlb_calibration import registry_lock, utcnow


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def retain_quote_sources(stage, operational, sources):
    """Preserve the same authenticated scoreboard response used by scoreboard_context."""
    records = []
    for source in sources:
        sha = D.source_hash(source["raw_sha256"])
        destination = stage / "quote-sources" / (sha + ".json")
        canonical_cbb.freeze(daily.inside(operational, source["raw_path"]), destination)
        records.append({"url": source["url"], "sha256": sha, "file": destination.name,
                        "retrieved_at_utc": source["retrieved_at_utc"]})
    daily.write(stage / "quote-sources/sources.json", records)


def source_files(stage, league):
    if league == "cbb":
        base = stage / "inputs"
        records = [r for r in daily.read(base / "manifest.json")["entries"] if r["kind"] == "scoreboard"]
    else:
        base = stage / "quote-sources"
        records = daily.read(base / "sources.json")
    return {r["sha256"]: (r, daily.inside(base, r["file"])) for r in records}


def selected_quotes(league, row, review, cutoff):
    """Match the renderer's full-win direction. An unpriced side or tied direction stays held."""
    market_cells(league, row, review, True, cutoff)
    groups = defaultdict(dict)
    for item in review["contracts"]:
        q = item["snapshot"]
        if q["product"] not in ("margin", "total"):
            continue
        require(D.stamp(q["retrieved"]) <= D.stamp(cutoff), "QUOTE_AFTER_INPUT_CUTOFF")
        require(q["settlement"] == BINARY_SETTLEMENT[league], "UNSUPPORTED_SETTLEMENT")
        line = -q["line"] if q["product"] == "margin" and q["side"] == "AWAY" else q["line"]
        group = groups[(q["product"], q["provider"], line, q["source_sha256"], q["retrieved"], q["observed"])]
        require(q["side"] not in group, "DUPLICATE_QUOTED_SIDE")
        group[q["side"]] = q
    selected, held = [], []
    for (kind, provider, line, *_), group in groups.items():
        sides = ("HOME", "AWAY") if kind == "margin" else ("OVER", "UNDER")
        example = next(iter(group.values()))
        law = review["products"][kind]
        wins = [score_contract(law, {**example, "side": s, "line": -line if s == "AWAY" else line})["win"]
                for s in sides]
        q = group.get(sides[wins.index(max(wins))])
        if math.isclose(*wins, rel_tol=0, abs_tol=1e-14):
            reason = "NO_UNIQUE_MODEL_DIRECTION"
        elif not q or type(q.get("american_odds")) is not int:
            reason = "SELECTED_SIDE_WITHOUT_PRICE"
        else:
            selected.append(q)
            continue
        held.append({"product": kind, "provider": provider, "line": line, "reason": reason})
    for kind in ("margin", "total"):
        if not any(key[0] == kind for key in groups):
            reason = "NO_BOUND_QUOTED_LINE" if kind in review["products"] else "NO_ENROLLED_PRODUCT_LAW"
            held.append({"product": kind, "reason": reason})
    return selected, held


def raw_quote(q, league, row, source, path):
    sha = D.source_hash(q["source_sha256"])
    require(daily.digest(path) == source["sha256"] == sha and source["retrieved_at_utc"] == q["retrieved"]
            and source["url"].startswith(daily.SCHEDULE_BASE + canonical_results.ROUTES[league.upper()] + "/scoreboard?dates="),
            "UNVERIFIED_SCOREBOARD_SOURCE")
    pid = row["event_id"].split(":")[1]
    matches = [e for e in daily.read(path)["events"] if str(e["id"]) == pid]
    require(len(matches) == 1, "QUOTE_PROVIDER_EVENT_ID")
    if league == "cbb":
        snap = row["model_input_snapshot"]
        event = dict(row, home_id=snap["h"], away_id=snap["a"])
    else:
        event = row["availability_execution"]["packet"]["event"]
    records = scoreboard_context(league, {pid: {"event": matches[0], "source_sha256": sha,
                                "retrieved_at_utc": q["retrieved"]}}, [event])["events"]
    require(q in records.get(row["event_id"], []), "QUOTE_NOT_IN_SOURCE_BYTES")


def product_key(r):
    q = r["quote"]
    return D.digest({"event_id": r["event_id"], "product": q["product"], "model": r["model_id"],
                     "source": q["provider"], "repository": r["repository"], "side": q["side"],
                     "line": float(q["line"]) or 0.0, "settlement": q["settlement"], "push": "REFUND"})


def freeze_candidate(record, stamp):
    """Only version tokens carried by registered procedures can start a cohort."""
    model = record["model_id"]
    expected = {"CBB": canonical_cbb.MODEL, "NBA": availability.IDS["nba"], "NHL": availability.IDS["nhl"]}
    versions = [v for v in model.split(".") if v.startswith("v") and v[1:].isdigit()]
    if model != expected.get(record["league"]) or len(versions) != 1:
        return record
    frozen = candidate.freeze(record, stamp, versions[0])
    require({k: v for k, v in frozen.items() if k != "research_selection"} == record,
            "QUALIFICATION_CHANGED_CONTRACT")
    return frozen


def save_receipt(path, record, deadline):
    """Caller holds the registry lock. Install complete bytes only before the original deadline."""
    if path.exists():
        saved = daily.read(path)
        # An exact retry checks the original decision. Never stamp an old receipt.
        if "research_selection" in saved["contract"]:
            record = freeze_candidate(record, saved["registered_at_utc"])
        require(saved["contract"] == record and D.stamp(record["artifact_created_utc"]) <=
                D.stamp(saved["registered_at_utc"]) < D.stamp(deadline), "FIRST_CONTRACT_CONFLICT")
        return "existing"
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = utcnow()
    if D.stamp(stamp) >= D.stamp(deadline):
        return "late"
    require(D.stamp(stamp) >= D.stamp(record["artifact_created_utc"]), "ARTIFACT_AFTER_WRITER")
    record = freeze_candidate(record, stamp)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        try:
            json.dump({"contract": record, "registered_at_utc": stamp}, tmp, sort_keys=True, allow_nan=False)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
            if D.stamp(utcnow()) >= D.stamp(deadline):
                return "late"
            os.link(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    require(daily.read(path)["contract"] == record, "REGISTERED_CONTRACT_READBACK")
    if "research_selection" in record:
        require(D.stamp(utcnow()) < D.stamp(deadline), "QUALIFICATION_AFTER_DEADLINE")
        candidate.persist(path.parents[2], record, daily.digest(path))
    return "added"


def enroll(card_path, stage, artifact, context, canonical):
    card = daily.read(card_path)
    league = card["league"].lower()
    require(league in ("cbb", "nba", "nhl"), "UNSUPPORTED_MARKET_REGISTRY_LEAGUE")
    review_file = (stage if league == "cbb" else card_path.parent) / "forecast_review.json"
    require(review_file.is_file(), "PRICED_REVIEW_MISSING")
    review, packet_file = daily.read(review_file), stage / "forecast_review_inputs.json"
    packet = daily.read(packet_file)
    reviews = event_reviews(card, review)
    cutoff, issued = card["as_of_utc"], review["created_at_utc"]
    require(review["parent_input_cutoff_utc"] == cutoff and review["parent_writer_utc"] == card["generated_at_utc"]
            and daily.digest(packet_file) in review["context_packet_sha256"] and review["action_authority"] is False
            and D.stamp(cutoff) <= D.stamp(card["generated_at_utc"]) <= D.stamp(issued) <= D.stamp(artifact["created_at"]),
            "CONTRACT_REVIEW_CLOCK_OR_SOURCE")
    sources = source_files(stage, league)
    root = canonical / "market_products"
    result = {"added": [], "existing": [], "held": [], "readback_files": {}, "coverage": {}}
    card_sha = daily.digest(card_path)
    with registry_lock(canonical / "registry.json"):
        registry = daily.read(canonical / "registry.json")
        require(registry["schema"] == canonical_forecasts.SCHEMA, "PARENT_REGISTRY_SCHEMA")
        parents = {r["event_id"]: r for r in registry["forecasts"].values()
                   if r["league"].lower() == league and r["card_sha256"] == card_sha
                   and str(r["run_id"]) == str(context["run_id"]) and str(r["artifact"]["id"]) == str(artifact["id"])
                   and r["artifact"]["digest"] == artifact["digest"]}
        for row in card["forecasts"]:
            eid = row["event_id"]
            if row["forecast_status"] != "FORECAST_GENERATED":
                continue
            registered = result["coverage"][eid] = []
            def hold(detail):
                result["held"].append({"event_id": eid, **detail})
            parent = parents.get(eid)
            if not parent:
                hold({"product": "margin,total", "reason": "NO_MATCHING_REGISTERED_PARENT"})
                continue
            try:
                item = reviews[eid]
                require(parent["product"] == "home_win_binary" and parent["model_id"] == row["model_id"]
                        and parent["input_snapshot_hash"] == row["input_snapshot_hash"], "REGISTERED_PARENT_MISMATCH")
                deadline = row.get("pregame_cutoff_utc") or row["start_time_utc"]
                if D.stamp(issued) >= D.stamp(deadline) or item.get("timing") != "PRE_START":
                    hold({"product": "margin,total", "reason": "REVIEW_NOT_PREGAME"})
                    continue
                if league != "cbb":
                    if row["model_id"] != availability.IDS[league] or not parent.get("availability_product_evidence"):
                        hold({"product": "margin,total", "reason": "AVAILABILITY_CONSUMPTION_UNBOUND"})
                        continue
                    evidence = availability.load(canonical, parent["availability_product_evidence"])
                    require(evidence["margin_law"] == item["products"].get("margin") and
                            item["products"].keys() == {"margin"}, "AVAILABILITY_PRODUCT_LAW_BINDING")
                selected, held = selected_quotes(league, row, item, cutoff)
                for detail in held:
                    hold(detail)
                offers = []
                for q in selected:
                    require(q in packet["events"].get(eid, []), "QUOTE_NOT_IN_BOUND_PACKET")
                    source, path = sources[q["source_sha256"]]
                    raw_quote(q, league, row, source, path)
                    kind = q["product"]
                    law = item["products"][kind]
                    prob = score_contract(law, q)
                    require(not prob.get("half_win") and not prob.get("half_loss"), "SPLIT_SETTLEMENT_UNSUPPORTED")
                    if league != "cbb":
                        require(any(p.get("quote_sha256") == D.digest(q) and p["product"] == kind
                                    and p["probabilities"] == prob and p["feature_vector_sha256"] == row["input_snapshot_hash"]
                                    for p in evidence["published_products"]), "AVAILABILITY_QUOTE_UNBOUND")
                    source_list = stage / ("inputs/manifest.json" if league == "cbb" else "quote-sources/sources.json")
                    record = {"source_manifest_sha256": daily.digest(source_list), "schema": "canonical.priced_research_contract.v1", "league": league.upper(), "event_id": eid,
                              "home_team": row["home_team"], "away_team": row["away_team"], "start_time_utc": row["start_time_utc"],
                              "deadline_utc": deadline, "model_id": row["model_id"], "parent_receipt": parent["receipt_id"],
                              "feature_vector_sha256": row["input_snapshot_hash"], "model_state_sha256": row["model_state_config_hash"],
                              "card_sha256": card_sha, "law_sha256": law["distribution_sha256"], "quote": q,
                              "probabilities": {k: prob[k] for k in ("win", "loss", "push")}, "source_url": source["url"],
                              "input_cutoff_utc": cutoff, "review_issued_utc": issued, "artifact_created_utc": artifact["created_at"],
                              "review_sha256": daily.digest(review_file), "packet_sha256": daily.digest(packet_file),
                              "run_id": context["run_id"], "run_attempt": context["run_attempt"], "commit": context["source_sha"],
                              "repository": context["repository"], "artifact_id": artifact["id"], "artifact_digest": artifact["digest"],
                              "action_authority": False, "official_units": 0, "certified_calibration_eligible": False}
                    offers.append((product_key(record), record, path))
                # Two timestamps/prices offered for the same economic contract are ambiguous.
                require(len(offers) == len({key for key, _, _ in offers}), "AMBIGUOUS_CONTRACT_VINTAGE")
                for key, record, path in offers:
                    receipt_path = root / "receipts" / (key + ".json")
                    if not receipt_path.exists() and D.stamp(utcnow()) >= D.stamp(deadline):
                        hold({"product": record["quote"]["product"], "reason": "REGISTRATION_NOT_PREGAME"})
                        continue
                    proof = (path, review_file, packet_file, source_list)
                    for original in proof:
                        sha = daily.digest(original)
                        canonical_cbb.freeze(original, root / "sources" / (sha + ".json"))
                    status = save_receipt(receipt_path, record, deadline)
                    if status == "late":
                        hold({"product": record["quote"]["product"], "reason": "REGISTRATION_NOT_PREGAME"})
                        continue
                    result[status].append(key)
                    registered.append(record["quote"]["product"])
                    files = [receipt_path, *(root / "sources" / (daily.digest(p) + ".json") for p in proof)]
                    for f in files:
                        result["readback_files"][str(f.relative_to(canonical))] = daily.digest(f)
            except (KeyError, OSError, RuntimeError, ValueError, TypeError) as exc:
                hold({"product": "margin,total", "reason": type(exc).__name__ + ":" + str(exc)})
    return result


def settle(record, final):
    q = record["quote"]
    nhl = record["league"] == "NHL"
    require(final["score_period"] == "FULL_GAME" and final["status"] == "FINAL" and final["home_score"] != final["away_score"] and
            all(final[k] == record[k] for k in ("league", "event_id", "home_team", "away_team")) and
            D.stamp(final["start_time_utc"]) == D.stamp(record["start_time_utc"]) <= D.stamp(final["fetched_at_utc"])
            and final["provider_event_id"] == record["event_id"].split(":")[1] and
            q["settlement"] == BINARY_SETTLEMENT[record["league"].lower()] and
            final["settlement"] == ("FULL_GAME_PROVIDER_FINAL_INCLUDING_OT_AND_SO" if nhl else "FULL_GAME_INCLUDING_OVERTIME"),
            "CONTRACT_FINAL_IDENTITY_OR_TERMS")
    require(q["product"] in ("margin", "total") and q["side"] in (
            ("HOME", "AWAY") if q["product"] == "margin" else ("OVER", "UNDER")), "INVALID_SETTLEMENT_SIDE")
    target = {"product": "spread" if q["product"] == "margin" else "total", "side": q["side"].lower(), "line": q["line"],
              "period": "full_game", "settlement_rules_id": ("FULL_GAME_OT_SO_PLUS_ONE" if nhl else "FULL_GAME_OT") +
              "_single_stake_refund_v1"}
    outcome = settle_target(target, final["home_score"], final["away_score"], score_period=final["score_period"])
    p = record["probabilities"]
    decisive = p["win"] + p["loss"]
    brier = (p["win"] / decisive - int(outcome == "WIN")) ** 2 if outcome != "PUSH" and decisive else None
    return {"outcome": outcome, "brier_decisive": brier, "home_score": final["home_score"], "away_score": final["away_score"]}


def grade(canonical, observations):
    root = canonical / "market_products"
    results = {(r["league"], r["event_id"]): r for r in observations}
    require(len(results) == len(observations), "DUPLICATE_FINAL_EVENT_ID")
    report = {"added": [], "existing": [], "pending": [], "errors": [], "action_authority": False}
    verified = set()

    @cache
    def bound(folder, sha):
        path = folder / (D.source_hash(sha) + ".json")
        require(daily.digest(path) == sha, "REGISTERED_MARKET_CONTENT_HASH")
        return daily.read(path)

    @cache
    def stage_rows(card_sha, review_sha):
        card = bound(canonical / "cards", card_sha)
        review = bound(root / "sources", review_sha)
        return card, review, event_reviews(card, review), {row["event_id"]: row for row in card["forecasts"]}

    with registry_lock(canonical / "registry.json"):
        parents = daily.read(canonical / "registry.json")["forecasts"]
        grades = root / "grades.jsonl"
        ledger = canonical_forecasts.load_ledger(grades)
        existing = {g["grade_id"]: g for g in ledger}
        require(len(existing) == len(ledger), "DUPLICATE_CONTRACT_GRADE")
        additions = []
        for path in sorted((root / "receipts").glob("*.json")):
            saved = daily.read(path)
            r, key = saved["contract"], path.stem
            require(key == product_key(r) and D.stamp(r["artifact_created_utc"]) <= D.stamp(saved["registered_at_utc"])
                    < D.stamp(r["deadline_utc"]), "REGISTERED_CONTRACT_ID_OR_CLOCK")
            parent = parents[r["parent_receipt"]]
            require(parent["event_id"] == r["event_id"] and parent["card_sha256"] == r["card_sha256"] and
                    parent["artifact"]["digest"] == r["artifact_digest"], "REGISTERED_CONTRACT_PARENT")
            card, review, items, rows = stage_rows(r["card_sha256"], r["review_sha256"])
            eid, q, league = r["event_id"], r["quote"], r["league"].lower()
            row, item = rows[eid], items[eid]
            packet = bound(root / "sources", r["packet_sha256"])
            raw_index = bound(root / "sources", r["source_manifest_sha256"])
            sources = raw_index["entries"] if league == "cbb" else raw_index
            matches = [s for s in sources if s["sha256"] == q["source_sha256"] and s["url"] == r["source_url"]
                       and s["retrieved_at_utc"] == q["retrieved"]]
            require(matches and q in packet["events"][eid] and r["packet_sha256"] in review["context_packet_sha256"],
                    "REGISTERED_QUOTE_SOURCE_BINDING")
            raw_quote(q, league, row, matches[0], root / "sources" / (D.source_hash(q["source_sha256"]) + ".json"))
            selected, _ = selected_quotes(league, row, item, card["as_of_utc"])
            law = item["products"][q["product"]]
            probabilities = score_contract(law, q)
            require(r["schema"] == "canonical.priced_research_contract.v1" and r["action_authority"] is False
                    and r["official_units"] == 0 and r["certified_calibration_eligible"] is False
                    and q in selected and r["probabilities"] == {k: probabilities[k] for k in ("win", "loss", "push")}
                    and r["law_sha256"] == law["distribution_sha256"] and r["input_cutoff_utc"] == card["as_of_utc"]
                    and r["review_issued_utc"] == review["created_at_utc"]
                    and r["deadline_utc"] == (row.get("pregame_cutoff_utc") or row["start_time_utc"])
                    and all(r[k] == parent[k] for k in ("model_id", "home_team", "away_team", "start_time_utc", "league"))
                    and str(r["run_id"]) == str(parent["run_id"]) and str(r["artifact_id"]) == str(parent["artifact"]["id"])
                    and r["artifact_created_utc"] == parent["artifact"]["created_at"]
                    and r["model_state_sha256"] == parent["model_state_config_hash"]
                    and r["feature_vector_sha256"] == parent["input_snapshot_hash"], "REGISTERED_CONTRACT_REPLAY")
            if league != "cbb":
                evidence = availability.load(canonical, parent["availability_product_evidence"])
                require(law == evidence["margin_law"] and q in evidence["quoted_contracts"], "AVAILABILITY_QUOTE_UNBOUND")
            final = results.get((r["league"], r["event_id"]))
            if final is None or final["status"] != "FINAL":
                if final and final["status"] == "PENDING":
                    report["pending"].append(key)
                else:
                    report["errors"].append({"receipt": key, "reason": final["status"] if final else "MISSING_FINAL_LOOKUP"})
                continue
            fkey = (final["league"], final["event_id"])
            if fkey not in verified:
                canonical_results.verify_result_source(final)
                verified.add(fkey)
            g = {"grade_id": key, "receipt_sha256": daily.digest(path), "event_id": r["event_id"], "quote": r["quote"],
                 **settle(r, final), "action_authority": False}
            if key in existing:
                require(all(existing[key][k] == v for k, v in g.items()), "IMMUTABLE_CONTRACT_GRADE_CONFLICT")
                report["existing"].append(key)
            else:
                additions.append({**g, "result_source": final, "graded_at_utc": utcnow()})
                report["added"].append(key)
        if additions:
            # The existing append-only validator writes to a temporary copy first. A hard
            # interruption cannot leave a partial JSON line at the permanent ledger path.
            grades.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=grades.parent) as temp:
                prepared = Path(temp) / "grades.jsonl"
                if grades.exists():
                    shutil.copyfile(grades, prepared)
                canonical_forecasts.save_ledger(prepared, ledger + additions)
                os.replace(prepared, grades)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data/grading/canonical"))
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    result = grade(args.root, daily.read(args.results))
    daily.write(args.report, result)
    raise SystemExit(2 if result["errors"] else 0)
