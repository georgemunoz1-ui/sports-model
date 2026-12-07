"""Independently verify the consolidated GitHub artifact from one native run attempt."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import sys
import zlib
from zipfile import BadZipFile, ZipFile

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.daily_card_workflow import EMPTY_FBS_STATUS, EMPTY_PROVIDER, LEAGUES, instant
from scripts.card_summary_evidence import event_reviews

REPO = "georgemunoz1-ui/sports-model"
WORKFLOW_PATH = ".github/workflows/daily-card.yml"
# Reviewed GitHub identities. A path reused in a recreated workflow is a new producer.
WORKFLOW_ID = 433591338
REPOSITORY_ID = 1176296395

MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_EXPANDED_BYTES = 256 * 1024 * 1024
MAX_MEMBERS = 512


class HandoffError(ValueError):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code


def require(valid, reason):
    if not valid:
        raise HandoffError("ARTIFACT_INVALID", reason)


def read_payload(archive_bytes):
    """Hash every manifest member; never extract the archive onto the filesystem."""
    with ZipFile(io.BytesIO(archive_bytes)) as archive:
        members = archive.infolist()
        require(len(members) <= MAX_MEMBERS, "too many ZIP members")
        require(sum(m.file_size for m in members) <= MAX_EXPANDED_BYTES, "expanded ZIP exceeds limit")
        files = {}
        for member in members:
            if member.is_dir():
                continue
            name = member.filename
            path = PurePosixPath(name)
            require(not path.is_absolute() and ".." not in path.parts and str(path) == name
                    and "\\" not in name and name not in files, "invalid or duplicate ZIP member")
            files[name] = member
        manifest = json.loads(archive.read(files["manifest.json"]))
        require(isinstance(manifest, dict) and set(manifest) == set(files) - {"manifest.json"},
                "aggregate manifest file census mismatch")
        for name, expected in manifest.items():
            with archive.open(files[name]) as stream:
                require(hashlib.file_digest(stream, "sha256").hexdigest() == expected,
                        f"aggregate manifest digest mismatch: {name}")
        report = json.loads(archive.read(files["report.json"]))
        board = json.loads(archive.read(files["board.json"]))
        native = {n: json.loads(archive.read(files[n])) for n in manifest
                  if n.startswith("native/") and n.endswith(".json")}
        products = (json.loads(archive.read(files["product-coverage.json"]))
                    if "product-coverage.json" in manifest else None)
    return report, board, manifest, native, products


def inspect_report(report, board, manifest, native, day, run_id, attempt):
    require(report["schema"] == "sports.daily_card_aggregate.v1" and report["date"] == day,
            "wrong aggregate schema or slate")
    require(report["action_authority"] is False, "unexpected aggregate authority")
    require(isinstance(board, list) and type(report["board_rows"]) is int
            and len(board) == report["board_rows"], "board count mismatch")
    status = report["status"]
    require(status in {"NATIVE_EVIDENCE_AVAILABLE_FULL_SLATE_NOT_CERTIFIED", "PARTIAL_OR_BLOCKED"},
            "unknown aggregate disposition")
    stages = report["stage_results"]
    require(isinstance(stages, dict) and set(stages) == {"raw-operational", "raw-recovery", *LEAGUES},
            "aggregate stage census mismatch")
    verified = set()
    native_rows = {}
    missing_reviews = []
    for label, stage in stages.items():
        expected = f"evidence-{label}-{day}-{run_id}-{attempt}"
        require(stage["artifact"] == expected, "stage references another run, attempt or slate")
        if stage.get("status") != "MISSING_OR_INVALID_ARTIFACT" or any(
                key in stage for key in ("date", "run_id", "run_attempt")):
            require(stage["date"] == day and str(stage["run_id"]) == str(run_id)
                    and str(stage["run_attempt"]) == str(attempt), "incorrect stage receipt identity")
        if "stage" in stage:
            require(stage["stage"] == label, "incorrect stage label")
        if stage.get("card"):
            card = f"native/{label}/{PurePosixPath(stage['card']).name}"
            require(card in manifest and stage["card_sha256"] == manifest[card], "native card digest mismatch")
            parent = native[card]
            require(parent["league"].lower() == label and
                    parent.get("card_date", parent.get("date")) == day, "native card slate or league mismatch")
            ids = stage["verified_event_ids"]
            require(isinstance(ids, list) and len(set(ids)) == len(ids), "duplicate stage forecast ID")
            supplement = native.get(f"native/{label}/forecast_review.json")
            event_reviews(parent, supplement)  # Verify parent/row hashes and side, start and event bindings.
            if supplement is None:
                missing_reviews.append(label)
            else:
                # Legacy CBB review embedded a null slate; event_reviews authenticated
                # its exact dated parent and every source row. Never ignore a conflicting date.
                require(supplement["slate"] == day or (label == "cbb" and supplement["slate"] is None),
                        "wrong forecast review slate")
            for f in parent["forecasts"]:
                k = (label, f["event_id"])
                require(k not in native_rows, "duplicate native fixture")
                native_rows[k] = (f.get("away_team"), f.get("home_team"), f["start_time_utc"], f["forecast_status"])
                if f["event_id"] in ids:
                    require(f["forecast_status"] == "FORECAST_GENERATED" and
                            instant(parent["as_of_utc"]) <= instant(parent["generated_at_utc"]) <
                            instant(f["start_time_utc"]), "unavailable or post-start forecast")
            verified.update((label, event_id) for event_id in ids)
    seen = set()
    counted = set()
    for row in board:
        key = (row["league"], row["event_id"])
        require(isinstance(key[1], str) and key[1] and key not in seen and key[0] in stages,
                "duplicate or unbound board fixture")
        require(native_rows.get(key) == (row.get("away"), row.get("home"), row["start_utc"], row["native_status"]),
                "board fixture differs from native parent")
        seen.add(key)
        require(type(row["verified_pregame"]) is bool, "invalid pregame status")
        if row["verified_pregame"]:
            counted.add(key)
    require(set(native_rows) == seen, "board omits native rows")
    require(verified == counted, "verified forecast IDs disagree with stage receipts")
    accepted = {"ACQUIRED", "VERIFIED_NATIVE_OUTPUT", "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE",
                EMPTY_PROVIDER, EMPTY_FBS_STATUS}
    failed_stages = {label for label, stage in stages.items() if stage["status"] not in accepted or
                     stage.get("provider_card_census", {}).get("identity_match") is False}
    failed_jobs = {label for label, result in report["job_results"].items() if result != "success"}
    require(set(report["failed_stages"]) == failed_stages and set(report["failed_jobs"]) == failed_jobs,
            "aggregate failure counts disagree with stage or job evidence")
    failures = bool(failed_stages or failed_jobs)
    require(not failures or status == "PARTIAL_OR_BLOCKED", "aggregate disposition hides failed jobs or stages")
    if status == "PARTIAL_OR_BLOCKED" or len(counted) < len(board) or missing_reviews:
        classification = "DELIVERY_INCOMPLETE"
    else:
        classification = "FIXTURE_COVERAGE_RECORDED" if counted else "NO_NATIVE_ROWS_IN_REPORTED_SCOPE"
    return classification, len(counted), missing_reviews


def bind_product_receipt(report, board, manifest, products, day, run_id, attempt):
    """Bind the retained producer's grid; this observation never certifies full delivery."""
    if products is None and "product_coverage_sha256" not in report and "delivery_status" not in report:
        return {"product_receipt": "NOT_PRESENT_IN_LEGACY_ARTIFACT"}
    require(isinstance(products, dict) and "product-coverage.json" in manifest and
            report.get("product_coverage_sha256") == manifest["product-coverage.json"],
            "product receipt absent or digest mismatch")
    require(products["schema"] == "sports.daily_card_product_coverage.v1" and
            products["slate"] == day and str(products["run_id"]) == str(run_id) and
            str(products["attempt"]) == str(attempt), "product receipt bound to a different run, attempt or slate")
    require(products["action_authority"] is False and products["full_slate_certified"] is False and
            products["manifest_qualified_complete"] is False, "unexpected product receipt authority")
    status = products["delivery_status"]
    require(status == report.get("delivery_status") and status in ("DELIVERY_INCOMPLETE", "DELIVERY_NOT_VERIFIED")
            and (status != "DELIVERY_INCOMPLETE" or report["status"] == "PARTIAL_OR_BLOCKED"),
            "inconsistent product disposition")
    require(set(products["leagues"]) == set(LEAGUES), "product league coverage mismatch")
    for lg, entry in products["leagues"].items():
        stage = report["stage_results"][lg]
        require(entry["stage_status"] == stage["status"] and entry["stage_manifest_sha256"] == stage.get("stage_manifest_sha256")
                and entry["native_card_sha256"] == stage.get("card_sha256"), "product stage binding mismatch")
        event_ids = [r["event_id"] for r in entry["rows"]]
        fixtures = {r["event_id"] for r in board if r["league"] == lg}
        require(len(event_ids) == len(set(event_ids)) and set(event_ids) == fixtures,
                "product row coverage differs from verified board")
    return {"product_receipt":"PRODUCER_GRID_BOUND", "producer_delivery_status":status,
            "product_coverage_sha256":manifest["product-coverage.json"]}


def verify_handoff(*, slate_date, run_id, run_attempt, artifacts, download):
    """Use GitHub run-scoped artifact-list rows and an authenticated download by ID.

    The caller owns repository/workflow/default-branch verification, listing pagination
    and network timeouts. ZIP, aggregate and stage identities are verified here.
    """
    name = f"daily-card-{slate_date}-{run_id}-{run_attempt}"
    matches = [item for item in artifacts if item.get("name") == name]
    if not matches:
        raise HandoffError("ARTIFACT_MISSING", f"exact attempt artifact absent: {name}")
    require(len(matches) == 1, "multiple artifacts match the exact run identity")
    artifact = matches[0]
    artifact_id = artifact.get("id")
    require(type(artifact_id) is int and artifact_id > 0 and artifact.get("expired") is False,
            "invalid or expired GitHub artifact")
    require((artifact.get("workflow_run") or {}).get("id") == run_id, "artifact belongs to another run")
    require(type(artifact.get("size_in_bytes")) is int and 0 < artifact["size_in_bytes"] <= MAX_ARCHIVE_BYTES,
            "invalid GitHub ZIP size")
    digest = artifact.get("digest")
    require(isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest), "missing GitHub ZIP digest")
    data = download(artifact_id)
    require(isinstance(data, bytes) and len(data) == artifact["size_in_bytes"], "downloaded ZIP size mismatch")
    sha = hashlib.sha256(data).hexdigest()
    require(digest == "sha256:" + sha, "downloaded ZIP does not match GitHub digest")
    try:
        report, board, manifest, native, products = read_payload(data)
        status, count, missing_reviews = inspect_report(report, board, manifest, native, slate_date, run_id, run_attempt)
        grid = bind_product_receipt(report, board, manifest, products, slate_date, run_id, run_attempt)
    except HandoffError:
        raise
    except (BadZipFile, KeyError, TypeError, AttributeError, RuntimeError, ValueError, OSError, EOFError, zlib.error) as exc:
        raise HandoffError("ARTIFACT_INVALID", f"invalid consolidated artifact: {exc}") from exc
    return {
        **grid, "status": status, "slate_date": slate_date, "run_id": run_id, "run_attempt": run_attempt,
        "artifact_id": artifact_id, "artifact_name": name, "sha256": sha, "aggregate_status": report["status"],
        "board_rows": len(board), "verified_forecast_rows": count,
        "failed_stages": report["failed_stages"], "failed_jobs": report["failed_jobs"],
        "missing_forecast_reviews": missing_reviews, "scope": "aggregate fixture evidence only",
        "complete_product_delivery_verified": False, "recipient_delivery": "UNKNOWN",
    }


def inspect_attempt(run, listing, slate, download):
    """Read back an already identified run. A lone run is never an absence search."""
    require(date.fromisoformat(slate).isoformat() == slate, "invalid Pacific date")
    require(run["repository"]["full_name"] == run["head_repository"]["full_name"] == REPO
            and run["workflow_id"] == WORKFLOW_ID and run["repository"]["id"] == run["head_repository"]["id"] == REPOSITORY_ID
            and run["head_branch"] == "main" and run["path"] == WORKFLOW_PATH
            and run["event"] in ("schedule", "workflow_dispatch"), "not the main production workflow")
    rid, attempt = run["id"], run["run_attempt"]
    require(all(type(x) is int and x > 0 for x in (rid, attempt)) and re.fullmatch("[0-9a-f]{40}", run["head_sha"]),
            "invalid run identity")
    base = {"run_id": rid, "run_attempt": attempt, "head_sha": run["head_sha"], "event": run["event"],
            "workflow_id": WORKFLOW_ID, "workflow_run_status": run["status"], "workflow_conclusion": run.get("conclusion"),
            "run_url": f"https://github.com/{REPO}/actions/runs/{rid}", "requested_slate": slate,
            "observed_utc": datetime.now(timezone.utc).isoformat(), "slate_binding": "UNVERIFIED",
            "verified_forecast_rows": None, "recipient_delivery": "UNKNOWN", "write_performed": False}
    if run["status"] != "completed":
        return {**base, "status": "IN_PROGRESS" if run["status"] in {
            "in_progress", "waiting", "queued", "requested", "pending"} else "UNKNOWN_RUN_STATUS",
            "liveness": "NOT_ESTABLISHED"}
    items = listing.get("artifacts")
    if (not isinstance(items, list) or type(listing.get("total_count")) is not int or
            not all(isinstance(a,dict) and type(a.get("id")) is int for a in items) or
            listing["total_count"] != len(items) or len({a["id"] for a in items}) != len(items)):
        raise HandoffError("LOOKUP_INCOMPLETE", "incomplete artifact listing")
    expected = f"daily-card-{slate}-{rid}-{attempt}"
    for a in items:
        if a["name"] == expected:
            w = a["workflow_run"]
            require(w["head_sha"] == run["head_sha"] and w["head_branch"] == "main" and
                    w["repository_id"] == run["repository"]["id"] and
                    w["head_repository_id"] == run["head_repository"]["id"], "artifact commit or repository mismatch")
    try:
        evidence=verify_handoff(slate_date=slate, run_id=rid, run_attempt=attempt, artifacts=items, download=download)
    except HandoffError as exc:
        return {**base, "status": exc.code, "reason": str(exc)}
    return {**base, **evidence, "slate_binding": "VERIFIED_INTERNAL_DATE"}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__+" Read-only local evidence; never selects or starts a run.")
    p.add_argument("--date", required=True, help="requested Pacific slate")
    p.add_argument("--run", required=True, type=Path, help="GitHub GET run record JSON (not a search result list)")
    p.add_argument("--artifacts", type=Path, help="complete GitHub run-scoped artifact list JSON")
    p.add_argument("--zip", type=Path, help="exact run-scoped aggregate ZIP")
    a=p.parse_args(argv)
    def read_zip(_id):
        if not a.zip:
            raise HandoffError("ARTIFACT_UNREADABLE","downloaded ZIP not supplied")
        try:
            with a.zip.open("rb") as f:
                return f.read(MAX_ARCHIVE_BYTES+1)
        except OSError as exc:
            raise HandoffError("ARTIFACT_UNREADABLE", str(exc)) from exc
    try:
        run=json.loads(a.run.read_bytes())
        listing=json.loads(a.artifacts.read_bytes()) if a.artifacts else {}
        result=inspect_attempt(run, listing, a.date, read_zip)
    except (HandoffError, KeyError, TypeError, ValueError, OSError) as exc:
        result={"status": getattr(exc,"code","LOOKUP_INCOMPLETE"), "reason": str(exc), "verified_forecast_rows":None}
    print(json.dumps(result,sort_keys=True,allow_nan=False))
    return 0 if result.get("slate_binding")=="VERIFIED_INTERNAL_DATE" else 2


if __name__=="__main__":
    raise SystemExit(main())
