"""Validate CBB research collection from its pinned pregame and grading receipts."""

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path

from scripts import cbb_calibration_study as runner
from scripts import current_recovery, standing_health_triage as triage
from research import cbb_calibration_extension as study
from harness import recovery_jobs
from harness.release_gate import verify_artifact

ROOT, RC = current_recovery.ROOT, current_recovery.RC
CANDIDATE = RC / "candidate.json"
PUBLIC = "data/research/cbb_study_receipts"
HOLDS = {
    "RJ-005-WNBA-FEATURE-PIPELINE": "historical WNBA availability",
    "RJ-006-NFL-MODEL-RESTORATION": "historical NFL model lineage",
}


def validate_jobs(jobs):
    report = recovery_jobs.status_report(jobs, datetime.now(timezone.utc).isoformat())
    if report["integrity_problems"]:
        raise ValueError(str(report["integrity_problems"]))
    # Cross-check both WNBA records against the independently reconstructed registry.
    # Only the historical quarantine belongs to this frozen CBB candidate.
    expected = current_recovery.current_jobs()
    for name in (current_recovery.WNBA, current_recovery.REFRESH):
        if name not in jobs or jobs[name] != expected[name]:
            raise ValueError("Unassessed recovery dependency: " + name)
    excluded = []
    for key, job in jobs.items():
        # Completion of the separate NFL paper policy grants no access
        # to quarantined historical objects. Validate their scope even
        # after recovery and reject unknown aliases of a held job.
        if key != job["job_id"]:
            raise ValueError("Unassessed recovery dependency: " + key)
        if key == current_recovery.REFRESH:
            continue
        failed_history = key == current_recovery.WNBA and job["status"] == recovery_jobs.FAILED_TERMINAL
        restored_paper = (
            key == "RJ-006-NFL-MODEL-RESTORATION"
            and job["status"] == recovery_jobs.COMPLETE
            and job.get("terminal_disposition") == "RESTORED"
            and job["units_done"] == job["units_total"] == 6
            and job.get("verified_recovery", {}).get("scheduled_activation_proven") is True
        )
        if job["status"] in recovery_jobs.TERMINAL_STATUSES and key not in HOLDS:
            continue
        quarantine = job.get("quarantine", {})
        if (
            key not in HOLDS
            or (job["status"] != recovery_jobs.BLOCKED_EXTERNAL and not restored_paper and not failed_history)
            or quarantine.get("status") != "QUARANTINED"
            or quarantine.get("scope") != HOLDS[key]
            or not quarantine.get("objects")
            or quarantine.get("eligible_for_features") is not False
            or quarantine.get("eligible_for_grading") is not False
        ):
            raise ValueError("Unassessed recovery dependency: " + key)
        excluded.append(key)
    return sorted(excluded)


def assess(day, source, graded, pre_sha, receipt_sha):
    S = runner.scorer
    pre = S.pinned(source / "pregame.json", pre_sha)
    rec = S.pinned(graded / "study-day.json", receipt_sha)
    protocol, protocol_sha = runner.protocol(day)
    if (
        pre["date"] != day
        or rec["date"] != day
        or pre["action_authority"] is not False
        or rec["action_authority"] is not False
        or pre["protocol_sha256"] != protocol_sha
        or rec["pregame_sha256"] != pre_sha
    ):
        raise ValueError("CBB date, parent, protocol or authority mismatch")
    if pre["schema"] == "sports.cbb_empty_study_day.v1":
        if (
            rec["schema"] != "sports.cbb_verified_empty_study_day.v1"
            or rec["eligible_ids"] != []
            or rec.get("pregame_census")
            != runner.empty_census(source / "reconciliation", day)
            or pre["evidence"] != rec["pregame_census"]
            or rec["postgame_census"] != runner.empty_census(graded / "postgame", day)
        ):
            raise ValueError("Invalid empty-slate evidence")
        return dict(date=day, scheduled=0, eligible=0, verified_empty=True)
    if (
        pre["schema"] != "sports.cbb_study_pregame.v1"
        or pre["native_commit"] != runner.NATIVE
        or rec["schema"] != "sports.cbb_extended_day.v1"
        or set(pre["files"])
        != {"card.json.gz", "panel.json.gz", "board.json", "public-market.json"}
    ):
        raise ValueError("Invalid native receipt")
    files = pre["files"]
    for name, expected in files.items():
        if study.sha(source / name) != expected:
            raise ValueError("Pregame input changed: " + name)
    panel = S.pinned(source / "panel.json.gz", files["panel.json.gz"])
    market = S.pinned(source / "public-market.json", files["public-market.json"])
    board = S.pinned(source / "board.json", files["board.json"])
    raw_card = gzip.decompress((source / "card.json.gz").read_bytes())
    card = json.loads(raw_card)
    if (
        card["league"] != "CBB"
        or card["date"] != day
        or card["action_authority"] is not False
        or card["official_release_eligible"] is not False
        or board["date"] != day
        or panel["date"] != day
        or board["panel_sha256"] != files["panel.json.gz"]
        or rec["market_sha256"] != files["public-market.json"]
        or hashlib.sha256(raw_card).hexdigest() != panel["native_card_sha256"]
        or any(not row["event_id"].startswith("CBB:") for row in panel["rows"])
    ):
        raise ValueError("Cross-sport or unbound study input")
    grade = rec["grade"]
    if grade != json.loads((graded / "grade.json").read_bytes()):
        raise ValueError("Grade differs from study receipt")
    binding = grade["input_sha256"]
    ats_hash = protocol["ats"]["file_sha256"]
    total_hash = runner.protocol("2026-12-19")[0]["totals"]["file_sha256"]
    expected = dict(
        protocol=protocol_sha,
        panel=files["panel.json.gz"],
        close_board=files["board.json"],
        close_capture=study.sha(graded / "closing/benchmark.json"),
        ats_model=ats_hash,
        total_model=total_hash,
        finals=study.sha(graded / "finals.json")
        if (graded / "finals.json").exists()
        else None,
    )
    if binding != expected:
        raise ValueError("Grading artifacts differ from frozen identities")
    closing = runner.closes.verify_capture(
        source / "board.json",
        graded / "closing",
        expected_sha256=binding["close_capture"],
    )
    ats = S.pinned(study.BASE / "frozen_ats_calibrator.json", ats_hash)
    total = S.pinned(study.BASE / "cbb_total_location_fit.json", total_hash)
    finals = (
        S.pinned(graded / "finals.json", binding["finals"])
        if binding["finals"]
        else None
    )
    replay = S.score(panel, protocol, ats, total, board, closing, finals)
    public = study.supplement(panel, market, finals, replay, ats)
    counts = replay["counts"]
    eligible = sorted(
        row["event_id"]
        for row in panel["rows"]
        if row["status"] == "FORECAST_GENERATED"
    )
    if (
        replay
        != {
            k: v
            for k, v in grade.items()
            if k not in {"created_at_utc", "input_sha256"}
        }
        or public != rec["public"]
        or rec["eligible_ids"] != eligible
        or pre["eligible"] != counts["eligible"]
        or pre["scheduled"] != counts["scheduled"]
        or pre["public_pretip_spreads"] != public["offered"]
    ):
        raise ValueError("Source replay differs from stored study receipt")
    return dict(
        date=day,
        scheduled=counts["scheduled"],
        eligible=counts["eligible"],
        public_spreads=public["offered"],
        public_grades=len(public["contracts"]),
        verified_finals=counts["verified_finals"],
        authenticated_spreads=counts["spread_close"],
    )


def validate(day, source, graded, pre_sha, receipt_sha):
    september, defects = verify_artifact(
        ROOT / "data/acquisition/2026-09-03_update.json",
        ROOT / "data/releases/2026-09-03_release.json",
    )
    if (
        defects
        or september["contract_problems"]
        or september["global_status"] != "BLOCKED"
    ):
        raise ValueError("September release history differs from its source")
    # Validate the quarantine records and historical chain before allowing isolation.
    register = json.loads((ROOT / triage.REGISTER).read_bytes())
    sessions = triage.read_sessions(ROOT / triage.LEDGER)
    structural = [
        err for card in register["issues"] for err in triage.validate_card(card, ROOT)
    ]
    if structural or not sessions:
        raise ValueError("Invalid release register evidence: " + str(structural))
    quarantined = validate_jobs(current_recovery.current_jobs())
    return dict(
        scope="CBB_RESEARCH_COLLECTION",
        receipt=assess(day, source, graded, pre_sha, receipt_sha),
        quarantined_jobs=quarantined,
        status="PASS",
        official_release_eligible=False,
        official_units=0,
    )


def candidate():
    spec = json.loads(CANDIDATE.read_bytes())
    assessment = validate(
        spec["date"],
        ROOT / PUBLIC / spec["date"] / "pregame",
        ROOT / spec["graded_dir"],
        spec["pregame_sha256"],
        spec["receipt_sha256"],
    )
    if assessment != spec["expected"]:
        raise ValueError("Release candidate differs from validated assessment")
    return assessment


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--date")
    cli.add_argument("--pregame", type=Path)
    cli.add_argument("--graded", type=Path)
    cli.add_argument("--pregame-sha256")
    cli.add_argument("--receipt-sha256")
    args = cli.parse_args()
    inputs = (
        args.date,
        args.pregame,
        args.graded,
        args.pregame_sha256,
        args.receipt_sha256,
    )
    if any(inputs) and not all(inputs):
        cli.error(
            "A daily check requires the date, both directories and both receipt hashes"
        )
    print(json.dumps(validate(*inputs) if all(inputs) else candidate(), sort_keys=True))


if __name__ == "__main__":
    main()
