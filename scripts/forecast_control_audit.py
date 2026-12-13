"""Read-only schedule and provenance checks for the daily forecast workflow."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlencode
from zipfile import ZipFile
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.quote_clock_counts import clock_class
from scripts.slate_research_monitor import enroll, gap_summary, prospective_cbb

REPO = "georgemunoz1-ui/sports-model"
ROOT = Path(__file__).resolve().parents[1]
PACIFIC = ZoneInfo("America/Los_Angeles")
UTC = timezone.utc


def instant(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return stamp


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def pages(endpoint, key):
    command = ["gh", "api", "--paginate", "--slurp", f"repos/{REPO}/{endpoint}"]
    result = json.loads(subprocess.check_output(command))
    return [row for page in result for row in page[key]]


def runs_between(first, last):
    params = {"branch": "main", "event": "schedule", "created": f"{first}..{last}", "per_page": 100}
    return pages("actions/workflows/daily-card.yml/runs?" + urlencode(params), "workflow_runs")


def slot(day):
    # Refuse a schedule we no longer know how to interpret.
    workflow = (ROOT / ".github/workflows/daily-card.yml").read_text()
    schedules = re.findall(r"^\s+- cron: ['\"]([^'\"]+)['\"]$", workflow, re.M)
    if len(schedules) != 1 or not re.fullmatch(r"\d+ \d+ \* \* \*", schedules[0]):
        raise ValueError("DAILY_WORKFLOW_FIXED_UTC_SLOT_REQUIRED")
    minute, hour, *_ = schedules[0].split()
    return datetime.combine(day, time(int(hour), int(minute)), UTC)


def watch(day, as_of, runs, grace_minutes):
    due = slot(day)
    if as_of.astimezone(PACIFIC).date() != day or grace_minutes < 0:
        raise ValueError("INVALID_OBSERVATION_WINDOW")
    # A job queued, dispatched for another purpose, or still in the future cannot prove a start.
    eligible = [r for r in runs if r["event"] == "schedule" and r["head_branch"] == "main"
                and r["status"] in ("in_progress", "completed") and r.get("run_started_at")
                and due <= instant(r["created_at"]) <= instant(r["run_started_at"]) <= as_of]
    deadline = due + timedelta(minutes=grace_minutes)
    first = min(eligible, key=lambda r: instant(r["run_started_at"]), default=None)
    timing = {"first_run_id": None, "created_at": None, "actual_start": None,
              "slot_to_creation_seconds": None, "creation_to_start_seconds": None}
    if first is None:
        state = "START_MISSING" if as_of >= deadline else "BEFORE_ALERT_DEADLINE"
    else:
        created = instant(first["created_at"])
        started = instant(first["run_started_at"])
        timing.update(first_run_id=first["id"], created_at=created.isoformat(),
                      actual_start=started.isoformat(),
                      slot_to_creation_seconds=(created - due).total_seconds(),
                      creation_to_start_seconds=(started - created).total_seconds())
        state = "START_LATE" if started > deadline else "START_OBSERVED"
    return {"day": day.isoformat(), "status": state, "as_of": as_of.isoformat(), "slot": due.isoformat(),
            "alert_deadline": deadline.isoformat(), **timing,
            "run_ids": [r["id"] for r in eligible], "forecast_or_capture_verified": False}


def read_member(z, manifest, name):
    raw = z.read(name)
    if sha(raw) != manifest[name]:
        raise ValueError(f"ARCHIVE_MEMBER_HASH_MISMATCH: {name}")
    return json.loads(raw)


def registered_nfl_contract(root, ref, event, run_id):
    key = ref["product_key"]
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise ValueError("INVALID_NFL_PRODUCT_KEY")
    file = root / "registry.json"
    if not file.is_file():
        return False
    entry = json.loads(file.read_bytes())["products"].get(key)
    if not entry or str(entry["run_id"]) != str(run_id):
        return False
    record = root / "receipts" / (key + ".json")
    if not record.is_file():
        return False
    raw = record.read_bytes()
    if sha(raw) != ref["receipt_sha256"] or entry["ref"]["receipt_sha256"] != ref["receipt_sha256"]:
        raise ValueError("NFL_REGISTRY_AND_BOARD_HASH_MISMATCH")
    data = json.loads(raw)
    if (data["event_id"] != event or any(data[k] != ref[k] for k in
            ("product_key", "product", "terms", "quote", "probabilities", "input_cutoff_utc", "issued_utc"))
            or data["source"]["procedure"] != ref["model_id"]):
        raise ValueError("NFL_RENDERED_CONTRACT_DIFFERS_FROM_RECEIPT")
    return True


def audit(archive, registry, run_id, source_archive=None, product_root=None):
    """Count disclosures per visible pregame winner and exact quoted contract side."""
    entries = registry["forecasts"]
    indexed = {}
    for key, receipt in entries.items():
        if key != receipt["receipt_id"]:
            raise ValueError("REGISTRY_KEY_MISMATCH")
        if str(receipt["run_id"]) == str(run_id):
            indexed.setdefault((receipt["event_id"], receipt["product"]), []).append(receipt)
    raw_hashes = set()
    if source_archive is not None:
        with ZipFile(source_archive) as sources:
            for name in sources.namelist():
                if name.endswith("/") or "/raw/" not in ("/" + name):
                    continue
                with sources.open(name) as stream:
                    raw_hashes.add(hashlib.file_digest(stream, "sha256").hexdigest())
    findings = []
    with ZipFile(archive) as z:
        if len(z.namelist()) != len(set(z.namelist())):
            raise ValueError("DUPLICATE_ARCHIVE_MEMBER")
        manifest = json.loads(z.read("manifest.json"))
        board = read_member(z, manifest, "board.json")
        report = read_member(z, manifest, "report.json")
        if report.get("schema") != "sports.daily_card_aggregate.v1" or report.get("board_rows") != len(board):
            raise ValueError("BOARD_SCHEMA_OR_COUNT_MISMATCH")
        reviews = {}
        seen = set()
        for row in board:
            if not isinstance(row["verified_pregame"], bool):
                raise ValueError("INVALID_PREGAME_INDICATOR")
            if not row["verified_pregame"]:
                continue
            event = row["event_id"]
            if event in seen:
                raise ValueError("DUPLICATE_PREGAME_EVENT")
            seen.add(event)
            path = row.get("forecast_review")
            if path and path not in reviews:
                doc = read_member(z, manifest, path)
                mapped = {x["event_id"]: x for x in doc["rows"]}
                if len(mapped) != len(doc["rows"]):
                    raise ValueError("DUPLICATE_REVIEW_EVENT")
                reviews[path] = doc, mapped
            doc, mapped = reviews.get(path, ({}, {}))
            parent = mapped.get(event, {})
            issue = doc.get("parent_writer_utc")
            cutoff = doc.get("parent_input_cutoff_utc")
            common = []
            if not (issue and cutoff and instant(cutoff) <= instant(issue) < instant(row["start_utc"])):
                common.append("MODEL_CLOCK_UNVERIFIED")
            if not row.get("model_id") or parent.get("model_id") != row["model_id"]:
                common.append("MODEL_VERSION_UNVERIFIED")
            win_gaps = list(common)
            winner_receipts = [r for r in indexed.get((event, "home_win_binary"), [])
                               if r["model_id"] == row.get("model_id") and
                               r["output_hash"] == parent.get("parent_row_sha256") and
                               (r["away_team"], r["home_team"]) == (row["away"], row["home"]) and
                               instant(r["start_time_utc"]) == instant(row["start_utc"])]
            if len(winner_receipts) != 1:
                win_gaps.append("EXACT_WINNER_RECEIPT_UNVERIFIED")
            else:
                receipt = winner_receipts[0]
                side = row.get("winner")
                probability = receipt["probabilities"]["analytic"]
                if side not in (row["home"], row["away"]) or abs(
                        (probability if side == row["home"] else 1 - probability) -
                        float(row["winner_probability"])) > 1e-9:
                    win_gaps.append("RENDERED_WINNER_RECEIPT_MISMATCH")
                if not receipt.get("tie_policy") or not receipt.get("input_snapshot_hash"):
                    win_gaps.append("REGISTERED_TERMS_OR_INPUT_HASH_MISSING")
            binding = {"event_id": event, "run_id": run_id, "model": row.get("model_id"),
                       "parent_output_sha256": parent.get("parent_row_sha256"), "input_cutoff_utc": cutoff,
                       "issue_utc": issue}
            findings.append({**binding, "product": "winner",
                             "settlement": winner_receipts[0].get("tie_policy") if len(winner_receipts) == 1 else None,
                             "input_snapshot_hash": winner_receipts[0].get("input_snapshot_hash") if len(winner_receipts) == 1 else None,
                             "receipt": winner_receipts[0]["receipt_id"] if len(winner_receipts) == 1 else None,
                             "issues": win_gaps})
            # Point estimates and simulated frequencies have separate provenance from a priced bet.
            for field, product in (("projected_total", "total_center"), ("projected_winner_margin", "winner_margin"),
                                   ("simulated_winner_probability", "simulated_winner")):
                if row.get(field) in (None, "", "UNAVAILABLE"):
                    continue
                gaps = list(common)
                gaps.append("SEPARATE_NUMERIC_PRODUCT_RECEIPT_UNVERIFIED")
                findings.append({**binding, "product": product, "board_field": field,
                                 "rendered_value": row[field], "issues": gaps})
            contracts = row.get("exact_contracts") or []
            if isinstance(contracts, str):
                contracts = json.loads(contracts)
            refs = row.get("nfl_contract_receipts") or []
            if isinstance(refs, str):
                refs = json.loads(refs)
            product_root = product_root or ROOT / "data/grading/canonical/nfl_products"
            matched = {}
            quote_key = lambda q: tuple(q.get(k) for k in ("product", "side", "line", "settlement", "provider",
                                                             "source_sha256", "observed", "retrieved", "american_odds"))
            for ref in refs:
                identity = quote_key(ref["quote"])
                if identity in matched:
                    raise ValueError("DUPLICATE_DISPLAYED_NFL_PRODUCT")
                matched[identity] = (ref, registered_nfl_contract(product_root, ref, event, run_id))
            existing_quotes = {quote_key(c["snapshot"]) for c in contracts}
            contracts = [*contracts, *({"snapshot": ref["quote"]} for key, (ref, _) in matched.items()
                                       if key not in existing_quotes)]
            for contract in contracts:
                quote = contract["snapshot"]
                product = quote["product"]
                terms = quote.get("settlement")
                gaps = list(common)
                if not terms:
                    gaps.append("SETTLEMENT_MISSING")
                timing = clock_class(quote)
                if timing != "provider_observed":
                    gaps.append("PROVIDER_OBSERVATION_TIME_MISSING")
                if not quote.get("source_sha256") or quote["source_sha256"] not in raw_hashes:
                    gaps.append("QUOTE_BYTES_UNVERIFIED_IN_AVAILABLE_SOURCE_ARCHIVE")
                ref, verified = matched.get(quote_key(quote), (None, False))
                if not verified:
                    gaps.append("EXACT_CONTRACT_RECEIPT_UNVERIFIED")
                findings.append({**binding, "product_receipt_sha256": ref["receipt_sha256"] if verified else None,
                                 "product": product, "side": quote.get("side"),
                                 "line": quote.get("line"), "settlement": terms,
                                 "quote_time_class": timing,
                                 "close_source": "retrieval_only" if timing == "retrieval_only" else "missing",
                                 "clv": None,
                                 "observed_at": quote.get("observed"), "retrieved_at": quote.get("retrieved"),
                                 "source_sha256": quote.get("source_sha256"), "issues": gaps})
        monitoring = enroll(report["date"], board, lambda name: read_member(z, manifest, name))
    return {"day": report["date"], "run_id": run_id,
            "nfl_gap_measurements": monitoring["nfl"], "nfl_gap_summary": monitoring["nfl_gap_summary"], "verified_pregame_fixtures": len(seen),
            "measured_rows": len(findings), "unresolved_rows": sum(bool(r["issues"]) for r in findings),
            "by_product": dict(Counter(r["product"] for r in findings)),
            "issue_counts": dict(Counter(k for r in findings for k in r["issues"])),
            "quote_time_counts": dict(Counter(r["quote_time_class"] for r in findings if "quote_time_class" in r)),
            "source_archive_checked": source_archive is not None, "rows": findings}


def download(metadata, path):
    with path.open("wb") as out:
        subprocess.run(["gh", "api", f"repos/{REPO}/actions/artifacts/{metadata['id']}/zip"],
                       stdout=out, check=True)
    with path.open("rb") as stream:
        if "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest() != metadata["digest"]:
            raise ValueError("HOSTED_ARCHIVE_DIGEST_MISMATCH")
    return path


def dated_artifacts(day, events):
    found = []
    for run in events:
        run_id, attempt = run["id"], run["run_attempt"]
        suffix = f"{day}-{run_id}-{attempt}"
        artifacts = pages(f"actions/runs/{run_id}/artifacts?per_page=100", "artifacts")
        available = {a["name"]: a for a in artifacts if not a["expired"]}
        if "daily-card-" + suffix in available:
            found.append((run_id, available["daily-card-" + suffix], available.get("evidence-raw-operational-" + suffix)))
    return found


def weekly(last):
    first = last - timedelta(days=6)
    days = [first + timedelta(days=i) for i in range(7)]
    candidates = runs_between(first, last + timedelta(days=1))
    registry = json.loads((ROOT / "data/grading/canonical/registry.json").read_text())
    results = []
    for day in days:
        events = [r for r in candidates if instant(r["created_at"]).astimezone(PACIFIC).date() == day]
        captures = []
        for run_id, card, op in dated_artifacts(day, events):
            with tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                sheet = audit(download(card, base/"card.zip"), registry, run_id,
                              download(op, base/"source.zip") if op else None)
            if sheet["day"] != day.isoformat():
                raise ValueError("ARTIFACT_SLATE_DATE_MISMATCH")
            sheet["archive_id"] = card["id"]
            sheet["archive_digest"] = card["digest"]
            captures.append(sheet)
        results.append({"date": str(day), "state": "MEASURED" if captures else "NO_VERIFIABLE_DATED_CARD",
                        "run_ids": [r["id"] for r in events], "reports": captures})
    trend = [{"date": day["date"], "run_id": report["run_id"], "rows": report["measured_rows"],
              "unresolved_rows": report["unresolved_rows"], "issue_counts": report["issue_counts"],
              "quote_time_counts": report["quote_time_counts"], "nfl_gap_summary": report["nfl_gap_summary"]}
             for day in results for report in day["reports"]]
    # Multiple attempts for one date must not multiply its weight.
    unambiguous = [day["reports"][0] for day in results if len(day["reports"]) == 1]
    gaps = [r for sheet in unambiguous for r in sheet["nfl_gap_measurements"]]
    return {"dates_with_one_verified_aggregate": len(unambiguous), "nfl_gap_summary": gap_summary(gaps),
            "start": str(first), "end": str(last), "days": results, "measured_trend": trend, "action_authority": False}


def gap_history(last_day, lookback=7):
    """Read prior hosted aggregates, leaving each missing comparison outside the rate."""
    if not 1 <= lookback <= 35:
        raise ValueError("LOOKBACK_OUT_OF_RANGE")
    first = last_day - timedelta(days=lookback - 1)
    runs = runs_between(first, last_day + timedelta(days=1))
    days, observed = [], []
    for offset in range(lookback):
        day = first + timedelta(days=offset)
        events = [r for r in runs if instant(r["created_at"]).astimezone(PACIFIC).date() == day]
        candidates = dated_artifacts(day, events)
        if len(candidates) != 1:
            days.append({"date": str(day), "status": "NO_UNIQUE_ARCHIVE", "archives": len(candidates)})
            continue
        run, meta, _ = candidates[0]
        evidence = {"date": str(day), "run_id": run, "archive_digest": meta["digest"], "archive_id": meta["id"]}
        try:
            with tempfile.TemporaryDirectory() as tmp, ZipFile(download(meta, Path(tmp) / "card.zip")) as z:
                manifest = json.loads(z.read("manifest.json"))
                report = read_member(z, manifest, "report.json")
                if report["date"] != str(day):
                    raise ValueError("WRONG_GAP_ARCHIVE_DATE")
                rows = [r for r in read_member(z, manifest, "board.json") if r["league"].lower() == "nfl"]
                summary = enroll(str(day), rows, lambda n: read_member(z, manifest, n))
                native_path = "native/nfl/diagnostic_card.json"
                if native_path in manifest:
                    native = read_member(z, manifest, native_path)
                    forecasts = {r["event_id"]: r for r in native["forecasts"]}
                    board_rows = {r["event_id"]: r for r in rows}
                    for observation in summary["nfl"]:
                        if observation["law_minus_qb"] is not None:
                            continue
                        event = observation["event"]
                        f = forecasts.get(event, {})
                        if f.get("model_id") != "nfl.integrated_context.combined.v1.research":
                            continue
                        path = board_rows[event].get("forecast_review")
                        if not path:
                            continue
                        context = read_member(z, manifest, path)
                        parent = next((r for r in context["rows"] if r["event_id"] == event), {})
                        d = f.get("diagnostics") or {}
                        direct = (d.get("arms", {}).get("qb", {}).get("prediction") or {}).get("total_points")
                        law = (parent.get("products") or {}).get("total") or {}
                        if direct is None or not law.get("masses") or not law.get("support"):
                            continue
                        if (sha(json.dumps(f, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
                                != parent.get("parent_row_sha256") or law.get("model_id") != f["model_id"]
                                or not instant(context["parent_input_cutoff_utc"]) <= instant(context["parent_writer_utc"])
                                < instant(board_rows[event]["start_utc"])):
                            continue
                        exact = sum(x*m for x,m in zip(law["support"], law["masses"], strict=True))
                        if abs(sum(law["masses"])-1) > 1e-9 or abs(exact - f["projected_total"]) > 1e-8:
                            raise ValueError("HISTORICAL_SELECTED_TOTAL_LAW_MISMATCH")
                        observation.update(qb_direct=direct, law_mean=exact, law_minus_qb=exact-direct,
                                           basis="SAME_BOUND_ARCHIVED_PARENT_AND_WEIGHTED_LAW")
                    summary["nfl_gap_summary"] = gap_summary(summary["nfl"])
                observed.extend(summary["nfl"])
                evidence.update(status="MEASURED", **summary["nfl_gap_summary"])
        except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
            evidence.update(status="ARCHIVE_UNVERIFIED", error=str(exc))
        days.append(evidence)
    measurable = [d for d in days if d.get("comparable", 0)]
    return {"days": days, "combined": gap_summary(observed), "threshold_points": 5.0,
            "measurable_slates": len(measurable),
            "slates_with_a_flag": sum(d["flags"] > 0 for d in measurable),
            "interpretation": "Advisory flag on comparable pregame forecasts. Missing pairs have no measured rate."}


def postgame(day, output):
    events = [r for r in runs_between(day, day + timedelta(days=1))
              if instant(r["created_at"]).astimezone(PACIFIC).date() == day]
    runs = dated_artifacts(day, events)
    if len(runs) != 1:
        return {"day": str(day), "status": "EXPECTED_ONE_DATED_AGGREGATE", "found": len(runs),
                "run_ids": [r["id"] for r in events], "action_authority": False}
    run_id, card, _ = runs[0]
    archive = download(card, output / "aggregate.zip")
    command = [sys.executable, str(ROOT / "scripts/postgame_law_diagnostics.py"), "--date", str(day),
               "--hosted-aggregate", str(archive), "--capture-finals", str(output / "results"),
               "--output", str(output / "law-diagnostics.json")]
    subprocess.run(command, check=True)
    if not (output / "law-diagnostics.json").is_file():
        raise ValueError("MISSING_POSTGAME_PRODUCT")
    diagnostics = json.loads((output / "law-diagnostics.json").read_bytes())
    with ZipFile(archive) as z:
        name = "slate-research-monitor.json"
        manifest = json.loads(z.read("manifest.json"))
        if name in manifest:
            enrollment = read_member(z, manifest, name)
            expected = enroll(str(day), read_member(z, manifest, "board.json"), lambda n: read_member(z, manifest, n))
            if enrollment != expected:
                raise ValueError("PREGAME_COHORT_READBACK_MISMATCH")
            prospective = prospective_cbb(enrollment, diagnostics, card.get("created_at"))
        else:
            prospective = {"status": "PREGAME_COHORT_RECORD_UNAVAILABLE", "prospective_count": None}
    return {"day": str(day), "status": diagnostics["report_status"], "cbb_tail_confirmation": prospective,
            "full_slate_certified": diagnostics["dated_aggregate"]["full_slate_certified"],
            "result_dispositions": diagnostics["result_dispositions"], "run_id": run_id, "artifact_id": card["id"],
            "artifact_digest": card["digest"], "action_authority": False}


def delivery(day, as_of, runs, lookup):
    """Observe on-time artifact delivery independently of job logs or conclusion."""
    deadline = datetime.combine(day, time(8), PACIFIC).astimezone(UTC)
    due = slot(day)
    if as_of.astimezone(PACIFIC).date() != day:
        raise ValueError("INVALID_DELIVERY_WINDOW")
    cards = {}
    for run in runs:
        if (run["event"] != "schedule" or run["head_branch"] != "main"
                or not due <= instant(run["created_at"]) <= as_of):
            continue
        rid, attempt = run["id"], run["run_attempt"]
        expected = f"daily-card-{day}-{rid}-{attempt}"
        for item in lookup(rid):
            if (item["name"] != expected or item.get("expired") is not False
                    or not re.fullmatch("sha256:[0-9a-f]{64}", item.get("digest") or "")
                    or item.get("size_in_bytes", 0) <= 0):
                continue
            observed = instant(item["created_at"])
            if not instant(run["created_at"]) <= observed <= as_of:
                raise ValueError("ARTIFACT_CHRONOLOGY")
            cards[item["id"]] = (observed, rid, item["digest"])
    state = "DELIVERY_MISSING" if as_of >= deadline else "BEFORE_DELIVERY_DEADLINE"
    first = None
    if cards:
        aid = min(cards, key=cards.get)
        at, rid, digest = cards[aid]
        state = "DELIVERY_LATE" if at > deadline else "ARTIFACT_ON_TIME"
        first = dict(artifact_id=aid, run_id=rid, created_at=at.isoformat(), digest=digest)
    return dict(day=str(day), deadline=deadline.isoformat(), status=state, observed_at=as_of.isoformat(),
                incident_key=f"daily-delivery/{day}", first=first, distinct_artifacts=len(cards),
                action_authority=False, full_slate_verified=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["delivery", "clock", "weekly", "postgame", "gap-history"])
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--through", type=date.fromisoformat, help="Last completed date for gap-history")
    parser.add_argument("--lookback-days", type=int, default=7)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    today = now.astimezone(PACIFIC).date()
    try:
        if args.mode == "gap-history":
            last = args.through or today - timedelta(days=1)
            if last >= today:
                raise ValueError("INCOMPLETE_SLATE_DATE")
            data = gap_history(last, args.lookback_days)
            ok = any(d["status"] == "MEASURED" for d in data["days"])
            if not data["combined"]["comparable"]:
                print("::warning::No comparable NFL gap measurements in the exact dated archives.")
        elif args.mode == "delivery":
            data = delivery(today, now, runs_between(today, today + timedelta(days=1)),
                            lambda rid: pages(f"actions/runs/{rid}/artifacts?per_page=100", "artifacts"))
            ok = data["status"] == "ARTIFACT_ON_TIME"
            print(json.dumps(data, sort_keys=True))
        elif args.mode == "clock":
            data = watch(today, now, runs_between(today, today + timedelta(days=1)), 15)
            ok = data["status"] in ("START_OBSERVED", "BEFORE_ALERT_DEADLINE")
            print(json.dumps(data, sort_keys=True))
        elif args.mode == "postgame":
            data = postgame(today - timedelta(days=1), args.output.parent)
            ok = data["status"] == "ALL_ISSUED_CONTRACTS_GRADED"
            if not data.get("full_slate_certified"):
                print("::warning::The dated aggregate does not certify full-slate coverage.")
        else:
            data = weekly(today - timedelta(days=1))
            ok = all(day["state"] == "MEASURED" for day in data["days"])
            if any(row["unresolved_rows"] for row in data["measured_trend"]):
                print("::warning::Unresolved provenance evidence; see the dated counts and fixture rows.")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        data = {"mode": args.mode, "as_of": now.isoformat(), "status": "AUDIT_ERROR",
                "error_type": type(exc).__name__, "reason": str(exc), "action_authority": False}
        ok = False
    args.output.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    if not ok:
        # Distinguish verified lateness from unavailable/invalid evidence. Neither clears the gate.
        status = data.get("status", "UNKNOWN")
        print(f"::error::{args.mode} status={status}; gate refused; see {args.output}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
