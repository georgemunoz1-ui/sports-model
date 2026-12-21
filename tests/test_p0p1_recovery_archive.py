from pathlib import Path
import shutil
import pytest
from scripts import rj005_archive as a, current_recovery as c


def test_status_is_archive_only():
    job = c.current_jobs()[a.JOB]
    assert job["units_done"] == 11 and job["status"] == "BLOCKED_EXTERNAL"
    report = job["historical_readback"]
    assert report["archive_sections"] == 5 and report["credited_pregame_units"] == 0
    assert report["teams"]["WAS"] == "UNRESOLVED_TEAM_OMITTED"
    assert not report["eligible_for_features"] and not report["eligible_for_grading"]


def test_corrupt_pdf_stops_readback(tmp_path):
    shutil.copytree(c.ROOT/a.BASE, tmp_path/a.BASE)
    incident = Path("data/audit/2026-08-25_system_failure_wnba_feature_pipeline.json")
    (tmp_path/incident).parent.mkdir(parents=True)
    shutil.copyfile(c.ROOT/incident, tmp_path/incident)
    a.verify(tmp_path)
    for pdf in (tmp_path/a.BASE).glob("*.pdf"):
        original = pdf.read_bytes()
        pdf.write_bytes(original + b"changed")
        with pytest.raises(ValueError, match="REPORT_DIGEST"):
            a.verify(tmp_path)
        pdf.write_bytes(original)


def test_paper_accepted_distinct_from_scheduled_activation(tmp_path):
    from scripts import rj006_acceptance as proof
    status = proof.verify(c.ROOT)
    assert status["trigger"] == "pull_request"
    assert status["scheduled_activation_proven"] is False
    path = tmp_path / "other.zip"
    path.write_bytes(b"wrong run")
    with pytest.raises(ValueError, match="PAPER_ZIP"):
        proof.verify(c.ROOT, path)
