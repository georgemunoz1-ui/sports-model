from datetime import timedelta
from pathlib import Path
import pytest
import yaml
from scripts import daily_slot as slot


def event(n, stamp="2026-12-23T15:44:54Z"):
    return dict(status="completed", conclusion="failure", id=n, run_number=n, run_attempt=1, head_sha="a"*40, run_started_at=stamp,
                head_branch="main", workflow_id=slot.WORKFLOW, event="schedule",
                repository=dict(full_name=slot.REPO), path=".github/workflows/daily-card.yml",
                created_at=stamp)


def prior(run, attempt):
    return dict(total_count=1, jobs=[dict(id=1,run_id=run,run_attempt=attempt,head_sha="a"*40,
                                        name="source_date",status="completed",conclusion="success")])


def judge(rows, *, target=189, cron=slot.PRIMARY, at="2026-12-23T15:45:02Z", load=prior, **extra):
    page = dict(workflow_runs=rows,total_count=len(rows))
    return slot.decide({**page, **extra}, rid=target, attempt=1, sha="a"*40, cron=cron,
                       now=slot.instant(at),load=load)


def test_late_creation_and_no_double_run():
    first, later = event(189), event(190)
    later["run_started_at"]="2026-12-23T15:45:00Z"
    out = judge([dict(later,status="pending"), first])
    assert out["creation_delay_seconds"] == 27234 and out["queue_seconds"] == 0
    assert out["admitted"] and out["late"]
    out = judge([dict(first, conclusion="failure"),later],target=190,cron=slot.RESERVE)
    assert not out["admitted"] and out["producer_run_id"]==189
    assert out["queue_seconds"] == 6
    assert judge([first],cron=slot.RESERVE)["admitted"]
    assert not judge([later,first],target=190,cron=slot.PRIMARY)["admitted"]


def test_slot_boundary_and_closed_inventory():
    with pytest.raises(ValueError):
        judge([event(189)], total_count=2)
    with pytest.raises(ValueError):
        judge([event(189)],cron="19 8 * * *")
    for edit in (dict(event="workflow_dispatch"),dict(head_branch="other"),dict(head_sha="b"*40),
                 dict(run_attempt=2),dict(workflow_id=444),dict(repository=dict(full_name="wrong")),
                 dict(created_at="2026-12-23T07:59:59Z"),dict(run_started_at="2026-12-23T17:00:00Z")):
        with pytest.raises(ValueError):
            judge([dict(event(189),**edit)])
    due = slot.instant("2026-12-23T08:11:00Z")
    for n in (0, 12, 15, 16):
        at=(due+timedelta(minutes=n)).isoformat()
        assert judge([event(189,at)])["late"] is (n>15)
    with pytest.raises(ValueError):
        judge([event(189,due.isoformat())],cron=slot.RESERVE)
    with pytest.raises(ValueError):
        judge([event(189)],at="2026-12-24T08:01:00Z")


def test_both_workflow_roots_protected():
    wf=yaml.load(Path(".github/workflows/daily-card.yml").read_text(),Loader=yaml.BaseLoader)
    assert tuple(x["cron"] for x in wf["on"]["schedule"])==slot.CRONS
    assert wf["concurrency"]=={"group":"daily-card-${{ github.ref }}","cancel-in-progress":"false"}
    jobs=wf["jobs"]
    assert jobs["slot_guard"]["permissions"]=={"contents":"read","actions":"read"}
    for job in ("checks","source_date"):
        assert jobs[job]["needs"]=="slot_guard"
        assert "needs.slot_guard.outputs.admit == 'true'" in jobs[job]["if"]
    assert "needs.slot_guard.outputs.day" in jobs["source_date"]["steps"][-1]["env"]["REQUESTED_DATE"]

def test_guard_retry_replacement_and_ambiguity():
    predecessor = dict(event(189), conclusion="cancelled")
    rows = [predecessor, event(190)]
    empty = lambda *args: dict(total_count=0, jobs=[])
    assert judge(rows, target=190, load=empty)["admitted"]
    assert not judge(rows, target=189)["admitted"]  # never retake a day after another writer
    def skipped(*args):
        page = prior(*args)
        page["jobs"][0]["conclusion"]="skipped"
        return page
    assert judge(rows, target=190, load=skipped)["admitted"]
    for load in (lambda *args: dict(total_count=1,jobs=[]), lambda *args: prior(188,1)):
        with pytest.raises(ValueError):
            judge(rows, target=190, load=load)
    with pytest.raises(ValueError):
        judge([event(189),event(190)],target=190,load=empty)
    assert judge([event(188,"2026-12-23T08:01:00Z"),event(189)])["admitted"]
