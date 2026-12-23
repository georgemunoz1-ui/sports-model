"""Verify complete published surfaces and keep refused independent producer evidence."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import daily_card_workflow as workflow
from scripts import visible_card, forecast_provenance


@pytest.fixture
def original_stage(tmp_path, monkeypatch):
    day = "2026-12-05"
    for key, value in {"GITHUB_RUN_ID": "17", "GITHUB_RUN_ATTEMPT": "1", "GITHUB_ACTIONS": "false",
                       "DOWNLOAD_OUTCOME": "success"}.items():
        monkeypatch.setenv(key, value)
    inputs = tmp_path / "inputs"
    stage = inputs / f"evidence-cbb-{day}-17-1"
    source = stage / "card.json"
    cutoff = day + "T13:00:00Z"
    producer = forecast_provenance.execution()
    card = {"league": "cbb", "date": day, "as_of_utc": cutoff, "generated_at_utc": day + "T13:01:00Z",
            "scheduled": 1, "forecasts": [{"event_id": "test-case", "away_team": "Visitors", "home_team": "Hosts",
                "start_time_utc": day + "T20:00:00Z", "forecast_status": "FORECAST_GENERATED",
                "model_id": "test.cbb", "model_state_config_hash": "1" * 64, "input_snapshot_hash": "2" * 64,
                "simulation": {"seed": 1234, "rng": "fixture"}, "p_home_win": .516,
                "p_home_win_sim": .492, "home_margin": 1.0, "total": 140}]}
    for subdir, entries, pin in (("inputs", "entries", "input_manifest_sha256"),
                                 ("reconciliation", "sources", "reconciliation_manifest_sha256")):
        raw = stage / subdir / "raw.json"
        workflow.write(raw, {"fixture": subdir})
        manifest = raw.parent / "manifest.json"
        workflow.write(manifest, {entries: [{"file": raw.name, "url": f"https://test.invalid/{subdir}",
                    "sha256": workflow.digest(raw), "retrieved_at_utc": cutoff}]})
        card[pin] = workflow.digest(manifest)
    workflow.write(source, card)
    common = {"date": day, "run_id": "17", "run_attempt": "1", "action_authority": False,
              "producer": producer, "code_sha": producer["commit"]}
    receipt = {**common, "stage": "cbb", "status": "VERIFIED_NATIVE_OUTPUT", "card": source.name,
               "card_sha256": workflow.digest(source), "verified_event_ids": ["test-case"],
               "native_scheduled": 1, "native_forecast_count": 1}
    workflow.write(stage / "stage-provenance.json", forecast_provenance.stage_evidence(stage, receipt, card))
    receipt["provenance_sha256"] = workflow.digest(stage / "stage-provenance.json")
    workflow.write(stage / "stage_receipt.json", receipt)
    workflow.write(stage / "stage_manifest.json", workflow.manifest(stage, "stage_manifest.json"))
    for league in ("raw-operational", "raw-recovery", *workflow.LEAGUES):
        if league == "cbb":
            continue
        other = inputs / f"evidence-{league}-{day}-17-1"
        if league.startswith("raw-"):
            kind = league.removeprefix("raw-")
            bundle = other / day / kind
            raw = bundle / "raw" / "empty.json"
            workflow.write(raw, {"events": []})
            raw_hash = workflow.digest(raw)
            captures = [{"league": lg, "kind": "schedule", "url": workflow.SCHEDULE_BASE +
                         route + "/scoreboard?dates=" + d + "&limit=1000", "status": "CAPTURED", "http_status": 200,
                         "raw_path": "raw/empty.json", "raw_sha256": raw_hash, "requested_at_utc": cutoff,
                         "retrieved_at_utc": cutoff} for lg, route in workflow.ROUTES.items()
                        for d in ("20261204", "20261205", "20261206")]
            for capture in captures:
                capture["final_url"] = capture["url"]
            nfl_sources = []
            if kind == "operational":
                # The archived NFL calendar has 272 2026 fixtures and no Dec 5 game.
                from zipfile import ZipFile
                schedule = bundle / "nfl/games.csv"
                schedule.parent.mkdir()
                with ZipFile(Path(__file__).parent / "fixtures/dec07_nfl_weekly_capture.zip") as archive:
                    schedule.write_bytes(archive.read("operational/2026-12-07/operational/nfl/games.csv"))
                schedule_sha = workflow.digest(schedule)
                nfl_sources = [{"filename": "games.csv", "sha256": schedule_sha, "status": "captured",
                                "source_url": workflow.NFL_URL, "requested_at_utc": cutoff, "retrieved_at_utc": cutoff}]
                workflow.write(bundle / "nfl/receipt.json", nfl_sources)
            workflow.write(bundle / "report.json", {"date": day, "timezone": workflow.PACIFIC.key, "nfl_sources": nfl_sources,
                           "action_authority": False, "source_capture_only": True, "sources": captures})
            workflow.write(bundle / "manifest.json", workflow.manifest(bundle))
            result = {"status": "ACQUIRED", "bundle": f"{day}/{kind}", "source_failures": 0,
                      "bundle_manifest_sha256": workflow.digest(bundle / "manifest.json")}
            if kind == "operational":
                from scripts import source_workflow as sw
                scan = bundle.parent / "source-checks"
                def synthetic_nhl(directory, date, code, url):
                    raw = directory / "NHL.raw"
                    workflow.write(raw, dict(currentDate=day, games=[], gameWeek=[dict(date=day,numberOfGames=0)]))
                    return dict(league=code, date_et=day, url=url, final_url=url, http=200, historical_only=False,
                                retrieved_utc=cutoff, status="NO_MATCHED_FIXTURES", events=[],
                                file=raw.name, sha256=workflow.digest(raw))
                with patch.object(sw.schedules, "capture", synthetic_nhl):
                    sw.acquire_schedules(day, scan, {"NHL"})
                result.update(schema="sports.daily_card_stage.v1", finished_at_utc=cutoff,
                              schedule_scan_sha256=workflow.digest(scan/"scan.json"))
        elif league == "cfb":
            native = other / "retained_card.json"
            workflow.write(native, {"league": league, "card_date": day, "scheduled_game_count": 0, "forecasts": []})
            census = other / "cfb_scope_census.json"
            source_proof = {}
            for kind in ("operational", "recovery"):
                parent = inputs / f"evidence-raw-{kind}-{day}-17-1"
                source_proof[kind + "_artifact_binding"] = {"stage_manifest_sha256": workflow.digest(parent / "stage_manifest.json"),
                                                            "report_sha256": workflow.digest(parent / day / kind / "report.json")}
            workflow.write(census, {**common, **source_proof, "status": workflow.EMPTY_FBS_STATUS, "source_scope_zero_verified": True,
                                    "independent_full_slate_census_verified": False, "native_card_sha256": workflow.digest(native)})
            result = {"status": workflow.EMPTY_FBS_STATUS, "source_scope_census": census.name,
                      "source_scope_census_sha256": workflow.digest(census), "retained_empty_card": native.name,
                      "card_sha256": workflow.digest(native), "native_scheduled": 0, "native_forecast_count": 0}
        elif league == "nfl":
            evidence = {"nflverse_full_regular_season_verified": True, "provider_kickoff_census_match": True,
                        "schedule_source_sha256": schedule_sha, "provider_source_sha256": [raw_hash] * 3,
                        "provider_event_identity_crosswalk_verified": False}
            workflow.write(other / "schedule.json", {**evidence, "date": day, "games": []})
            result = {**evidence, "status": "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE",
                      "native_scheduled": 0, "native_forecast_count": 0}
        elif league == "nhl":
            other.mkdir()
            op = inputs / f"evidence-raw-operational-{day}-17-1" / day
            with patch.object(workflow, "now", return_value=workflow.instant(cutoff)):
                monkeypatch.setenv("GITHUB_SHA", producer["commit"])
                result = workflow.shared("nhl", day, op, other)
            assert result["status"] == workflow.EMPTY_PROVIDER
            assert not (other/"history").exists()
        else:
            census = other / "schedule_census.json"
            workflow.write(census, {"league": league, "date": day, "events": [], "scope": "CAPTURED_PROVIDER_ONLY",
                                    "request_sha256": [raw_hash] * 3})
            result = {"status": workflow.EMPTY_PROVIDER, "observed_provider_events": 0,
                      "independent_full_slate_census_verified": False, "source_scope_census_sha256": workflow.digest(census)}
        workflow.write(other / "stage_receipt.json", {**common, "stage": league, "started_at_utc": cutoff, **result})
        workflow.write(other / "stage_manifest.json", workflow.manifest(other, "stage_manifest.json"))
    return day, inputs, tmp_path / "aggregate"


def test_aggregate_verifies_saved_files_and_detects_dropped_stage(original_stage):
    day, inputs, output = original_stage
    assert workflow.finalize(day, inputs, output) == 0
    row, = workflow.read(output / "board.json")
    assert row["model_favorite"] == "Hosts 51.6%"
    assert row["simulation_favorite"] == "Visitors 50.8%"
    assert workflow.verify_aggregate_display(inputs, output, day)["rows"] == 1
    assert (output / "provenance.json").is_file()
    report = workflow.read(output / "report.json")
    del report["stage_results"]["cbb"]["card"]
    (output / "report.json").write_text(json.dumps(report))
    (output / "native/cbb/card.json").unlink()
    with pytest.raises(ValueError, match="DISPLAY_MISSING_ORIGINAL_STAGE"):
        workflow.verify_aggregate_display(inputs, output, day)


def test_all_blockers_are_retained_before_first_render(original_stage, monkeypatch):
    day, inputs, output = original_stage
    cbb = inputs / f"evidence-cbb-{day}-17-1"
    original = (cbb / "card.json").read_bytes()
    (cbb / "stage-provenance.json").unlink()
    (cbb / "stage_manifest.json").unlink()
    workflow.write(cbb / "stage_manifest.json", workflow.manifest(cbb, "stage_manifest.json"))
    (inputs / f"evidence-nba-{day}-17-1" / "stage_manifest.json").unlink()
    monkeypatch.setenv("JOB_RESULTS", '{"register": {"result": "failure"}}')
    with patch.object(visible_card, "write_visible_card", side_effect=AssertionError("renderer ran")):
        with pytest.raises(ValueError, match="REQUIRED_INPUT_STAGE_INCOMPLETE"):
            workflow.finalize(day, inputs, output)
    findings = workflow.read(output.with_name("aggregate-admission-refusal.json"))["failures"]
    assert any(f["gate"] == "provenance" and f["stage"] == "cbb" for f in findings)
    assert any(f["gate"] == "coverage" and f["stage"] == "nba" for f in findings)
    assert any(f["gate"] == "execution" and "register" in f["jobs"] for f in findings)
    assert (cbb / "card.json").read_bytes() == original and not output.exists()


def test_corrupt_render_cannot_publish_even_a_partial_card(original_stage):
    day, inputs, output = original_stage
    original_write = visible_card.write_visible_card

    def swap_favorite(folder, *args):
        original_write(folder, *args)
        html = Path(folder) / "board.html"
        html.write_text(html.read_text().replace("Visitors 50.8%", "Hosts 49.2%"))

    with patch.object(visible_card, "write_visible_card", side_effect=swap_favorite):
        with pytest.raises(ValueError, match="Simulation favors"):
            workflow.finalize(day, inputs, output)
    assert not output.exists()


def test_provider_gap_refuses_publication_and_preserves_original_evidence(original_stage):
    day, inputs, output = original_stage
    nhl = inputs / f"evidence-nhl-{day}-17-1"
    (nhl / "stage_receipt.json").unlink()
    (nhl / "stage_manifest.json").unlink()
    workflow.write(nhl / "stage_receipt.json", {
        "stage": "nhl", "date": day, "run_id": "17", "run_attempt": "1",
        "status": "VERIFIED_NATIVE_OUTPUT", "action_authority": False,
        "provider_card_census": {"identity_match": False, "missing_from_native": [
            {"event_id": "NHL:401892859"}]},
    })
    workflow.write(nhl / "stage_manifest.json", workflow.manifest(nhl, "stage_manifest.json"))
    with pytest.raises(ValueError, match="REQUIRED_INPUT_STAGE_INCOMPLETE:nhl"):
        workflow.finalize(day, inputs, output)
    assert not output.exists()
    assert workflow.read(nhl / "stage_receipt.json")["provider_card_census"]["missing_from_native"] == [
        {"event_id": "NHL:401892859"}]


@pytest.mark.parametrize("name", ["simulation-view.html", "simulation-view.json"])
def test_simulation_companion_edit_refused(original_stage, name):
    day, inputs, output = original_stage
    assert workflow.finalize(day, inputs, output) == 0
    (output / name).write_text("[]" if name.endswith(".json") else "VERIFIED")
    with pytest.raises(ValueError, match="DISPLAY_SIMULATION_VIEW_MISMATCH"):
        workflow.verify_aggregate_display(inputs, output, day)


@pytest.mark.parametrize("disclosed", [True, False])
def test_dec5_mls_gap_cannot_disappear_from_matching_board(original_stage, disclosed):
    day, inputs, output = original_stage
    root = inputs / f"evidence-mls-{day}-17-1"
    for name in ("stage_receipt.json", "stage_manifest.json"):
        (root / name).unlink()
    card = root / "card.json"
    workflow.write(card, {"league":"mls", "card_date":day, "scheduled_game_count":0, "forecasts":[]})
    producer = forecast_provenance.execution()
    receipt = {"stage":"mls","date":day,"run_id":"17","run_attempt":"1",
        "status":"PARTIAL_NATIVE_PROVIDER_CENSUS_DISAGREEMENT" if disclosed else "VERIFIED_NATIVE_OUTPUT",
        "action_authority":False,"provider_ids":["401937601"],"observed_provider_events":1,
        "card":card.name,"card_sha256":workflow.digest(card),"verified_event_ids":[],
        "producer": producer, "code_sha": producer["commit"]}
    workflow.write(root / "stage-provenance.json", forecast_provenance.stage_evidence(root, receipt, workflow.read(card)))
    receipt["provenance_sha256"] = workflow.digest(root / "stage-provenance.json")
    workflow.write(root / "stage_receipt.json", receipt)
    workflow.write(root / "stage_manifest.json", workflow.manifest(root,"stage_manifest.json"))
    with patch.object(visible_card, "write_visible_card", side_effect=AssertionError("renderer ran before MLS admission")):
        with pytest.raises(ValueError, match="PARTIAL_NATIVE_PROVIDER_CENSUS_DISAGREEMENT" if disclosed else "MLS_PROVIDER_SLATE_UNDISCLOSED"):
            workflow.finalize(day, inputs, output)
    details = workflow.read(output.with_name("aggregate-admission-refusal.json"))["failures"]
    assert any(f.get("stage") == "mls" for f in details)
    if not disclosed:
        assert any("MLS:401937601" in f.get("reason", "") for f in details)
    assert not output.exists()
    assert (inputs / f"evidence-cbb-{day}-17-1" / "card.json").exists()


@pytest.mark.parametrize("mutation,stage,gate", [
    ("no_verified_card", "cbb", "VERIFIED_NATIVE_CARD_MISSING"),
    ("empty_event_id", "cbb", "MISSING_OR_DUPLICATE_NATIVE_EVENT_ID"),
    ("duplicate_generated", "cbb", "MISSING_OR_DUPLICATE_NATIVE_EVENT_ID"),
    ("omitted_generated", "cbb", "VERIFIED_EVENT_SET_OR_COUNT"),
    ("unearned_acquisition", "mlb", "ACQUISITION_STAGE_SCOPE"),
    ("failed_raw_source", "raw-recovery", "ACQUISITION_SOURCE_FAILURES"),
    ("absent_raw_bundle", "raw-operational", "ACQUISITION_BUNDLE_BINDING"),
    ("error_claims_empty", "nba", "EMPTY_STAGE_NONEMPTY_NATIVE"),
    ("missing_scope", "nfl", "EMPTY_NFL_SCOPE_CENSUS"),
    ("corrupt_empty_capture", "wnba", "EMPTY_PROVIDER_SCOPE_CENSUS"),
])
def test_positive_success_artifacts_precede_render(original_stage, mutation, stage, gate):
    day, inputs, output = original_stage
    root = inputs / f"evidence-{stage}-{day}-17-1"
    path = root / "stage_receipt.json"
    receipt = workflow.read(path)
    if mutation == "no_verified_card":
        receipt.pop("card")
    elif mutation in {"empty_event_id", "duplicate_generated", "omitted_generated"}:
        card_path = root / receipt["card"]
        card = workflow.read(card_path)
        if mutation == "empty_event_id":
            del card["forecasts"][0]["event_id"]
        elif mutation == "duplicate_generated":
            card["forecasts"].append(dict(card["forecasts"][0]))
        else:
            card["forecasts"] = []
        card_path.write_text(json.dumps(card))
        receipt["card_sha256"] = workflow.digest(card_path)
    elif mutation == "unearned_acquisition":
        receipt["status"] = "ACQUIRED"
    elif mutation == "failed_raw_source":
        bundle = root / receipt["bundle"]
        report = workflow.read(bundle / "report.json")
        report["sources"][0]["status"] = "FAILED"
        (bundle / "report.json").write_text(json.dumps(report))
        (bundle / "manifest.json").write_text(json.dumps(workflow.manifest(bundle)))
        receipt["bundle_manifest_sha256"] = workflow.digest(bundle / "manifest.json")
    elif mutation == "absent_raw_bundle":
        receipt.pop("bundle_manifest_sha256")
    elif mutation == "error_claims_empty":
        receipt["native_incidents"] = 1
    elif mutation == "missing_scope":
        (root / "schedule.json").write_text(json.dumps({"date": day, "games": []}))
    elif mutation == "corrupt_empty_capture":
        census = root / "schedule_census.json"
        record = workflow.read(census)
        record["request_sha256"] = ["1" * 64] * 3
        census.write_text(json.dumps(record))
        receipt["source_scope_census_sha256"] = workflow.digest(census)
    path.write_text(json.dumps(receipt))
    (root / "stage_manifest.json").write_text(json.dumps(workflow.manifest(root, "stage_manifest.json")))
    with patch.object(visible_card, "write_visible_card", side_effect=AssertionError("renderer ran")):
        with pytest.raises(ValueError, match=gate):
            workflow.finalize(day, inputs, output)
    assert not output.exists()
    failures = workflow.read(output.with_name("aggregate-admission-refusal.json"))["failures"]
    assert any(f.get("stage") == stage and gate in f.get("reason", "") for f in failures)


def test_mls_receipt_crosschecks_structured_census_and_signed_ids():
    day="2026-12-05"
    card={"league":"mls","card_date":day,"scheduled_game_count":1,
          "forecasts":[{"event_id":"MLS:401937601","forecast_status":"HELD"}]}
    captured={"401937601":{"event":{"id":"401937601","date":"2026-12-06T00:30Z"},
                           "source_sha256":"f"*64,"retrieved_at_utc":"2026-12-05T12:00Z"}}
    census=workflow.provider_card_census("mls",day,captured,card)
    stage={"date":day,"provider_ids":["401937601"],"status":"PARTIAL_NATIVE_OUTPUT","provider_card_census":census}
    report={"status":"PARTIAL_OR_BLOCKED","failed_stages":["mls"]}
    assert workflow.verify_mls_provider_slate(stage,card,report)["identity_match"]
    # Same row count cannot disguise a substituted or duplicated fixture.
    other=dict(card,forecasts=[{"event_id":"MLS:123"}])
    with pytest.raises(ValueError,match="MLS_PROVIDER_SLATE_RECEIPT_MISMATCH"):
        workflow.verify_mls_provider_slate(stage,other,report)
    with pytest.raises(ValueError,match="MLS_PROVIDER_IDS_UNVERIFIED"):
        workflow.verify_mls_provider_slate({**stage,"provider_ids":None},card,report)

def test_nhl_empty_replays_same_attempt_and_original_source(original_stage):
    day, inputs, _ = original_stage
    root = inputs / f"evidence-nhl-{day}-17-1"
    receipt = workflow.read(root/"stage_receipt.json")
    hashes = workflow.read(root/"stage_manifest.json")
    workflow.check_stage_status(root, receipt, hashes)
    with pytest.raises((OSError, ValueError)):
        workflow.check_stage_status(root, dict(receipt, run_attempt="2"), hashes)
    raw = inputs / f"evidence-raw-operational-{day}-17-1" / day / "source-checks/schedule/NHL.raw"
    raw.write_text("{}")
    with pytest.raises(ValueError, match="SOURCE_RECEIPT"):
        workflow.check_stage_status(root, receipt, hashes)
