"""Read the dated recovery dispositions without changing frozen historical registries."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from harness import recovery_jobs as recovery

ROOT = Path(__file__).resolve().parents[1]
RC = ROOT / "docs/releases/2026-12-05-cbb-rc"
DISPOSITIONS = RC / "recovery-dispositions.json"


def digest(row):
    return hashlib.sha256(
        json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


WNBA = "RJ-005-WNBA-FEATURE-PIPELINE"
REFRESH = "RJ-010-WNBA-PROSPECTIVE-REFRESH"
DECISION = "2026-12-26T23:39:39Z"
WNBA_PARENT = "bb9c12449f76c6d53e4e549a0291a2f194820b961110df80e564c12549441fc2"


def wnba_successors(parent):
    """Close the historical attempt as failed. No missing slot can become credit."""
    if digest(parent) != WNBA_PARENT:
        raise ValueError("Reconcile changed RJ-005 evidence")
    failed, error = recovery.advance(
        parent, now_utc=DECISION, units_done=11, status=recovery.FAILED_TERMINAL,
        disposition="UNRESOLVABLE_WITH_STATED_REASON",
        note="Owner authorized historical failure at 11/17. Six rolling slots lack "
             "authenticated assignments and pre-tip captures. Permanent quarantine. "
             "Neither the archived team reports nor new captures can fill those slots.")
    if error:
        raise ValueError(error)
    failed["permanently_excluded"] = list(parent["quarantine"]["objects"])
    failed["next_run_utc"] = None
    # Prospective refresh owns the continuing holds. No historical unit transfer.
    refresh = recovery._job(
        REFRESH, "Verify five current WNBA feature components before any future use",
        parent["owner_subsystem"], "2026-12-27T08:11:00Z", "2027-01-02T08:11:00Z",
        5, parent["blocks"], notes="Inspect the next WNBA inventory and independent pre-tip "
        "captures. A calendar alone earns no unit. No activation, grading or overlay.")
    refresh.update(components=list(parent["components"]), created_at_utc=DECISION,
                   historical_credit=0, action_authority=False, eligible_for_features=False,
                   eligible_for_grading=False, market_overlay=False)
    return failed, refresh


def current_jobs(as_of=None):
    registry = recovery.load(ROOT / recovery.JOBS_PATH)
    record = json.loads(DISPOSITIONS.read_bytes())
    if (
        hashlib.sha256((RC / "result-successor.json").read_bytes()).hexdigest()
        != record["result_sha256"]
    ):
        raise ValueError(
            "Historical migration evidence differs from the approved successor"
        )
    for key, change in record["jobs"].items():
        parent = registry[key]
        if digest(parent) != change["parent_sha256"]:
            raise ValueError(
                "Recovery disposition must be reconciled with changed parent: " + key
            )
        row, error = recovery.advance(
            parent,
            now_utc=record["decided_at_utc"],
            status=change["status"],
            units_done=change["units_done"],
            disposition=change.get("disposition"),
            note=change["reason"],
        )
        if error:
            raise ValueError(error)
        if "phases" in change:
            row["phases"] = {**parent["phases"], **change["phases"]}
        if "quarantine" in change:
            row["quarantine"] = change["quarantine"]
        registry[key] = row
    # Append a verified successor. Neither legacy registry nor December 5 disposition changes.
    from scripts import rj006_recovery as nfl
    parent = registry[nfl.JOB]
    if digest(parent) != "d308c62ed4d8887e3b1bcb00e3c5f985ee98a836116b3b7072d2a2bb7e879ae0":
        raise ValueError("Reconcile changed RJ-006 parent")
    proof = nfl.verify(ROOT)
    row, error = recovery.advance(
        parent, now_utc="2026-12-20T23:40:12Z", status=recovery.BLOCKED_EXTERNAL,
        units_done=4, note="Restored immutable v2, v1 invalidation and original source pins. "
        "Raw schedule and PBP verified in owner backup. No activation or workflow arming.")
    if error:
        raise ValueError(error)
    # Active lookup restores only the historical offline research identity.
    # No model deserialization, prediction, forecast registration or policy change.
    from scripts import nfl_shadow_registry, replay_nfl_source
    entry = nfl_shadow_registry.lookup(ROOT)
    nfl.require(entry["model_id"] == "nfl.rs.epa_logit_ridge.v0_2.shadow"
                and entry["role"] == "REGULAR_SEASON_OFFLINE_SHADOW"
                and entry["forecast_authority"] == "NONE" and entry["official_units"] == 0
                and entry["registry_sha256"] == "2efa3b4ee8e998c4e13323f89c3c01bf0e15de1c2bb870cb72483bd2ae5b50e7"
                and all(entry[k] is False for k in ("action_authority","default_eligible",
                    "forecast_registration","live_authority","market_overlay","prospective_paper_armed",
                    "publication_eligible")), "OFFLINE_SCOPE")
    replay = (ROOT/replay_nfl_source.REPLAY).read_bytes()
    nfl.require(json.loads(replay) == replay_nfl_source.checked_metadata(ROOT), "FEATURE_METADATA")
    row, error = recovery.advance(
        row, now_utc="2026-12-20T23:43:29Z", status=recovery.BLOCKED_EXTERNAL,
        units_done=5, note="Resolved original NFL role through active isolated offline registry. "
        "Source replay was local. Current hosted readback checks metadata only. Prospective workflow unarmed.")
    if error:
        raise ValueError(error)
    row["verified_recovery"] = dict(proof, offline_lookup=True, registry_activated=True,
                                    model_id=entry["model_id"], role=entry["role"],
                                    registry_sha256=entry["registry_sha256"],
                                    source_replay_sha256=hashlib.sha256(replay).hexdigest(),
                                    default_eligible=False,prospective_paper_armed=False)
    row["remaining_components"] = parent["components"][5:]
    from scripts import rj006_acceptance
    row["verified_recovery"]["paper_validation"] = rj006_acceptance.verify(ROOT)
    # The frozen offline registry remains unarmed. An independently pinned
    # weekly policy ran on main after the scheduled Daily Card completed.
    from scripts import rj006_scheduled
    scheduled = rj006_scheduled.verify(ROOT)
    row, error = recovery.advance(
        row, now_utc="2026-12-23T03:39:07Z", status=recovery.COMPLETE, units_done=6,
        disposition="RESTORED", note="Scheduled paper run 51148309807 verified at review. "
        "Week 16 frozen before kickoff. No release, registration or qualification credit.")
    if error:
        raise ValueError(error)
    row["verified_recovery"].update(scheduled_paper=scheduled, scheduled_activation_proven=True,
                                    parent_prospective_paper_armed=False, prospective_paper_armed=True)
    row["remaining_components"] = []
    registry[nfl.JOB] = row
    from scripts import rj005_archive
    registry[rj005_archive.JOB]["historical_readback"] = rj005_archive.verify(ROOT)
    at = as_of if as_of is not None else datetime.now(timezone.utc)
    if at >= datetime.fromisoformat(DECISION.replace("Z", "+00:00")):
        if REFRESH in registry:
            raise ValueError("Duplicate prospective WNBA job")
        registry[WNBA], registry[REFRESH] = wnba_successors(registry[WNBA])
    return registry
