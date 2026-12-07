"""Read-only source archive checks; no NFL model execution."""
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from scripts import daily_card_workflow as daily, forecast_provenance as ledger

DAY, RUN, ATTEMPT = "2026-12-07", "47800696576", "1"


@pytest.fixture
def capture(tmp_path, monkeypatch):
    # Original hosted nfl-weekly-game-status and the exact operational manifest,
    # schedule, 3 adjacent-day scoreboard responses and their source receipts.
    archive = Path(__file__).with_name("fixtures") / "dec07_nfl_weekly_capture.zip"
    assert sha256(archive.read_bytes()).hexdigest() == "e2c2a74c23c2a92ba27f854500b6ee26ae06c778107162bfb2d0263a848bb480"
    with ZipFile(archive) as z:
        z.extractall(tmp_path)
    root = tmp_path / f"evidence-raw-operational-{DAY}-{RUN}-{ATTEMPT}"
    (tmp_path / "operational").rename(root)
    op = daily.read(root / "stage_receipt.json")
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    return tmp_path, {"raw-operational": {**op, "artifact": root.name,
                                          "stage_manifest_sha256": daily.digest(root / "stage_manifest.json")},
                      "nfl": {"status": "BLOCKED_OR_FAILED"}}


def change_capture(inputs, **fields):
    root = inputs / "nfl-weekly-status"
    path = root / "capture_result.json"
    path.write_text(json.dumps({**daily.read(path), **fields}))
    (root / "stage_manifest.json").write_text(json.dumps(daily.manifest(root, "stage_manifest.json")))


def test_dec7_weekly_source_independent_of_worker(capture):
    inputs, stages = capture
    evidence, findings = ledger.weekly_nfl_readback(inputs, stages, DAY, RUN, ATTEMPT)
    assert evidence["status"] == "HELD_STALE_EDITION" and evidence["weekly_status_input_consumed"] is False
    (hold,) = findings
    assert (hold["event_id"], hold["reason"], hold["captured_before_scheduled_start"]) == (
        "2026_13_DAL_SEA", "NFL_REPORT_EDITION_STALE", True)
    assert hold["observed_utc"] == "2026-12-05T22:01:00Z"
    assert hold["retrieved_utc"] == "2026-12-07T10:33:02.522406+00:00"
    assert hold["start_time_utc"] == "2026-12-08T01:15:00+00:00"
    assert hold["source_url"] == "https://www.nfl.com/news/nfl-week-13-injury-report-2026-season"
    assert hold["source_sha256"] == "1f34989218d29cc9bc0f3bcc12ce91c38859ebfb6454602abe28b9edaeb8ee97"


@pytest.mark.parametrize("fields, reason", [
    ({"status": "CAPTURED_SOURCE_ONLY"}, "NFL_WEEKLY_CAPTURE_DISPOSITION"),
    ({"operational_stage_manifest_sha256": "0" * 64}, "NFL_WEEKLY_OPERATIONAL_MANIFEST_BINDING"),
    ({"source_code_sha": "a" * 40}, "NFL_WEEKLY_CAPTURE_RUN_BINDING"),
    ({"scheduled_fixtures": []}, "NFL_WEEKLY_FIXTURE_BINDING"),
    ({"receipt_sha256": "1" * 64}, "NFL_WEEKLY_OFFICIAL_SOURCE_BINDING"),
])
def test_even_an_empty_nfl_worker_cannot_mask_invalid_capture(capture, fields, reason):
    inputs, stages = capture
    stages["nfl"]["status"] = "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE"
    change_capture(inputs, **fields)
    with pytest.raises(ValueError, match=reason):
        ledger.weekly_nfl_readback(inputs, stages, DAY, RUN, ATTEMPT)


def test_missing_sidecar_requires_positive_empty_nfl_evidence(tmp_path):
    inputs = tmp_path
    stages = {"nfl": {"status": "BLOCKED_OR_FAILED"}}
    with pytest.raises(ValueError, match="NFL_WEEKLY_CAPTURE_MISSING"):
        ledger.weekly_nfl_readback(inputs, stages, DAY, RUN, ATTEMPT)
    stages["nfl"]["status"] = "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE"
    evidence, issues = ledger.weekly_nfl_readback(inputs, stages, DAY, RUN, ATTEMPT)
    assert evidence["status"] == stages["nfl"]["status"] and not issues


def test_worker_and_independent_source_failure_both_reach_refusal(capture, monkeypatch):
    inputs, stages = capture
    monkeypatch.setenv("GITHUB_RUN_ID", RUN)
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", ATTEMPT)
    monkeypatch.setenv("DOWNLOAD_OUTCOME", "success")
    op_root = inputs / stages["raw-operational"]["artifact"]
    # Bind the reduced schedule-only test archive as an operational stage.
    # The actual injury HTML, receipt and capture clocks are unchanged.
    base = op_root / DAY / "operational"
    report = daily.read(base / "report.json")
    report["sources"] = [r for r in report["sources"] if r["league"] == "nfl" and r["kind"] == "schedule"
                         and any(f"dates={d}" in r["url"] for d in ("20261206", "20261207", "20261208"))]
    report["nfl_sources"] = [r for r in report["nfl_sources"] if r["filename"] == "games.csv"]
    report["binary_sources"] = []
    (base / "report.json").write_text(json.dumps(report))
    (base / "nfl/receipt.json").write_text(json.dumps(report["nfl_sources"]))
    (base / "manifest.json").write_text(json.dumps(daily.manifest(base)))
    op_receipt = daily.read(op_root / "stage_receipt.json")
    (op_root / "stage_receipt.json").write_text(json.dumps(
        {**op_receipt, "bundle_manifest_sha256": daily.digest(base / "manifest.json")}))
    (op_root / "stage_manifest.json").write_text(json.dumps(daily.manifest(op_root, "stage_manifest.json")))
    change_capture(inputs, operational_stage_manifest_sha256=daily.digest(op_root / "stage_manifest.json"))
    nfl = inputs / f"evidence-nfl-{DAY}-{RUN}-{ATTEMPT}"
    daily.write(nfl / "stage_receipt.json", {**op_receipt, "stage": "nfl", "status": "BLOCKED_OR_FAILED",
                "reason": "ImportError:cannot import name 'availability' from 'models.current'"})
    daily.write(nfl / "stage_manifest.json", daily.manifest(nfl, "stage_manifest.json"))
    output = inputs / "aggregate"
    with pytest.raises(ValueError, match="REQUIRED_INPUT_STAGE_INCOMPLETE"):
        daily.finalize(DAY, inputs, output)
    failures = daily.read(output.with_name("aggregate-admission-refusal.json"))["failures"]
    assert any(f.get("stage") == "nfl" and f["gate"] == "coverage" and "ImportError" in f["reason"] for f in failures)
    assert any(f.get("event_id") == "2026_13_DAL_SEA" and f["reason"] == "NFL_REPORT_EDITION_STALE" for f in failures)
    assert not output.exists()
