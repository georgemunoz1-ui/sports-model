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
    started = min((instant(r["run_started_at"]) for r in eligible), default=None)
    if started is None:
        state = "START_MISSING" if as_of >= deadline else "BEFORE_ALERT_DEADLINE"
    else:
        state = "START_LATE" if started > deadline else "START_OBSERVED"
    return {"day": day.isoformat(), "status": state, "as_of": as_of.isoformat(), "slot": due.isoformat(),
            "alert_deadline": deadline.isoformat(), "actual_start": started.isoformat() if started else None,
            "run_ids": [r["id"] for r in eligible], "forecast_or_capture_verified": False}


def read_member(z, manifest, name):
    raw = z.read(name)
    if sha(raw) != manifest[name]:
        raise ValueError(f"ARCHIVE_MEMBER_HASH_MISMATCH: {name}")
    return json.loads(raw)


def audit(archive, registry, run_id, source_archive=None):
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
            for contract in contracts:
                quote = contract["snapshot"]
                product = quote["product"]
                terms = quote.get("settlement")
                gaps = list(common)
                if not terms:
                    gaps.append("SETTLEMENT_MISSING")
                if not quote.get("observed"):
                    gaps.append("PROVIDER_OBSERVATION_TIME_MISSING")
                if not quote.get("source_sha256") or quote["source_sha256"] not in raw_hashes:
                    gaps.append("QUOTE_BYTES_UNVERIFIED_IN_AVAILABLE_SOURCE_ARCHIVE")
                # A binary forecast receipt alone cannot identify a priced contract or its settlement.
                # The current schema registers binary winner forecasts; it has no exact-price receipt.
                gaps.append("EXACT_CONTRACT_RECEIPT_UNVERIFIED")
                findings.append({**binding, "product": product, "side": quote.get("side"),
                                 "line": quote.get("line"), "settlement": terms,
                                 "observed_at": quote.get("observed"), "retrieved_at": quote.get("retrieved"),
                                 "source_sha256": quote.get("source_sha256"), "issues": gaps})
    return {"day": report["date"], "run_id": run_id, "verified_pregame_fixtures": len(seen),
            "measured_rows": len(findings), "unresolved_rows": sum(bool(r["issues"]) for r in findings),
            "by_product": dict(Counter(r["product"] for r in findings)),
            "issue_counts": dict(Counter(k for r in findings for k in r["issues"])),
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
              "unresolved_rows": report["unresolved_rows"], "issue_counts": report["issue_counts"]}
             for day in results for report in day["reports"]]
    return {"start": str(first), "end": str(last), "days": results, "measured_trend": trend, "action_authority": False}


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
    return {"day": str(day), "status": diagnostics["report_status"],
            "full_slate_certified": diagnostics["dated_aggregate"]["full_slate_certified"],
            "result_dispositions": diagnostics["result_dispositions"], "run_id": run_id, "artifact_id": card["id"],
            "artifact_digest": card["digest"], "action_authority": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["clock", "weekly", "postgame"])
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    today = now.astimezone(PACIFIC).date()
    try:
        if args.mode == "clock":
            data = watch(today, now, runs_between(today, today + timedelta(days=1)), 15)
            ok = data["status"] in ("START_OBSERVED", "BEFORE_ALERT_DEADLINE")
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
        print(f"::error::{args.mode} evidence incomplete; see {args.output}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
