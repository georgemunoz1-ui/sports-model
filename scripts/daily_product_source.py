"""Trusted I/O adapter for the daily product writer; no fixture or action switch.

The public finalizer gets producer metadata from Actions, authenticates archive
bytes, and revalidates native forecasts before constructing H1 research receipts.
Those receipts attest retained native research output, not canonical registration,
provider authenticity, calibration, exact-line betting or wagering authority.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from zipfile import ZipFile

from scripts import card_product_gate as gate

MODULE_ID = "daily_product_source"
REPOSITORY = "georgemunoz1-ui/sports-model"
SCHEMA = "sports.card_product_record.v2.draft"


def object_ref(value):
    return gate.content_digest(value)

def resolve_producer_metadata(daily):
    """Environment chooses a lookup; authenticated server evidence proves it."""
    run_id, attempt = os.getenv("GITHUB_RUN_ID", ""), os.getenv("GITHUB_RUN_ATTEMPT", "")
    source = os.getenv("GITHUB_SHA", "")
    if (os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("GITHUB_REPOSITORY") != REPOSITORY
            or not re.fullmatch(r"[1-9]\d*", run_id)
            or not re.fullmatch(r"[1-9]\d*", attempt)
            or not re.fullmatch(r"[0-9a-f]{40}", source)):
        raise ValueError("NO_ELIGIBLE_RUN:HOSTED_PRODUCER_CONTEXT_REQUIRED")
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=daily.ROOT, text=True).strip()
    if actual != source:
        raise ValueError("NO_ELIGIBLE_RUN:CHECKOUT_SOURCE_MISMATCH")
    endpoint = f"repos/{REPOSITORY}/actions/runs/{run_id}"
    run = json.loads(subprocess.check_output(["gh", "api", f"{endpoint}/attempts/{attempt}"], text=True))
    if (str(run.get("id")) != run_id or str(run.get("run_attempt")) != attempt
            or run.get("head_sha") != source
            or run.get("repository", {}).get("full_name") != REPOSITORY
            or run.get("path", "").split("@")[0] != ".github/workflows/daily-card.yml"):
        raise ValueError("NO_ELIGIBLE_RUN:SERVER_RUN_IDENTITY_MISMATCH")
    page = json.loads(subprocess.check_output(["gh", "api", endpoint + "/artifacts?per_page=100"], text=True))
    if page.get("total_count", 101) > 100:
        raise ValueError("NO_ELIGIBLE_RUN:ARTIFACT_CENSUS_TOO_LARGE")
    return {"run_id": run_id, "attempt": attempt, "source_commit": source,
            "run": run, "artifacts": page.get("artifacts", [])}


def verify_artifact_archive(artifact, root, daily):
    """Verify the server digest and exact downloaded tree, without extracting ZIPs."""
    expected = artifact.get("digest", "")
    if (artifact.get("expired") is not False or not isinstance(artifact.get("id"), int)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", expected)):
        raise ValueError("SOURCE_ARTIFACT_AUTHENTICATION_REQUIRED")
    if root.is_symlink() or not root.is_dir() or any(p.is_symlink() for p in root.rglob("*")):
        raise ValueError("SOURCE_ARTIFACT_SYMLINK_REFUSED")
    with tempfile.TemporaryFile() as archive:
        subprocess.run(["gh", "api", f"repos/{REPOSITORY}/actions/artifacts/{artifact['id']}/zip"],
                       stdout=archive, check=True)
        archive.seek(0)
        h = hashlib.sha256()
        for block in iter(lambda: archive.read(1024 * 1024), b""):
            h.update(block)
        if "sha256:" + h.hexdigest() != expected:
            raise ValueError("SOURCE_ARCHIVE_DIGEST_MISMATCH")
        archive.seek(0)
        with ZipFile(archive) as z:
            seen = set()
            for info in z.infolist():
                p = Path(info.filename)
                if (p.is_absolute() or ".." in p.parts or stat.S_ISLNK(info.external_attr >> 16)
                        or str(p) in seen):
                    raise ValueError("SOURCE_ARCHIVE_PATH_REFUSED")
                seen.add(str(p))
                if info.is_dir():
                    continue
                local = daily.inside(root, str(p))
                content = hashlib.sha256()
                with z.open(info) as src:
                    for block in iter(lambda: src.read(1024 * 1024), b""):
                        content.update(block)
                if local.stat().st_size != info.file_size or daily.digest(local) != content.hexdigest():
                    raise ValueError("SOURCE_ARCHIVE_READBACK_MISMATCH:" + str(p))
            if {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()} != {
                    str(Path(i.filename)) for i in z.infolist() if not i.is_dir()}:
                raise ValueError("SOURCE_ARCHIVE_FILE_CENSUS_MISMATCH")
    return expected


def verify_cbb_native(root, card, receipt, daily):
    """Recheck retained independent replay receipt and paired native draws."""
    import numpy as np
    verification = daily.read(daily.inside(root, "verification.json"))
    if (receipt.get("cbb_code_sha") != daily.CBB_COMMIT or card.get("date") != receipt["date"]
            or card.get("action_authority") is not False or card.get("canonical_registration") is not False
            or verification.get("status") != "PASS"
            or verification.get("card_sha256") != receipt["card_sha256"]):
        raise ValueError("CBB_NATIVE_VERIFICATION_BINDING")
    generated = [r for r in card["forecasts"] if r.get("forecast_status") == "FORECAST_GENERATED"]
    if (verification.get("forecasts_replayed") != len(generated)
            or verification.get("paired_draws_replayed") != len(generated) * daily.DRAWS
            or receipt.get("verified_event_ids") != [r["event_id"] for r in generated]
            or len({r["event_id"] for r in card["forecasts"]}) != len(card["forecasts"])
            or len(card["forecasts"]) != card["scheduled"]):
        raise ValueError("CBB_NATIVE_CENSUS_BINDING")
    for r in generated:
        sim = r["simulation"]
        matches = list((root / "native").rglob(Path(sim["file"]).name))
        if len(matches) != 1 or daily.digest(matches[0]) != sim["sha256"] or sim["n"] != daily.DRAWS:
            raise ValueError("CBB_PAIRED_DRAW_HASH")
        with np.load(matches[0], allow_pickle=False) as draws:
            home, away = draws["home"], draws["away"]
            if (home.shape != (daily.DRAWS,) or away.shape != home.shape
                    or not np.isfinite(home).all() or not np.isfinite(away).all()
                    or np.any(home < 0) or np.any(away < 0) or np.any(home == away)
                    or abs(float((home > away).mean()) - r["p_home_win_sim"]) > 1e-12):
                raise ValueError("CBB_PAIRED_DRAW_PROBABILITY")
        if (daily.instant(card["as_of_utc"]) > daily.instant(card["generated_at_utc"])
                or daily.instant(card["generated_at_utc"]) >= daily.instant(r["start_time_utc"])):
            raise ValueError("CBB_NATIVE_PRESTART_CLOCK")
    return [r["event_id"] for r in generated]


def native_records(label, card, receipt, stage_ref, put, daily):
    """Adapt verified native claims, preserving nulls and the declared parent ID.

    P0-A exposes independent point heads without claiming an exact-line PMF.
    Existing native distributions remain in the byte-preserved source card.
    No model is selected, invoked or activated by this metadata adapter.
    """
    records, slots = [], []
    cohort = "daily-native-research:" + receipt["date"] + ":" + receipt["run_id"] + ":" + receipt["run_attempt"]
    window = "pacific-slate:" + receipt["date"]
    generated = card["generated_at_utc"]
    cutoff = card["as_of_utc"]
    eligible = set(receipt.get("verified_event_ids", []))
    for source in card["forecasts"]:
        model = source.get("model_id") or card.get("model", {}).get("model_id")
        # Unknown native model identity is not replaced with a made-up model.
        model = model or ""
        eid = source["event_id"]
        verified = eid in eligible and source.get("forecast_status") == "FORECAST_GENERATED"
        winner, p, simulated = source.get("model_winner"), source.get("model_p"), source.get("sim_p")
        margin, total = source.get("projected_margin"), source.get("projected_total")
        if label == "cbb" and verified:
            home = source["p_home_win"] >= .5
            p = source["p_home_win"] if home else 1 - source["p_home_win"]
            simulated = source["p_home_win_sim"] if home else 1 - source["p_home_win_sim"]
            winner = source["home_team"] if home else source["away_team"]
            margin = source.get("home_margin")
            margin = margin if home or margin is None else -margin
            total = source.get("total")
        market_winner = "THREE_WAY" if label == "mls" else "MONEYLINE"
        market_margin = {"nhl": "PUCK_LINE", "mlb": "RUN_LINE", "mls": "HANDICAP"}.get(label, "SPREAD")
        available = {market_winner: p, market_margin: margin, "TOTAL": total}
        raw_ref = put({"kind": "NATIVE_ROW", "event_id": eid, "model_id": model,
                       "stage_ref": stage_ref, "row": source})
        input_ref = put({"kind": "INPUTS", "event_id": eid, "model_id": model,
                         "cutoff_utc": cutoff, "input_snapshot_hash": source.get("input_snapshot_hash"),
                         "model_state_config_hash": source.get("model_state_config_hash"),
                         "raw_row_ref": raw_ref, "stage_ref": stage_ref})
        for market, value in available.items():
            slot = {"event_id": eid, "product_identity": "FORECASTING", "market": market,
                    "model_id": model, "cohort_id": cohort, "evaluation_window_id": window}
            slots.append(slot)
            slot_ref = put({"kind": "EXPECTED_SLOT", **slot, "stage_ref": stage_ref,
                            "population_scope": "NATIVE_SCHEDULE_CENSUS_NOT_FULL_SLATE_CERTIFIED"})
            status = "AVAILABLE" if market == market_winner else "POINT_FORECAST_ONLY"
            has_value = verified and value is not None and bool(model)
            head = {market_winner: "winner", market_margin: "margin", "TOTAL": "total"}[market]
            row = {"schema_version": SCHEMA, "record_id": "native:" + label + ":" + eid + ":" + market,
                   **slot, "league": label.upper(), "event_start_utc": source.get("start_time_utc"),
                   "event_finality": "SCHEDULED", "contract_id": None, "qualification": "NO_PICK",
                   "action_authority": "OFF", "official_units": 0, "claim_stage": "PREGAME",
                   "record_kind": "NUMERICAL" if has_value else "COVERAGE",
                   "gate_receipts": {}, "winner_product_status": "NOT_EXECUTED",
                   "margin_product_status": "NOT_EXECUTED", "total_product_status": "NOT_EXECUTED",
                   "current_context_coverage": source.get("current_context_coverage", "REDUCED" if label == "nfl" else "UNKNOWN"), "raw_source_ref": raw_ref,
                   "native_status": source.get("forecast_status"), "home": source.get("home_team"),
                   "away": source.get("away_team"), "winner": None, "winner_probability": None,
                   "simulated_winner_probability": None, "projected_winner_margin": None,
                   "projected_total": None, "market_status": "NO_AUTHENTIC_EXACT_LINE_COMPARISON"}
            row["denominator_key"] = [slot[k] for k in ("product_identity", "market", "model_id", "cohort_id", "evaluation_window_id")]
            if not has_value:
                reason = source.get("reason") or ("INTEGRATION_OMISSION" if verified else "NATIVE_OUTPUT_UNVERIFIED")
                row.update(expected_slot_ref=slot_ref, coverage_reason=reason,
                           forecast_status="NOT_EXECUTED" if verified else "INPUT_BLOCKED")
                if not verified:
                    row[head + "_product_status"] = "INPUT_BLOCKED"
            else:
                row[head + "_product_status"] = status
                row.update(forecast_frozen_at_utc=generated, input_hashes=[input_ref])
                forecast = {"kind": "FORECAST", "event_id": eid, "model_id": model, "market": market,
                            "raw_row_ref": raw_ref, "stage_ref": stage_ref}
                if market == market_winner:
                    row.update(winner=winner, winner_probability=p, simulated_winner_probability=simulated)
                    forecast.update(winner=winner, home=source.get("home_team"), away=source.get("away_team"),
                                    winner_probability=p, simulated_winner_probability=simulated)
                    row["simulation_draws_ref"] = put({"kind": "SIMULATED_WINNER_COUNTS", "event_id": eid,
                        "model_id": model, "wins": int(round(simulated * daily.DRAWS)),
                        "draw_count": daily.DRAWS, "native_draw_ref": source.get("simulation"), "stage_ref": stage_ref})
                else:
                    field = "projected_total" if market == "TOTAL" else "projected_winner_margin"
                    row[field] = value
                    forecast[field] = value
                row["forecast_ref"] = put(forecast)
                h1 = put({"kind": "H1", "event_id": eid, "model_id": model, "market": market,
                    "forecast_frozen_at_utc": generated, "event_start_utc": row["event_start_utc"],
                    "input_hashes": [input_ref], "forecast_ref": row["forecast_ref"], "distribution_ref": None,
                    "stage_ref": stage_ref, "evidence_scope": "VERIFIED_NATIVE_RESEARCH_OUTPUT",
                    "canonical_registration": False, "provider_authenticity_proven": False})
                row["gate_receipts"] = {"H1": {"status": "PASS", "at_utc": generated, "evidence_digest": h1}}
            records.append(row)
    return records, slots, (cohort, window)


def load_sources(day, inputs, daily, manifest_binding):
    """Only this boundary can add trusted objects for production admission."""
    objects, records, slots, stages, natives, consumed, cohorts = {}, [], [], {}, [], [], []
    census_complete = True
    check_binding = manifest_binding["sha256"] is not None or bool(os.getenv("RUN_MANIFEST_MODE"))
    def put(value):
        ref = object_ref(value)
        objects[ref] = value
        return ref
    metadata_error = None
    try:
        metadata = resolve_producer_metadata(daily)
    except Exception as exc:
        metadata = {"run_id": os.getenv("GITHUB_RUN_ID"), "attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
                    "source_commit": os.getenv("GITHUB_SHA"), "artifacts": []}
        metadata_error = str(exc)
    run_id, attempt = metadata["run_id"], metadata["attempt"]
    for label in ("raw-operational", "raw-recovery", *daily.LEAGUES):
        name = f"evidence-{label}-{day}-{run_id}-{attempt}"
        root = inputs / name
        try:
            if metadata_error:
                raise ValueError(metadata_error)
            matches = [a for a in metadata["artifacts"] if a.get("name") == name]
            if len(matches) != 1:
                raise ValueError("EXACT_SOURCE_ARTIFACT_REQUIRED")
            artifact = matches[0]
            workflow = artifact.get("workflow_run", {})
            if str(workflow.get("id")) != run_id or workflow.get("head_sha") != metadata["source_commit"]:
                raise ValueError("SOURCE_ARTIFACT_PRODUCER_MISMATCH")
            archive_sha = verify_artifact_archive(artifact, root, daily)
            refusal_path = root / "transport_gate.json"
            if label == "nhl" and refusal_path.is_file():
                refusal = daily.read(refusal_path)
                if (refusal.get("schema") != "sports.nhl_transport_gate.v1"
                        or refusal.get("status") != "TRANSPORT_REFUSED"
                        or refusal.get("date") != day or refusal.get("run_id") != run_id
                        or refusal.get("run_attempt") != attempt or refusal.get("action_authority") is not False):
                    raise ValueError("NHL_TRANSPORT_REFUSAL_IDENTITY")
                # A refusal-only archive carries the declaration and can never admit native rows.
                if check_binding and refusal.get("run_start_manifest") != manifest_binding:
                    raise ValueError("STAGE_RUN_START_MANIFEST_BINDING")
                stages[label] = {**refusal, "artifact": name, "archive_digest": archive_sha}
                consumed.append(put({"kind": "VERIFIED_ARTIFACT", "artifact_id": artifact["id"],
                    "archive_digest": archive_sha, "name": name, "stage_receipt": refusal}))
                continue
            daily.verify_manifest(root, "stage_manifest.json")
            r = daily.read(root / "stage_receipt.json")
            if (r.get("schema") != "sports.daily_card_stage.v1" or r.get("stage") != label
                    or r.get("date") != day or r.get("run_id") != run_id or r.get("run_attempt") != attempt
                    or r.get("code_sha") != metadata["source_commit"] or r.get("action_authority") is not False
                    or r.get("official_units") != 0 or r.get("qualification") != "NO_PICK"):
                raise ValueError("STAGE_RECEIPT_IDENTITY")
            if check_binding:
                daily.run_start_manifest.verify_stage(root, r, manifest_binding)
            stage_ref = put({"kind": "VERIFIED_ARTIFACT", "artifact_id": artifact["id"], "name": name,
                "archive_digest": archive_sha, "stage_manifest_sha256": daily.digest(root / "stage_manifest.json"),
                "stage_receipt_sha256": daily.digest(root / "stage_receipt.json"), "stage_receipt": r})
            consumed.append(stage_ref)
            stages[label] = {**r, "artifact": name, "archive_digest": archive_sha,
                             "stage_manifest_sha256": daily.digest(root / "stage_manifest.json")}
            if not r.get("card"):
                if label in daily.LEAGUES and (r.get("native_scheduled") != 0
                        or r.get("status") not in {"NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE", daily.EMPTY_FBS_STATUS}):
                    census_complete = False
                continue
            if r.get("status") not in {"VERIFIED_NATIVE_OUTPUT", "PARTIAL_NATIVE_OUTPUT"}:
                raise ValueError("BLOCKED_STAGE_MUST_NOT_EMIT_CARD")
            path = daily.inside(root, r["card"])
            if daily.digest(path) != r.get("card_sha256"):
                raise ValueError("CARD_READBACK_HASH")
            card = daily.read(path)
            if label == "cbb":
                verify_cbb_native(root, card, r, daily)
            else:
                checked = daily.verify_draws(path, day, label)
                for key in ("native_forecast_count", "verified_event_ids", "late_event_ids", "retained_winner_draws_verified"):
                    if checked[key] != r.get(key):
                        raise ValueError("STAGE_NATIVE_REPLAY_MISMATCH:" + key)
            if len(card["forecasts"]) != r.get("native_scheduled"):
                census_complete = False
                stages[label]["coverage_denominator_status"] = "UNKNOWN_NATIVE_CENSUS_INCOMPLETE"
            adapted, expected, cohort = native_records(label, card, r, stage_ref, put, daily)
            records.extend(adapted)
            slots.extend(expected)
            cohorts.append(cohort)
            natives.append((label, path, r["card_sha256"]))
            # Preserve the newer main-branch review companion without granting
            # typed forecast/settlement admission to its separate distributions.
            review_path = path.with_name("forecast_review.json")
            if label in {"nfl", "cbb"} and (root / "forecast_review.json").is_file():
                review_path = root / "forecast_review.json"
            stages[label]["review_sidecar_status"] = "NOT_AVAILABLE"
            if review_path.is_file():
                try:
                    review = daily.read(review_path)
                    if (review.get("schema") != "sports.cross_league_forecast_review.v1"
                            or review.get("league") != label or review.get("phase") != "pregame"
                            or review.get("action_authority") is not False
                            or review.get("parent_card_sha256") != gate.content_digest(card)):
                        raise ValueError("FORECAST_REVIEW_PARENT_OR_SCOPE_MISMATCH")
                    natives.append((label, review_path, daily.digest(review_path)))
                    stages[label]["review_sidecar_status"] = "RETAINED_RESEARCH_ONLY_NOT_ADMITTED"
                    stages[label]["review_sidecar_path"] = "native/" + label + "/forecast_review.json"
                except (OSError, ValueError, TypeError, KeyError) as exc:
                    stages[label]["review_sidecar_status"] = "REFUSED"
                    stages[label]["review_sidecar_reason"] = str(exc)
        except Exception as exc:
            if label in daily.LEAGUES:
                census_complete = False
            stages[label] = {"status": "MISSING_OR_INVALID_ARTIFACT", "artifact": name, "reason": str(exc)}
    provenance = {"execution_run_id": run_id, "execution_attempt": int(attempt) if str(attempt).isdigit() else None,
        "source_commit": metadata["source_commit"], "invoking_run_id": run_id, "consumed_artifact_digests": consumed}
    if consumed and not metadata_error:
        bundle = put({"kind": "VERIFIED_ARTIFACT_SET", "date": day, "artifacts": consumed})
        provenance["consumed_artifact_digests"] = [bundle, *consumed]
        provenance["source_run_evidence_ref"] = put({"kind": "SOURCE_RUN", "run_id": run_id,
            "attempt": int(attempt), "source_commit": metadata["source_commit"], "artifact_ref": bundle,
            "artifact_refs": [bundle, *consumed], "repository": REPOSITORY, "date": day, "server_run": metadata["run"]})
    resolver = gate.EvidenceResolver(objects, trusted_refs=set(objects), allowed_registry_refs=set())
    return {"records": records, "resolver": resolver, "provenance": provenance, "expected_slots": slots if census_complete else None,
        "context": {"approved_cohorts": cohorts, "expected_slots": slots, "source_provenance": provenance},
        "stages": stages, "jobs": json.loads(os.getenv("JOB_RESULTS", "{}")), "native_files": natives,
        "aggregate_claims": [], "source_objects": objects}
