from pathlib import Path
import shutil
import pytest
from scripts import rj005_archive as a, current_recovery as c


def test_status_is_archive_only():
    job = c.current_jobs()[a.JOB]
    assert job["units_done"] == 11 and job["status"] == "FAILED_TERMINAL"
    assert job["terminal_disposition"] == "UNRESOLVABLE_WITH_STATED_REASON"
    assert job["units_total"] == 17 and job["next_run_utc"] is None
    assert job["permanently_excluded"] == [f"RJ-005-AVAILABILITY-{i:02}" for i in range(1, 7)]
    assert job["quarantine"]["objects"] == job["permanently_excluded"]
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


def test_historical_failure_does_not_release_or_backdate():
    from datetime import datetime, timezone
    from scripts import validate_cbb_collection_rc as rc
    from harness import wnba_feature_pipeline as pipeline
    previous = c.current_jobs(as_of=datetime(2026, 12, 25, tzinfo=timezone.utc))
    assert previous[a.JOB]["status"] == "BLOCKED_EXTERNAL" and c.REFRESH not in previous
    jobs = c.current_jobs()
    job, refresh = jobs[a.JOB], jobs[c.REFRESH]
    assert job["deadline_utc"] == previous[a.JOB]["deadline_utc"]
    assert refresh["units_done"] == 0 and refresh["units_total"] == 5
    assert not refresh["action_authority"] and not refresh["market_overlay"]
    assert pipeline.staleness_gate(157, [job])["status"] != pipeline.OK
    assert pipeline.staleness_gate(157, [refresh])["status"] == pipeline.OK
    report = c.recovery.status_report(jobs, "2026-12-26T23:50:00Z")
    assert all(report["open_blockers"][k] == [c.REFRESH] for k in job["blocks"])
    assert c.recovery.status_report(jobs, refresh["deadline_utc"])["n_overdue"] == 1
    for k, field, val in [(a.JOB,"units_done",17),(a.JOB,"status","COMPLETE"),
                          (c.REFRESH,"action_authority",True),(c.REFRESH,"blocks",[])]:
        with pytest.raises(ValueError, match="Unassessed recovery"):
            rc.validate_jobs({**jobs,k:{**jobs[k],field:val}})
    previous[a.JOB]["historical_readback"]["credited_pregame_units"] = 1
    with pytest.raises(ValueError, match="Reconcile changed"):
        c.wnba_successors(previous[a.JOB])
