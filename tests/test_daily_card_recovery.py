import datetime as dt
import urllib.error
import urllib.parse

import pytest

from scripts import daily_card_recovery as recovery

DAY = dt.date(2026, 12, 4)
NOW = dt.datetime(2026, 12, 4, 15, tzinfo=dt.timezone.utc)
SHA = "a" * 40


def native(event="schedule", id=123, status="in_progress", conclusion=None, **fields):
    return {"event": event, "id": id, "workflow_id": 43, "head_branch": "main",
            "head_repository": {"full_name": recovery.REPOSITORY}, "repository": {"full_name": recovery.REPOSITORY},
            "created_at": "2026-12-04T13:00:00Z", "head_sha": SHA,
            "display_title": "Daily card scheduled" if event == "schedule" else "Daily card 2026-12-04",
            "status": status, "run_attempt": 1, "conclusion": conclusion, **fields}


class API:
    repository = recovery.REPOSITORY

    def __init__(self, runs=()):
        self.runs = list(runs)
        self.writes = []
        self.tags = {}
        self.jobs = []
        self.owner = None
        self.lost_response = False
        self.rejected = False
        self.clock = NOW
        self.status = "active"

    def request(self, method, route, payload=None):
        path, _, query = route.partition("?")
        if method == "POST":
            self.writes.append((path, payload))
            if self.rejected:
                raise urllib.error.HTTPError("https://api.github.com",403,"Forbidden",{},None)
            if self.lost_response:
                raise TimeoutError()
            return {"workflow_run_id": 125} if path.endswith("dispatches") else None
        if path == recovery.WORKFLOW:
            return {"id": 43, "path": ".github/workflows/daily-card.yml", "state": self.status}
        if path == "/git/ref/heads/main":
            return {"object": {"sha": SHA}}
        if path == recovery.WORKFLOW + "/runs":
            event = urllib.parse.parse_qs(query)["event"][0]
            # Include PR contamination independently of REST's event filter.
            selected = [r for r in self.runs if r["event"] == event or (event == "schedule" and r["event"] == "pull_request")]
            return {"total_count": len(selected), "workflow_runs": selected}
        if path.endswith("/artifacts"):
            return {"total_count": 0, "artifacts": []}
        if path.endswith("/attempts/1/jobs"):
            return {"total_count": len(self.jobs), "jobs": self.jobs}
        return next(r for r in self.runs if path == f"/actions/runs/{r['id']}")


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(recovery, "read_owner", lambda api, day: api.owner)
    monkeypatch.setattr(recovery, "read_tag_with_clock", lambda api, name: api.tags.get(name))
    monkeypatch.setattr(recovery, "acquire_tag",
                        lambda api, name, sha, payload: api.tags.setdefault(name, (payload,api.clock.isoformat()))[0])


def act(api, observe=False, now=NOW):
    api.clock = now
    return recovery.reconcile(api, DAY, now, observe, lambda id: pytest.fail("Unexpected download"))


def test_absent_requests_once_and_ignores_wrong_date_branch_and_pr():
    api = API([native(event="pull_request", id=126), native(id=127, head_branch="test"),
               native(event="workflow_dispatch", id=128, display_title="Daily card 2026-12-03"),
               native(id=129, created_at="2026-12-04T06:00:00Z")])
    before = act(api, True)
    assert before["action"] == "DISPATCH_MISSING_RUN" and not api.tags and not api.writes
    assert act(api)["run_id"] == 125
    assert act(api)["status"] == "PRIOR_REQUEST_AWAITS_RECONCILIATION"
    assert api.writes == [(recovery.WORKFLOW + "/dispatches", {"ref": "main", "inputs": {"date": str(DAY)}})]
    api.runs.append(native(event="workflow_dispatch", id=125))
    assert act(api)["run_id"] == 125 and len(api.writes) == 1


def test_timeout_does_not_repeat_and_late_native_is_followed():
    api = API()
    api.lost_response = True
    assert act(api)["status"] == "REQUEST_UNCONFIRMED"
    assert act(api, True)["status"] == "PRIOR_REQUEST_AWAITS_RECONCILIATION"
    api.runs.append(native())
    assert act(api)["status"] == "FOLLOWING_NATIVE_RUN" and len(api.writes) == 1


def test_owner_identifies_run_when_late_primary_and_recovery_overlap():
    api = API([native(), native(event="workflow_dispatch", id=124)])
    assert act(api)["status"] == "NATIVE_RUN_IDENTITY_PENDING"
    api.owner = {"run_id":"124","head_sha":SHA}
    result = act(api)
    assert result["owner_verified"] and result["run_id"] == 124 and not api.writes
    api.runs[1]["head_sha"] = "b" * 40
    with pytest.raises(ValueError, match="MISMATCH"):
        act(api)


def test_unknown_manual_request_and_early_clock_never_dispatch():
    api = API([native(event="workflow_dispatch", display_title="Daily Card Generation")])
    assert act(api)["status"] == "NATIVE_RUN_IDENTITY_PENDING"
    assert act(API(), now=NOW.replace(hour=9))["status"] == "AWAITING_PRIMARY_SCHEDULE"
    with pytest.raises(ValueError, match="CURRENT_PACIFIC"):
        act(API(), now=NOW.replace(day=5))
    api = API()
    api.status = "disabled_manually"
    assert act(api)["status"] == "WORKFLOW_DISABLED" and not api.writes


def failed_before_models(api):
    api.jobs = [{"id":1,"name":"checks","conclusion":"failure",
                 "steps":[{"name":recovery.REGRESSION_DOWNLOAD,"conclusion":"failure"}]},
                {"id":2,"name":"validate","conclusion":"skipped","steps":[]}]


def test_known_preproducer_failure_retries_same_id_once_only():
    api = API([native(status="completed", conclusion="failure")])
    failed_before_models(api)
    assert act(api, True)["action"] == "RETRY_PREPRODUCER_FAILURE" and not api.tags
    assert act(api)["status"] == "RETRY_REQUESTED"
    assert act(api)["status"] == "PRIOR_REQUEST_AWAITS_RECONCILIATION"
    assert api.writes == [("/actions/runs/123/rerun", {})]
    api.runs[0]["run_attempt"] = 2
    assert act(api)["status"] == "ARTIFACT_MISSING" and len(api.writes) == 1


def test_product_or_registration_execution_blocks_full_retry():
    api = API([native(status="completed", conclusion="failure")])
    failed_before_models(api)
    api.jobs[1]["conclusion"] = "success"
    assert act(api)["status"] == "ARTIFACT_MISSING" and not api.writes


@pytest.mark.parametrize("result", ["PARTIAL","EMPTY","COVERAGE_RECORDED"])
def test_handoff_preserves_partial_full_and_empty_results(monkeypatch,result):
    api = API([native(status="completed",conclusion="failure")])
    monkeypatch.setattr(recovery, "verify_handoff", lambda **kw: {"status":result, "artifact_id":77})
    out = act(api)
    assert out["status"] == result and out["artifact_id"] == 77 and not api.tags and not api.writes


def test_list_failure_must_never_mean_no_run():
    api = API()
    old = api.request
    api.request = lambda method, path, payload=None: (
        {"total_count":2,"workflow_runs":[]} if "/runs?" in path else old(method,path,payload))
    with pytest.raises(ValueError, match="INCOMPLETE_ACTIONS_SEARCH"):
        act(api)
    assert not api.tags and not api.writes


def test_silent_crash_before_post_allows_one_delayed_second_request(monkeypatch):
    api = API()
    real_acquire = recovery.acquire_tag
    def crash_after_reservation(*args):
        real_acquire(*args)
        raise InterruptedError()
    monkeypatch.setattr(recovery, "acquire_tag", crash_after_reservation)
    with pytest.raises(InterruptedError):
        act(api)
    monkeypatch.setattr(recovery, "acquire_tag", real_acquire)
    assert not api.writes
    assert act(api, now=NOW+dt.timedelta(minutes=29))["status"] == "PRIOR_REQUEST_AWAITS_RECONCILIATION"
    retry = act(api, now=NOW+dt.timedelta(minutes=31))
    assert retry["status"] == "DISPATCH_REQUESTED" and retry["sequence"] == 2 and len(api.writes) == 1
    assert act(api, now=NOW+dt.timedelta(hours=2))["status"] == "RECOVERY_REQUESTS_EXHAUSTED"
    assert len(api.writes) == 1


def test_second_rejection_exhausts_budget_and_never_hides_late_native_run():
    api = API()
    api.rejected = True
    assert act(api)["status"] == "REQUEST_REJECTED"
    assert act(api, now=NOW+dt.timedelta(hours=1))["status"] == "REQUEST_REJECTED"
    assert act(api, now=NOW+dt.timedelta(hours=2))["status"] == "RECOVERY_REQUESTS_EXHAUSTED"
    api.runs.append(native())
    assert act(api, now=NOW+dt.timedelta(hours=2))["status"] == "FOLLOWING_NATIVE_RUN"
    assert len(api.writes) == 2


def test_prior_slate_accepts_late_readback_but_never_recovers(monkeypatch):
    yesterday = NOW + dt.timedelta(days=1)
    api = API([native(status="completed", conclusion="success")])
    monkeypatch.setattr(recovery, "verify_handoff", lambda **kw: {"status":"PARTIAL","artifact_id":92})
    assert act(api, observe=True, now=yesterday)["artifact_id"] == 92
    assert act(API(), observe=True, now=yesterday)["status"] == "HISTORICAL_NATIVE_RUN_ABSENT"
    with pytest.raises(ValueError,match="CURRENT_PACIFIC"):
        act(api, now=yesterday)
    assert not api.writes and not api.tags


def test_early_utc_on_next_calendar_day_still_recovers_the_current_pacific_date():
    evening = dt.datetime(2026,12,5,1,47,tzinfo=dt.timezone.utc)
    api = API()
    assert act(api,now=evening)["status"] == "DISPATCH_REQUESTED"
    assert api.writes[0][1]["inputs"]["date"] == str(DAY)


def test_racing_reconciler_does_not_post_after_losing_the_intent(monkeypatch):
    api = API()
    def another_wins(api, name, revision, intent):
        return {**intent, "nonce":"someone-else"}
    monkeypatch.setattr(recovery, "acquire_tag", another_wins)
    assert act(api)["status"] == "PRIOR_REQUEST_AWAITS_RECONCILIATION" and not api.writes


def test_stale_tag_clock_cannot_grant_an_early_second_request():
    api = API()
    act(api)
    name = f"daily-card-recovery-dispatch/{DAY}"
    record,_ = api.tags[name]
    api.tags[name] = (record,"2026-12-03T10:00:00Z")
    with pytest.raises(ValueError,match="CLOCK"):
        act(api)
    assert len(api.writes) == 1


def test_merged_workflow_reads_by_default_and_only_opt_in_can_dispatch():
    from pathlib import Path
    import yaml
    source = (Path(__file__).resolve().parents[1] / ".github/workflows/daily-card-recovery.yml").read_text()
    jobs = yaml.safe_load(source)["jobs"]
    assert "vars.DAILY_CARD_AUTORECOVERY == 'enabled' && !inputs.observe_only" in jobs["recover"]["if"]
    assert "github.event_name != 'workflow_run'" in jobs["recover"]["if"]
    assert jobs["recover"]["permissions"] == {"actions":"write","contents":"write"}
    assert " --recover " in str(jobs["recover"]["steps"])
    assert "(inputs.observe_only || vars.DAILY_CARD_AUTORECOVERY != 'enabled')" in jobs["readback"]["if"]
    assert "github.event.workflow_run.event == 'schedule'" in jobs["readback"]["if"]
    assert jobs["readback"]["permissions"] == {"actions":"read","contents":"read"}
    assert "--observe-only" in str(jobs["readback"]["steps"])


def test_cli_without_explicit_write_flag_remains_read_only(tmp_path,monkeypatch):
    import json
    import sys
    out = tmp_path / "receipt.json"
    monkeypatch.setattr(sys,"argv",["recovery","--output",str(out)])
    monkeypatch.setenv("GH_TOKEN","present-but-not-authorized-for-this-invocation")
    def check(api, day, now, observe_only, download):
        assert observe_only is True
        return {"status":"RECOVERY_AVAILABLE"}
    monkeypatch.setattr(recovery,"reconcile",check)
    assert recovery.main() == 0
    assert json.loads(out.read_text())["observe_only"] is True
