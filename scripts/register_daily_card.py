#!/usr/bin/env python3
"""Register exact current-run research cards on main; Git persistence is separate.

Shared and CBB writers retain their respective native formats and clocks.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import daily_card_workflow as daily

REPOSITORY = "georgemunoz1-ui/sports-model"
LEAGUES = ("cfb", "nba", "nhl", "nfl")
SUCCESS = {"REGISTERED", "ALREADY_REGISTERED", "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE", daily.EMPTY_FBS_STATUS, "ONLY_OUTSIDE_VERIFIED_D1_PAIRS"}
COMMIT = re.compile(r"[0-9a-f]{40}")


def runtime_context(day, source_sha, *, env, event, checkout_sha):
    """The workflow guard is repeated here before any registry file is written."""
    repository = event.get("repository", {})
    if (env.get("GITHUB_REPOSITORY") != REPOSITORY
            or repository.get("full_name") != REPOSITORY
            or repository.get("default_branch") != "main"
            or env.get("GITHUB_REF") != "refs/heads/main"
            or env.get("GITHUB_EVENT_NAME") not in {"schedule", "workflow_dispatch"}):
        raise ValueError("REGISTRATION_MAIN_REPOSITORY_SCOPE_REQUIRED")
    sha = source_sha or env.get("GITHUB_SHA", "")
    if (not COMMIT.fullmatch(sha or "") or sha != env.get("GITHUB_SHA")
            or sha != checkout_sha):
        raise ValueError("REGISTRATION_SOURCE_COMMIT_MISMATCH")
    run_id, attempt = env.get("GITHUB_RUN_ID", ""), env.get("GITHUB_RUN_ATTEMPT", "")
    if (not re.fullmatch(r"[1-9]\d*", run_id) or not re.fullmatch(r"[1-9]\d*", attempt)
            or env.get("VALIDATED_ATTEMPT") != attempt):
        raise ValueError("REGISTRATION_CURRENT_VALIDATED_ATTEMPT_REQUIRED")
    daily.validate_date(day)
    return {"date": day, "repository": REPOSITORY, "source_sha": sha,
            "run_id": run_id, "run_attempt": attempt}


def artifact_name(league, context):
    return "evidence-{}-{}-{}-{}".format(
        league, context["date"], context["run_id"], context["run_attempt"])


def select_artifact(response, league, context):
    """Reject ambiguity, stale attempts and any other run/commit before download."""
    if (not isinstance(response, dict) or not isinstance(response.get("artifacts"), list)
            or type(response.get("total_count")) is not int
            or response["total_count"] != len(response["artifacts"])):
        raise ValueError("ARTIFACT_CENSUS_INCOMPLETE")
    expected = artifact_name(league, context)
    rows = [row for row in response["artifacts"] if row.get("name") == expected]
    if len(rows) != 1:
        raise ValueError("EXACT_CURRENT_ATTEMPT_ARTIFACT_REQUIRED:" + expected)
    artifact = rows[0]
    run = artifact.get("workflow_run") or {}
    if (type(artifact.get("id")) is not int or artifact["id"] < 1
            or artifact.get("expired") is not False
            or type(run.get("id")) is not int or run["id"] != int(context["run_id"])
            or run.get("head_sha") != context["source_sha"]
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", artifact.get("digest") or "")):
        raise ValueError("ARTIFACT_IDENTITY_EXPIRED_OR_DIGEST_INVALID")
    return artifact


def discover_artifact(league, context):
    query = urlencode({"name": artifact_name(league, context), "per_page": 100})
    endpoint = "repos/{}/actions/runs/{}/artifacts?{}".format(
        REPOSITORY, context["run_id"], query)
    for attempt in range(3):
        try:
            raw = subprocess.check_output(["gh", "api", endpoint], text=True,
                                          stderr=subprocess.PIPE, timeout=20)
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
            if isinstance(exc, subprocess.CalledProcessError) and not re.search(
                    r"\bHTTP (?:500|502|503|504)\b", exc.stderr or ""):
                raise
            if attempt == 2:
                raise
        else:
            response = json.loads(raw)
            # Allow propagation of an upload only when GitHub reported a complete empty list.
            if (attempt == 2 or not isinstance(response, dict)
                    or type(response.get("total_count")) is not int
                    or response["total_count"] != 0 or response.get("artifacts") != []):
                return select_artifact(response, league, context)
        print(f"{league}: retrying current-attempt artifact lookup after attempt {attempt + 1}", file=sys.stderr)
        time.sleep(2 ** attempt)


def download_artifact(artifact, destination, context):
    # Every league must read the selected artifact ID and verify its ZIP digest.
    from scripts.canonical_cbb import download
    return download(artifact, destination, context)


def verify_stage_provenance(stage, card_path, receipt, context):
    from scripts import forecast_provenance as provenance
    producer = receipt.get("producer") or {}
    if (producer.get("execution") != "github_actions" or producer.get("code_changes_sha256") is not None
            or (producer.get("commit"), producer.get("run_id"), producer.get("run_attempt")) !=
               (context["source_sha"], context["run_id"], context["run_attempt"])
            or receipt.get("status") not in {"VERIFIED_NATIVE_OUTPUT", "PARTIAL_NATIVE_OUTPUT"}
            or receipt.get("gate_failures") or receipt.get("card_sha256") != daily.digest(card_path)):
        raise ValueError("REGISTRATION_VERIFIED_HOSTED_PRODUCER_REQUIRED")
    file = daily.inside(stage, "stage-provenance.json")
    if not file.is_file() or daily.digest(file) != receipt.get("provenance_sha256"):
        raise ValueError("REGISTRATION_STAGE_PROVENANCE_HASH")
    manifest = daily.read(stage / "stage_manifest.json")
    if (manifest.get("stage-provenance.json") != receipt["provenance_sha256"]
            or manifest.get("stage_receipt.json") != daily.digest(stage / "stage_receipt.json")
            or manifest.get(str(card_path.relative_to(stage))) != receipt["card_sha256"]):
        raise ValueError("REGISTRATION_STAGE_PROVENANCE_MANIFEST")
    if daily.read(file) != provenance.stage_evidence(stage, receipt, daily.read(card_path)):
        raise ValueError("REGISTRATION_STAGE_PROVENANCE_MISMATCH")


def validate_stage(stage, league, context):
    if stage.is_symlink() or not stage.is_dir() or any(p.is_symlink() for p in stage.rglob("*")):
        raise ValueError("REGISTRATION_STAGE_SYMLINK_OR_DIRECTORY_INVALID")
    daily.verify_manifest(stage, "stage_manifest.json")
    receipt = daily.read(stage / "stage_receipt.json")
    if (receipt.get("schema") != "sports.daily_card_stage.v1"
            or receipt.get("stage") != league or receipt.get("date") != context["date"]
            or receipt.get("run_id") != context["run_id"]
            or receipt.get("run_attempt") != context["run_attempt"]
            or receipt.get("code_sha") != context["source_sha"]
            or receipt.get("action_authority") is not False
            or receipt.get("official_units") != 0 or receipt.get("qualification") != "NO_PICK"):
        raise ValueError("REGISTRATION_STAGE_IDENTITY")
    if league == "cbb":
        from scripts.canonical_cbb import validate_stage as validate_cbb
        if receipt.get("status") not in {"VERIFIED_NATIVE_OUTPUT", "PARTIAL_NATIVE_OUTPUT"}:
            raise ValueError("CBB_NATIVE_STAGE_REQUIRED")
        card = validate_cbb(stage, receipt, context["date"])
        verify_stage_provenance(stage, card, receipt, context)
        return card, receipt
    if receipt.get("status") in {"NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE", daily.EMPTY_FBS_STATUS}:
        if receipt.get("native_scheduled") != 0 or receipt.get("native_forecast_count") != 0 or receipt.get("card"):
            raise ValueError("REGISTRATION_EMPTY_SCOPE_CONFLICT")
        if receipt["status"] == daily.EMPTY_FBS_STATUS:
            from scripts import daily_cfb_scope as scope
            if (league != "cfb" or receipt.get("source_scope_census") != "cfb_scope_census.json"
                    or receipt.get("retained_empty_card") != "card/diagnostic_card.json"
                    or receipt.get("native_exit_code") != 0):
                raise ValueError("REGISTRATION_FBS_SOURCE_SCOPE_IDENTITY")
            census_path = daily.inside(stage, receipt["source_scope_census"])
            census = daily.read(census_path)
            empty_card = daily.inside(stage, receipt["retained_empty_card"])
            if (daily.digest(census_path) != receipt.get("source_scope_census_sha256")
                    or daily.digest(empty_card) != receipt.get("card_sha256")
                    or census.get("native_card_sha256") != receipt.get("card_sha256")
                    or census.get("schema") != scope.SCHEMA or census.get("scope") != scope.SCOPE
                    or census.get("status") != daily.EMPTY_FBS_STATUS
                    or any(census.get(k) != context[k] for k in ("date", "run_id", "run_attempt"))
                    or census.get("code_sha") != context["source_sha"]
                    or census.get("source_scope_zero_verified") is not True
                    or census.get("independent_full_slate_census_verified") is not False
                    or census.get("espn_scope_status") != "ESPN_SCOPE_LIMITED"
                    or census.get("action_authority") is not False
                    or census.get("native_scheduled") != 0 or census.get("native_forecast_count") != 0):
                raise ValueError("REGISTRATION_FBS_SOURCE_CENSUS_BINDING")
            checked = daily.verify_draws(empty_card, context["date"], "cfb")
            if (checked["native_scheduled"] != 0 or checked["native_forecast_count"] != 0
                    or checked["native_incidents"] != 0 or checked["verified_event_ids"]
                    or checked["late_event_ids"] or checked["missing_pregame_ids"]
                    or checked["retained_winner_draws_verified"] != 0 or checked["pit_status"] != "PIT_ORDERED"):
                raise ValueError("REGISTRATION_FBS_EMPTY_CARD_CONFLICT")
        return None, receipt
    if receipt.get("status") not in {"VERIFIED_NATIVE_OUTPUT", "PARTIAL_NATIVE_OUTPUT"}:
        raise ValueError("REGISTRATION_STAGE_NOT_VERIFIED:" + str(receipt.get("status")))
    if receipt.get("card") != "card/diagnostic_card.json":
        raise ValueError("REGISTRATION_EXACT_NATIVE_CARD_PATH_REQUIRED")
    card = daily.inside(stage, receipt["card"])
    if daily.digest(card) != receipt.get("card_sha256"):
        raise ValueError("REGISTRATION_CARD_READBACK_HASH")
    # The unchanged canonical writer also requires exactly one native card in
    # its artifact. Do not select one from an ambiguous restored archive.
    if list(stage.rglob("diagnostic_card.json")) != [card]:
        raise ValueError("REGISTRATION_ARTIFACT_CARD_CENSUS")
    checked = daily.verify_draws(card, context["date"], league)
    if (checked["native_forecast_count"] != receipt.get("native_forecast_count")
            or checked["verified_event_ids"] != receipt.get("verified_event_ids")
            or checked["late_event_ids"] != receipt.get("late_event_ids")
            or checked["retained_winner_draws_verified"] != receipt.get("retained_winner_draws_verified")):
        raise ValueError("REGISTRATION_STAGE_CARD_BINDING")
    if not checked["verified_event_ids"] or checked["late_event_ids"]:
        raise ValueError("REGISTRATION_NO_COMPLETE_PRESTART_NATIVE_ROWS")
    verify_stage_provenance(stage, card, receipt, context)
    return card, receipt


def invoke_writer(card, artifact, context, registry, report, log):
    if card.parent.name == "native" and card.name == "card.json":
        from scripts.canonical_cbb import register
        writer = register(card, artifact, context, registry)
        daily.write(report, writer)
        log.write_text(writer["status"] + "\n")
        return 0
    command = [sys.executable, str(ROOT / "scripts/canonical_forecasts.py"), "register",
               "--root", str(registry), "--card", str(card), "--run-id", context["run_id"],
               "--artifact-id", str(artifact["id"]), "--report", str(report)]
    with log.open("x") as output:
        result = subprocess.run(command, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT,
                                text=True, check=False)
    return result.returncode


def blocked_attempt(path, context, league, reason):
    if not path.exists():
        daily.write(path, {"schema": "sports.daily_canonical_attempt.v1", **context,
                          "league": league, "status": "BLOCKED", "reason": reason,
                          "observed_at_utc": daily.now().isoformat(), "action_authority": False})


def register_all(context, inputs, reports, registry, leagues=LEAGUES):
    """Continue independent leagues; this function never pushes or rewrites cards."""
    inputs.mkdir(parents=True, exist_ok=False)
    outcomes = {}
    for league in leagues:
        report = registry / "attempts" / "register-daily-{}-{}-{}.json".format(
            context["run_id"], context["run_attempt"], league)
        outcome = {"league": league, "status": "BLOCKED", "action_authority": False,
                   "writer_report": str(report), "persistence_status": "NOT_PERFORMED_BY_HELPER"}
        protected_report_exists = report.exists()
        try:
            if protected_report_exists:
                raise ValueError("REGISTRATION_ATTEMPT_REPORT_ALREADY_EXISTS")
            artifact = discover_artifact(league, context)
            outcome["artifact"] = {k: artifact[k] for k in ("id", "name", "digest")}
            stage = inputs / league
            download_artifact(artifact, stage, context)
            card, receipt = validate_stage(stage, league, context)
            outcome["source_stage_status"] = receipt["status"]
            outcome["stage_manifest_sha256"] = daily.digest(stage / "stage_manifest.json")
            if card is None:
                outcome["status"] = receipt["status"]
                daily.write(report, {**context, **outcome})
            else:
                outcome["card_sha256"] = daily.digest(card)
                if league == "nfl":
                    from scripts.nfl_contract_products import PRODUCTS
                    from scripts.nfl_product_registry import enroll
                    try:
                        if not receipt.get("nfl_product_index"):
                            raise ValueError("NFL_PRODUCT_INDEX_MISSING")
                        contracts = enroll(stage,receipt,artifact,context,registry)
                    except (KeyError, ValueError, OSError, RuntimeError, TypeError) as exc:
                        contracts = {"status":"BLOCKED", "reason":type(exc).__name__ + ":" + str(exc),
                                     "added":[], "existing":[], "coverage":{}, "readback_files":{}}
                    expected = set(receipt["verified_event_ids"]) | set(contracts["coverage"])
                    registered = sum(len(v["registered"]) for v in contracts["coverage"].values())
                    contracts.update(expected_products=len(expected) * len(PRODUCTS), readback_products=registered,
                                     unverified_products=len(expected) * len(PRODUCTS) - registered)
                    outcome["research_contracts"] = contracts
                rc = invoke_writer(card, artifact, context, registry, report, reports / (league + "-writer.log"))
                outcome["writer_exit_code"] = rc
                if not report.is_file():
                    raise ValueError("CANONICAL_WRITER_REPORT_MISSING")
                writer = daily.read(report)
                if league == "cbb":
                    outcome.update({key: writer[key] for key in ("product", "first_registration_retained",
                                   "late_event_ids", "held_or_excluded")})
                admitted = {"REGISTERED", "ALREADY_REGISTERED"}
                if league == "cbb":
                    admitted.update(("PARTIAL_REGISTRATION", "NO_GENERATED_WINNERS", "ONLY_OUTSIDE_VERIFIED_D1_PAIRS"))
                if rc != 0 or writer.get("status") not in admitted:
                    raise ValueError("CANONICAL_WRITER_REFUSED:" + str(writer.get("reason", writer.get("status"))))
                if writer.get("action_authority") is not False:
                    raise ValueError("CANONICAL_WRITER_AUTHORITY_CONFLICT")
                outcome.update(status=writer["status"], added=writer.get("added", []),
                               existing=writer.get("existing", []))
                if league in {"cbb", "nba", "nhl"} and (outcome["added"] or outcome["existing"]
                        or writer.get("first_registration_retained") or writer.get("late_event_ids")):
                    from scripts.canonical_market_contracts import enroll
                    outcome["native_winner_registration_status"] = writer["status"]
                    try:
                        priced = enroll(card, stage, artifact, context, registry)
                        outcome["priced_contracts"] = priced
                        if priced["held"]:
                            outcome["status"] = "PARTIAL_REGISTRATION"
                    except (KeyError, OSError, RuntimeError, ValueError, TypeError) as exc:
                        outcome["priced_contracts"] = {"status": "BLOCKED", "reason": type(exc).__name__ + ":" + str(exc)}
                        outcome["status"] = "PARTIAL_REGISTRATION"
                if league == "nfl":
                    outcome["native_winner_registration_status"] = writer["status"]
                    if contracts["status"] != "THREE_CONTRACTS_READ_BACK" or contracts["unverified_products"]:
                        outcome["status"] = "PARTIAL_REGISTRATION"
        except Exception as exc:
            outcome.update(status="BLOCKED", reason=type(exc).__name__ + ":" + str(exc))
            if not protected_report_exists:
                blocked_attempt(report, context, league, outcome["reason"])
        if report.is_file():
            # Exact native refusal/success bytes are retained independently of
            # whether the later protected-branch Git push succeeds.
            shutil.copyfile(report, reports / (league + "-attempt.json"))
            outcome["writer_report_sha256"] = daily.digest(report)
        daily.write(reports / (league + ".json"), outcome)
        outcomes[league] = outcome
    failed = [league for league in leagues if outcomes[league]["status"] not in SUCCESS]
    summary = {"schema": "sports.daily_canonical_registration.v1", **context,
               "status": "PARTIAL_OR_BLOCKED" if failed else "WRITER_COMPLETED_PENDING_GIT_PERSISTENCE",
               "failed_leagues": failed, "leagues": outcomes,
               "persistence_status": "NOT_PERFORMED_BY_HELPER", "remote_registration_verified": False,
               "evaluation_cohort": "PROSPECTIVE_RESEARCH_SOURCE_UNVERIFIED",
               "certified_calibration_eligible": False, "publication_eligibility": "NOT_EVALUATED",
               "wagering_authority": "OFF", "action_authority": False, "official_units": 0,
               "observed_at_utc": daily.now().isoformat()}
    if contracts := outcomes.get("nfl", {}).get("research_contracts"):
        summary["nfl_contract_coverage"] = {k:contracts[k] for k in (
            "status", "expected_products", "readback_products", "unverified_products")}
    daily.write(reports / "report.json", summary)
    daily.write(reports / "manifest.json", daily.manifest(reports))
    return 2 if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True)
    parser.add_argument("--inputs", type=Path, required=True, help="New directory for exact stage downloads")
    parser.add_argument("--report", type=Path, required=True, help="New directory for independent receipts")
    parser.add_argument("--group", choices=("shared", "cbb"), default="shared")
    parser.add_argument("--source-sha")
    parser.add_argument("--root", type=Path, default=ROOT / "data/grading/canonical")
    args = parser.parse_args()
    reports = args.report.resolve()
    reports.mkdir(parents=True, exist_ok=False)
    try:
        event = daily.read(os.environ["GITHUB_EVENT_PATH"])
        checkout_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        context = runtime_context(args.date, args.source_sha, env=os.environ,
                                  event=event, checkout_sha=checkout_sha)
        leagues = ("cbb",) if args.group == "cbb" else LEAGUES
        return register_all(context, args.inputs.resolve(), reports, args.root.resolve(), leagues)
    except Exception as exc:
        daily.write(reports / "report.json", {"schema": "sports.daily_canonical_registration.v1",
                    "status": "BLOCKED", "reason": type(exc).__name__ + ":" + str(exc),
                    "observed_at_utc": daily.now().isoformat(), "remote_registration_verified": False,
                    "action_authority": False, "official_units": 0})
        daily.write(reports / "manifest.json", daily.manifest(reports))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
