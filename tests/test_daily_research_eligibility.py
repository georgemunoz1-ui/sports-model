import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml

from scripts import daily_research_eligibility as gate

RUN, ATTEMPT, SHA = "42", "1", "b" * 40
PROOF = {"run_id": RUN, "run_attempt": ATTEMPT, "checked_out_sha": SHA, "exit_code": 1,
         "release_clearance": False, "action_authority": False}
LOG = "\n".join((*gate.REQUIRED_CONTROLS, "[WARN] dataset freshness: last final 2026-09-02 (103d old)", f"[FAIL] {gate.FAILURE}",
                 *("       " + line for line in sorted(gate.OVERDUE)), "[OK ] next check",
                 "REPOSITORY_HEALTH_RED — 1 fail, 1 warn", "CURRENT_DATA_READINESS: STALE_SNAPSHOT",
                 f"Fix FAILs before new work: {[gate.FAILURE]}"))


def checks():
    steps = [{"name": name, "status": "completed", "conclusion": "success"} for name in sorted(gate.REQUIRED_STEPS)]
    steps.extend([{"name": gate.ENFORCEMENT, "status": "completed", "conclusion": "failure"},
                  {"name": "Post Run actions/setup-python@v5", "status": "completed", "conclusion": "skipped"}])
    return {"total_count": 1, "jobs": [{"name": "checks", "run_id": 42, "run_attempt": 1, "head_sha": SHA,
            "status": "completed", "conclusion": "failure", "steps": steps}]}


def test_cli_binds_uploaded_bytes_to_checks(tmp_path, monkeypatch):
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps(checks()))
    archive = tmp_path / "health.zip"
    with ZipFile(archive, "w") as z:
        z.writestr("receipt.json", json.dumps(PROOF))
        z.writestr("healthcheck.txt", LOG)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    monkeypatch.setattr("sys.argv", ["research-gate", "--jobs", str(jobs), "--archive", str(archive),
            "--digest", digest, "--run-id", RUN, "--attempt", ATTEMPT, "--sha", SHA])
    gate.main()
    with archive.open("ab") as f:
        f.write(b"changed")
    with pytest.raises(ValueError, match="digest"):
        gate.main()


@pytest.mark.parametrize("before,after", [
    ("11/17", "12/17"), ("RJ-006", "RJ-099"), ("1/6", "0/6"),
    ("       ! OVERDUE RJ-006", "       ! integrity error\n       ! OVERDUE RJ-006"),
    ("[OK ] next check", "[FAIL] extra"), ("1 fail, 1 warn", "2 fail, 1 warn"),
    ("CURRENT_DATA_READINESS: STALE_SNAPSHOT", ""), ("Fix FAILs before", "Aborted before"),
])
def test_other_health_or_missing_evidence_refuses(before, after):
    with pytest.raises(ValueError):
        gate.verify_health(PROOF, LOG.replace(before, after), RUN, ATTEMPT, SHA)


@pytest.mark.parametrize("change", [
    {"run_id": "41"}, {"run_attempt": "0"}, {"checked_out_sha": "a" * 40}, {"exit_code": True},
    {"exit_code": 0}, {"release_clearance": True}, {"action_authority": True},
])
def test_foreign_health_receipt_refuses(change):
    with pytest.raises(ValueError):
        gate.verify_health({**PROOF, **change}, LOG, RUN, ATTEMPT, SHA)


@pytest.mark.parametrize("name,result", [
    ("Offline contracts and native CLI smoke tests", "failure"), ("Lint workflow", "skipped"),
    ("Upload artifact", "cancelled"), ("Post checkout", "failure"), ("Set up job", None),
])
def test_unrelated_job_failures_cannot_be_overridden(name, result):
    data = checks()
    data["jobs"][0]["steps"].append({"name": name, "status": "completed", "conclusion": result})
    with pytest.raises(ValueError):
        gate.verify_checks(data, RUN, ATTEMPT, SHA)


def test_missing_offline_contracts_step_refuses():
    data = checks()
    steps = data["jobs"][0]["steps"]
    steps[:] = [step for step in steps if step["name"] != "Offline contracts and native CLI smoke tests"]
    with pytest.raises(ValueError, match="offline checks"):
        gate.verify_checks(data, RUN, ATTEMPT, SHA)


def test_cancelled_and_incomplete_attempts_refuse():
    data = checks()
    data["jobs"][0]["status"] = "in_progress"
    with pytest.raises(ValueError):
        gate.verify_checks(data, RUN, ATTEMPT, SHA)
    data = checks()
    data["total_count"] = 2
    with pytest.raises(ValueError):
        gate.verify_checks(data, RUN, ATTEMPT, SHA)
    with pytest.raises(ValueError):
        gate.verify_checks(checks(), RUN, "2", SHA)


def test_native_admission_requires_current_attempt_and_cannot_publish():
    path = Path(__file__).resolve().parents[1] / ".github/workflows/daily-card.yml"
    jobs = yaml.load(path.read_text(), Loader=yaml.BaseLoader)["jobs"]
    admission = jobs["native_admission"]
    condition = admission["if"]
    assert "!cancelled()" in condition and "pull_request" not in condition
    assert "needs.source_date.result == 'success'" in condition
    assert "needs.source_date.outputs.attempt == format('{0}', github.run_attempt)" in condition
    assert "needs.validate.result == 'skipped' && needs.checks.result == 'failure'" in condition
    assert "needs.checks.outputs.health_artifact_digest != ''" in condition
    assert admission["permissions"] == {"actions": "read", "contents": "read"}
    for name in ("register", "register_cbb", "finalize"):
        assert "validate" in jobs[name]["needs"] and "native_admission" not in jobs[name]["needs"]
        assert "needs.validate.result == 'success'" in jobs[name]["if"]

@pytest.mark.parametrize("line", gate.REQUIRED_CONTROLS)
def test_control_loss_cannot_pass(line):
    with pytest.raises(ValueError):
        gate.verify_health(PROOF, LOG.replace(line, ""), RUN, ATTEMPT, SHA)


@pytest.mark.parametrize("extra", ["[WARN] real money still 0 / unauthorized",
    "[WARN] sides verdict still NO_PROMOTE (R3)", "[WARN] future failure",
    "official_release_eligible: true", "accepted_risk_release_override: true"])
def test_authority_and_novel_warnings_refused(extra):
    with pytest.raises(ValueError):
        gate.verify_health(PROOF, extra + "\n" + LOG, RUN, ATTEMPT, SHA)


def test_research_only_scope(monkeypatch):
    from scripts import daily_card_workflow as d
    monkeypatch.setenv("DAILY_NATIVE_SCOPE", "research_only")
    assert d.research_only_stage()
    monkeypatch.setenv("DAILY_NATIVE_SCOPE", "")
    with pytest.raises(ValueError):
        d.research_only_stage()
    jobs = yaml.safe_load(Path(".github/workflows/daily-card.yml").read_text())["jobs"]
    for name in ("basketball_hockey", "cfb_card", "seasonal_models", "cbb_card", "nfl_card"):
        assert "needs.native_admission.outputs.scope" in jobs[name]["env"]["DAILY_NATIVE_SCOPE"]
        assert "write" not in jobs[name].get("permissions", {}).values()


def test_red_nfl_card_stops_before_supplements(tmp_path, monkeypatch):
    from scripts import daily_card_workflow as daily
    from scripts.daily_nfl_recovery import CHECKOUT_SHA, SEED_ID, WRAPPER_SHA256
    monkeypatch.setenv("DAILY_NATIVE_SCOPE", "research_only")
    monkeypatch.setattr(daily, "run", lambda *a, **kw: 0)
    daily.write(tmp_path / "winner.json", {})
    daily.write(tmp_path / "recovery_result.json", {
        "schema": "sports.daily_nfl_recovery.v1", "required_checkout_sha": CHECKOUT_SHA,
        "reviewed_seed_id": SEED_ID, "required_trace_wrapper_sha256": WRAPPER_SHA256,
        "action_authority": False, "official_units": 0, "model_refitted": False,
        "selected_default_changed": False, "status": "VERIFIED_NATIVE_OUTPUT",
        "card": "winner.json", "card_sha256": daily.digest(tmp_path / "winner.json")})
    r = daily.nfl_recovery("2026-12-12", tmp_path, tmp_path, tmp_path)
    assert r["card"] == "winner.json" and "nfl_product_index" not in r
    assert not (tmp_path / "forecast_review.json").exists()
    scope = r["nfl_settlement_execution"]
    assert scope["status"] == "NOT_RUN" and scope["issued_count"] == 0
    assert scope["products"] == ["moneyline", "margin", "total"]


def test_nfl_daily_contract_census():
    from scripts.nfl_contract_products import _verify_product_census
    held = [{"event_id": "A", "product": p} for p in ("margin", "total")]
    records = {("A", "moneyline"): {}}
    _verify_product_census({"A"}, {"A"}, records, held)
    for invalid in (held[:1], held + held, held + [{"event_id": "A", "product": "moneyline"}]):
        with pytest.raises(ValueError, match="NFL_PRODUCT_CENSUS_CONFLICT"):
            _verify_product_census({"A"}, {"A"}, records, invalid)
    with pytest.raises(ValueError, match="NFL_PRODUCT_CENSUS_CONFLICT"):
        _verify_product_census({"A"}, set(), records, held)


def test_diagnostic_readback_is_a_terminal_consumer():
    jobs = yaml.safe_load(Path(".github/workflows/daily-card.yml").read_text())["jobs"]
    name = "research_coverage_readback"
    assert jobs[name]["permissions"] == {"actions": "read", "contents": "read"}
    assert set(jobs[name]["needs"]) <= jobs.keys()
    assert "needs.source_date.outputs.attempt == format('{0}', github.run_attempt)" in jobs[name]["if"]
    for key, job in jobs.items():
        assert name not in job.get("needs", [])
