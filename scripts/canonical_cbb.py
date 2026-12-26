"""Prospective winner-only admission of the pinned men's D-I native artifact."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

import numpy as np

from scripts import training_boundary as boundary
from scripts import canonical_forecasts as canonical
from scripts import daily_card_workflow as daily
from scripts.register_mlb_calibration import dt, registry_lock, utcnow

PROOF_FILES = ("stage_manifest.json", "stage_receipt.json", "verification.json",
               "inputs/manifest.json", "reconciliation/manifest.json", "reconciliation/coverage.json")
MODEL = "cbb.men.d1.opponent_adjusted_score_residual.v1.research"
SHA = re.compile("[a-f0-9]{64}")


def download(artifact, destination, context):
    """Read by GitHub artifact ID; verify the server's SHA-256 before extracting."""
    destination.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryFile() as archive:
        endpoint = f"repos/{context['repository']}/actions/artifacts/{artifact['id']}/zip"
        for attempt in range(3):
            archive.seek(0)
            archive.truncate()
            try:
                subprocess.run(["gh", "api", endpoint], stdout=archive, stderr=subprocess.PIPE, check=True)
                break
            except subprocess.CalledProcessError as exc:
                stderr = exc.stderr or b""
                print(stderr.decode(errors="replace").rstrip(), file=sys.stderr)
                if attempt == 2 or not re.search(rb"\bHTTP (?:500|502|503|504)\b", stderr):
                    raise
                time.sleep(2 ** attempt)
        archive.seek(0)
        if "sha256:" + hashlib.file_digest(archive, "sha256").hexdigest() != artifact["digest"]:
            raise ValueError("CBB_ARTIFACT_ARCHIVE_HASH")
        with zipfile.ZipFile(archive) as z:
            names = z.namelist()
            if len(names) != len(set(names)) or any(
                    name.startswith("/") or ".." in Path(name).parts for name in names):
                raise ValueError("CBB_ARTIFACT_ARCHIVE_PATH")
            z.extractall(destination)


def validate_stage(stage, receipt, day):
    boundary.forward_record(receipt)
    boundary.check_stage(stage)
    card = boundary.forward_json(stage / "native/card.json", references=True)
    card_sha = daily.digest(stage / "native/card.json")
    verifier = daily.read(stage / "verification.json")
    inputs = daily.read(stage / "inputs/manifest.json")
    reconciliation = daily.read(stage / "reconciliation/manifest.json")
    scheduled = card["forecasts"]
    ids = [r["event_id"] for r in scheduled]
    generated = [r["event_id"] for r in scheduled if r["forecast_status"] == "FORECAST_GENERATED"]
    if (card.get("schema") != "sports.cbb.shadow_card.v1" or card.get("league") != "CBB"
            or card.get("date") != day or card.get("model", {}).get("model_id") != MODEL
            or any(card.get(key) is not False for key in
                   ("market_input", "canonical_registration", "official_release_eligible", "action_authority"))
            or receipt.get("scope") != "CBB_MENS_D1_NATIVE_RECONCILIATION"
            or receipt.get("cbb_code_sha") != daily.CBB_COMMIT or receipt.get("card") != "native/card.json"
            or receipt.get("card_sha256") != card_sha or verifier.get("card_sha256") != card_sha
            or verifier.get("status") != "PASS" or verifier.get("qualification") != "DIAGNOSTIC_ONLY"
            or verifier.get("action_authority") is not False or len(ids) != len(set(ids))
            or len(ids) != card["scheduled"] or receipt["native_scheduled"] != len(ids)
            or receipt["held_or_excluded_rows"] != len(ids) - len(generated)
            or verifier["frozen_rows"] != len(ids) or verifier["forecasts_replayed"] != len(generated)
            or len(generated) != card["forecast_count"] or len(generated) != receipt["native_forecast_count"]
            or generated != receipt["verified_event_ids"]
            or verifier["paired_draws_replayed"] != len(generated) * daily.DRAWS
            or receipt["retained_paired_draws_verified"] != verifier["paired_draws_replayed"]):
        raise ValueError("CBB_NATIVE_VERIFICATION_BINDING")
    if (inputs["date"] != day or reconciliation["date"] != day.replace("-", "")
            or daily.digest(stage / "inputs/manifest.json") != card["input_manifest_sha256"]
            or daily.digest(stage / "reconciliation/manifest.json") != card["reconciliation_manifest_sha256"]
            or daily.digest(stage / "reconciliation/coverage.json") != card["reconciliation_coverage_sha256"]
            or reconciliation["coverage_sha256"] != card["reconciliation_coverage_sha256"]):
        raise ValueError("CBB_SOURCE_MANIFEST_BINDING")
    cutoff = dt(card["as_of_utc"])
    for parent, rows, finished in (("inputs", inputs["entries"], inputs["captured_at_utc"]),
                                   ("reconciliation", reconciliation["sources"], reconciliation["finished_at_utc"])):
        if not rows or not 0 <= (cutoff - dt(finished)).total_seconds() <= 6 * 3600:
            raise ValueError("CBB_SOURCE_CAPTURE_CLOCK")
        for source in rows:
            if (not source["url"] or dt(source["retrieved_at_utc"]) > dt(finished)
                    or daily.digest(daily.inside(stage / parent, source["file"])) != source["sha256"]):
                raise ValueError("CBB_SOURCE_RECEIPT_BINDING")
    canonical.firewall(card)
    return stage / "native/card.json"


def winner(card, row, draw_path):
    event = row["event_id"]
    snap, proof, sim = row["model_input_snapshot"], row["schedule_reconciliation"], row["simulation"]
    deadline = min(dt(row["start_time_utc"]), dt(proof["ncaa_start_time_utc"]))
    if (not all(isinstance(snap[field], str) and snap[field] for field in ("hn", "an", "h", "a", "id"))
            or snap["hn"] == snap["an"] or not re.fullmatch(r"CBB:[0-9]+", event) or event != "CBB:" + snap["id"]
            or (snap["hn"], snap["an"]) != (row["home_team"], row["away_team"])
            or not snap["h"] or not snap["a"] or snap["h"] == snap["a"] or snap["d1"] is not True
            or dt(snap["utc"]) != dt(row["start_time_utc"]) or snap["state_sha256"] != card["state_sha256"]
            or canonical.identity(snap) != row["input_snapshot_hash"]
            or canonical.identity(card["model"]) != row["model_state_config_hash"] or row["model_id"] != MODEL
            or row["settlement"] != "FULL_GAME_INCLUDING_OVERTIME" or row["source_status"] != "STATUS_SCHEDULED"
            or row["action_authority"] is not False or row["qualification"] != "NO_PICK"
            or proof["capture_manifest_sha256"] != card["reconciliation_manifest_sha256"]
            or proof["coverage_sha256"] != card["reconciliation_coverage_sha256"]
            or dt(row["pregame_cutoff_utc"]) != deadline or dt(proof["pregame_cutoff_utc"]) != deadline
            or not dt(card["as_of_utc"]) <= dt(card["generated_at_utc"]) < deadline
            or any(type(row[k]) not in (float, int) or not 0 <= row[k] <= 1 for k in ("p_home_win", "p_home_win_sim"))):
        raise ValueError("CBB_WINNER_IDENTITY_OR_CHRONOLOGY")
    if (sim["file"] != event.split(":")[1] + ".npz" or daily.digest(draw_path) != sim["sha256"]
            or sim["n"] != daily.DRAWS or sim["rng"] != "numpy.PCG64" or type(sim["seed"]) is not int):
        raise ValueError("CBB_PAIRED_DRAW_FILE_BINDING")
    with np.load(draw_path, allow_pickle=False) as archive:
        home, away = archive["home"], archive["away"]
        if (set(archive.files) != {"home", "away"} or home.shape != (daily.DRAWS,) or away.shape != home.shape
                or home.dtype != "<i4" or away.dtype != "<i4" or np.any(home == away)
                or float((home > away).mean()) != row["p_home_win_sim"]
                or hashlib.sha256(np.column_stack((home, away)).tobytes()).hexdigest() != sim["packed_pair_sha256"]):
            raise ValueError("CBB_PAIRED_WINNER_BINDING")
    key = canonical.identity({"league": "CBB", "event_id": event, "model_id": MODEL})
    return {**{k: row[k] for k in ("event_id", "model_id", "model_state_config_hash", "input_snapshot_hash",
                                   "home_team", "away_team", "start_time_utc", "pregame_cutoff_utc")},
            "receipt_id": key, "league": "CBB", "output_hash": canonical.identity(row),
            "card_date": card["date"], "probabilities": {"analytic": row["p_home_win"], "simulation": row["p_home_win_sim"]},
            "draw_file_sha256": sim["sha256"], "product": "home_win_binary", "unsupported_products": ["cover", "total"],
            "evaluation_cohort": "PROSPECTIVE_RESEARCH_SOURCE_UNVERIFIED", "source_provenance": "NOT_INDEPENDENTLY_VERIFIED",
            "certified_calibration_eligible": False, "publication_eligibility": "NOT_EVALUATED",
            "predictive_validation": "NOT_ASSESSED", "action_authority": False, "official_units": 0}


def freeze(source, target):
    """Install only complete content-addressed files. Interrupted preparations are reusable."""
    boundary.forward_path(source)
    boundary.forward_path(target)
    expected = target.stem
    if target.exists():
        if daily.digest(target) != expected:
            raise ValueError("CBB_FROZEN_BYTES_CONFLICT")
        return
    target.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        try:
            with source.open("rb") as handle:
                shutil.copyfileobj(handle, tmp)
            tmp.flush()
            os.fsync(tmp.fileno())
            if daily.digest(tmp.name) != expected:
                raise ValueError("CBB_BYTES_CHANGED_BEFORE_FREEZE")
            os.replace(tmp.name, target)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def verify_receipt(root, receipt):
    boundary.forward_record(receipt)
    card_sha = receipt["card_sha256"]
    if not SHA.fullmatch(card_sha) or not SHA.fullmatch(receipt["draw_file_sha256"]):
        raise ValueError("CBB_RECEIPT_HASH_INVALID")
    card_path = root / "cards" / (card_sha + ".json")
    card = boundary.forward_json(card_path)
    source = {k: root / "cbb-proof" / (v + ".json") for k, v in receipt["proof_sha256"].items() if SHA.fullmatch(v)}
    for path in source.values():
        boundary.check_file(path)
    if (set(source) not in (set(PROOF_FILES), {*PROOF_FILES, "stage-provenance.json"}) or daily.digest(card_path) != card_sha
            or any(daily.digest(path) != receipt["proof_sha256"][k] for k, path in source.items())):
        raise ValueError("CBB_REGISTERED_PROOF_HASH")
    manifest = daily.read(source["stage_manifest.json"])
    stage = daily.read(source["stage_receipt.json"])
    verifier = daily.read(source["verification.json"])
    artifact = receipt["artifact"]
    if stage.get("provenance_sha256") or "stage-provenance.json" in source:
        sha = stage.get("provenance_sha256")
        if not sha or sha != receipt["proof_sha256"].get("stage-provenance.json") or manifest.get("stage-provenance.json") != sha:
            raise ValueError("CBB_REGISTERED_STAGE_PROVENANCE_HASH")
        saved = daily.read(source["stage-provenance.json"])
        if saved["producer"] != stage["producer"] or saved["card_content_sha256"] != canonical.identity(card):
            raise ValueError("CBB_REGISTERED_STAGE_PROVENANCE_BINDING")
    if (artifact.get("repository") != "georgemunoz1-ui/sports-model" or stage["stage"] != "cbb"
            or stage["scope"] != "CBB_MENS_D1_NATIVE_RECONCILIATION"
            or receipt["card_date"] != stage["date"] or card["date"] != stage["date"]
            or any(manifest.get(k) != receipt["proof_sha256"][k] for k in PROOF_FILES if k != "stage_manifest.json")
            or manifest.get("native/card.json") != card_sha or stage["card_sha256"] != card_sha
            or verifier["card_sha256"] != card_sha or verifier["status"] != "PASS"
            or stage["cbb_code_sha"] != receipt["native_code_commit"] or stage["code_sha"] != artifact["code_commit"]
            or stage["run_id"] != str(receipt["run_id"]) or artifact["run_id"] != receipt["run_id"]
            or artifact["name"] != f"evidence-cbb-{card['date']}-{stage['run_id']}-{stage['run_attempt']}"
            or type(artifact["id"]) is not int or artifact["id"] < 1 or not re.fullmatch("sha256:[a-f0-9]{64}", artifact["digest"])
            or not dt(card["generated_at_utc"]) <= dt(artifact["created_at"]) <= dt(receipt["registered_at_utc"])
            or dt(receipt["registered_at_utc"]) >= dt(receipt["pregame_cutoff_utc"])):
        raise ValueError("CBB_REGISTERED_ARTIFACT_OR_CLOCK")
    rows = [r for r in card["forecasts"] if r["event_id"] == receipt["event_id"] and r["forecast_status"] == "FORECAST_GENERATED"]
    if len(rows) != 1:
        raise ValueError("CBB_REGISTERED_EVENT_MISSING")
    expected = winner(card, rows[0], root / "draws" / (receipt["draw_file_sha256"] + ".npz"))
    if any(receipt.get(k) != v for k, v in expected.items()):
        raise ValueError("CBB_REGISTERED_WINNER_CONFLICT")


def register(card_path, artifact, context, root):
    from scripts.register_daily_card import select_artifact, verify_stage_provenance
    boundary.forward_record(artifact)
    boundary.forward_path(root / "registry.json")
    card = boundary.forward_json(card_path, references=True)
    select_artifact({"artifacts": [artifact], "total_count": 1}, "cbb", context)
    stage = card_path.parents[1]
    boundary.check_stage(stage)
    pin = daily.digest(card_path)
    proof = {k: daily.digest(stage / k) for k in PROOF_FILES}
    bound_artifact = {**{k: artifact[k] for k in ("id", "digest", "name", "created_at")},
                      "repository": context["repository"], "code_commit": context["source_sha"], "run_id": int(context["run_id"])}
    observed = dt(bound_artifact["created_at"])
    if observed < dt(card["generated_at_utc"]):
        raise ValueError("CBB_ARTIFACT_BEFORE_GENERATION")
    held, records = {}, []
    for row in card["forecasts"]:
        if row["forecast_status"] == "UNAVAILABLE" and row.get("reason"):
            held[row["event_id"]] = row["reason"]
            continue
        if row["forecast_status"] != "FORECAST_GENERATED" or not re.fullmatch(r"CBB:[0-9]+", row["event_id"]):
            raise ValueError("CBB_EVENT_OR_STATUS_INVALID")
        draws = card_path.parent / (row["event_id"].split(":")[1] + ".npz")
        records.append((winner(card, row, draws), draws))
    path = root / "registry.json"
    added, existing, prior, late = [], [], [], []
    with registry_lock(path):
        registry = boundary.forward_json(path) if path.exists() else {"schema": canonical.SCHEMA, "forecasts": {}}
        if registry["schema"] != canonical.SCHEMA:
            raise ValueError("CBB_REGISTRY_SCHEMA")
        candidates = {}
        for record, draws in records:
            key = record["receipt_id"]
            previous = registry["forecasts"].get(key)
            if previous:
                verify_receipt(root, previous)
                if previous["card_sha256"] == pin and previous["artifact"] == bound_artifact:
                    existing.append(key)
                else:
                    prior.append(key)
            elif dt(utcnow()) >= dt(record["pregame_cutoff_utc"]):
                late.append(record["event_id"])
            else:
                candidates[key] = record
        if candidates:
            stage_receipt = daily.read(stage / "stage_receipt.json")
            verify_stage_provenance(stage, card_path, stage_receipt, context)
            proof["stage-provenance.json"] = stage_receipt["provenance_sha256"]
            for record, draws in records:
                if record["receipt_id"] in candidates:
                    freeze(draws, root / "draws" / (record["draw_file_sha256"] + ".npz"))
            freeze(card_path, root / "cards" / (pin + ".json"))
            for k, sha in proof.items():
                freeze(stage / k, root / "cbb-proof" / (sha + ".json"))
        # Prepare and fsync first, then recheck the live writer clock immediately before the atomic replacement.
        # If a deadline crosses during serialization, discard that preparation and retry the remaining rows.
        while candidates:
            now = utcnow()
            if dt(now) < observed:
                raise ValueError("CBB_ARTIFACT_AFTER_WRITER")
            for key, record in list(candidates.items()):
                if dt(now) >= dt(record["pregame_cutoff_utc"]):
                    late.append(record["event_id"])
                    del candidates[key]
                    registry["forecasts"].pop(key, None)
                else:
                    registry["forecasts"][key] = {**record, "card_sha256": pin, "proof_sha256": proof,
                        "artifact": bound_artifact, "run_id": bound_artifact["run_id"], "registered_at_utc": now,
                        "native_code_commit": daily.CBB_COMMIT}
            if candidates:
                with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False) as tmp:
                    try:
                        json.dump(registry, tmp, indent=2, sort_keys=True, allow_nan=False)
                        tmp.write("\n")
                        tmp.flush()
                        os.fsync(tmp.fileno())
                        if dt(utcnow()) >= min(dt(r["pregame_cutoff_utc"]) for r in candidates.values()):
                            continue
                        os.replace(tmp.name, path)
                        added.extend(candidates)
                        break
                    finally:
                        Path(tmp.name).unlink(missing_ok=True)
    status = "REGISTERED" if added else "ALREADY_REGISTERED" if existing or prior else "NO_GENERATED_WINNERS"
    if held and set(held.values()) == {"OUTSIDE_VERIFIED_D1_PAIR"} and not records:
        status = "ONLY_OUTSIDE_VERIFIED_D1_PAIRS"
    if late:
        status = "PARTIAL_REGISTRATION" if added or existing or prior else "BLOCKED"
    return {"status": status, "reason": "REGISTRATION_NOT_PREGAME" if late else None,
            "added": added, "existing": existing, "first_registration_retained": prior,
            "late_event_ids": late, "held_or_excluded": held, "product": "home_win_binary",
            "action_authority": False, "official_units": 0}
