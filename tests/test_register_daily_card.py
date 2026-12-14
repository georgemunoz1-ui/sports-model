"""Synthetic registration transport tests; never live forecast evidence."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import yaml

from scripts import register_daily_card as r
from scripts import forecast_provenance as provenance


class DailyRegistrationContracts(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.base = Path(self.work.name)
        self.context = {"date": "2026-11-29", "repository": r.REPOSITORY,
                        "source_sha": "a" * 40, "run_id": "123", "run_attempt": "2"}
        self.env = {"GITHUB_REPOSITORY": r.REPOSITORY, "GITHUB_REF": "refs/heads/main",
                    "GITHUB_SHA": "a" * 40, "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2",
                    "VALIDATED_ATTEMPT": "2", "GITHUB_EVENT_NAME": "schedule"}
        self.event = {"repository": {"full_name": r.REPOSITORY, "default_branch": "main"}}

    def metadata(self, league):
        return {"id": 1000 + r.LEAGUES.index(league), "name": r.artifact_name(league, self.context),
                "expired": False, "digest": "sha256:" + "b" * 64,
                "workflow_run": {"id": 123, "head_sha": "a" * 40}}

    def stage(self, league, status="VERIFIED_NATIVE_OUTPUT"):
        stage = self.base / ("fixture-" + league)
        stage.mkdir()
        receipt = {"schema": "sports.daily_card_stage.v1", "stage": league,
                   "date": self.context["date"], "run_id": "123", "run_attempt": "2",
                   "code_sha": "a" * 40, "action_authority": False, "official_units": 0,
                   "qualification": "NO_PICK", "status": status}
        if status == "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE":
            receipt.update(native_scheduled=0, native_forecast_count=0)
        else:
            event = league + ":TEST"
            suffix = "" if league == "nfl" else ".semantic-v2"
            folder = stage / "card/draws" / (event.replace(":", "_") + suffix)
            folder.mkdir(parents=True)
            draws = np.tile(np.array([1, 1, 1, 0], dtype="u1"), r.daily.DRAWS // 4)
            np.save(folder / "winner_draws.npy", draws, allow_pickle=False)
            r.daily.write(folder / "manifest.json", r.daily.manifest(folder))
            row = {"event_id": event, "forecast_status": "FORECAST_GENERATED", "model_id": "synthetic.v1",
                   "home_team": "TEST_HOME", "away_team": "TEST_AWAY", "model_winner": "TEST_HOME",
                   "model_p": .75, "sim_p": .75, "input_snapshot_hash": "e" * 64,
                   "model_state_config_hash": "d" * 64, "action_authority": False, "dose": 0,
                   "start_time_utc": "2026-11-29T20:00:00Z", "simulation": {"draw_directory": str(folder),
                       "binary": {"count": r.daily.DRAWS, "seed": 1, "home_win_probability": .75,
                                  "sha256": hashlib.sha256(draws.tobytes()).hexdigest()}}}
            row["provenance"] = {"source_fetches": [{"source": "https://example.invalid/synthetic",
                                  "fetched_at_utc": "2026-11-29T10:58:00Z", "sha256": "f" * 64}]}
            if league != "nfl":
                row["identity_semantics"] = "market_blind_numeric.v2"
            card = {"card_date": "2026-11-29", "league": league.upper(), "actionable": False,
                    "authority": "SHADOW_ONLY", "simulation_count": r.daily.DRAWS,
                    "generated_at_utc": "2026-11-29T11:00:00Z", "as_of_utc": "2026-11-29T10:59:00Z",
                    "pit_provenance": {"source_attestation": {"status": "RAW_BYTES_AND_RECEIPTS_VERIFIED"},
                                       "pit_status": "PIT_ORDERED"}, "forecast_count": 1,
                    "scheduled_game_count": 1, "incidents": [], "forecasts": [row]}
            r.daily.write(stage / "card/diagnostic_card.json", card)
            receipt.update(r.daily.verify_draws(stage / "card/diagnostic_card.json", "2026-11-29", league),
                           card="card/diagnostic_card.json")
            receipt["producer"] = {"execution": "github_actions", "commit": receipt["code_sha"], "run_id": "123",
                                   "run_attempt": "2", "runtime": {"python": "3.12", "numpy": "2.3.5"}}
            r.daily.write(stage / "stage-provenance.json", provenance.stage_evidence(stage, receipt, card))
            receipt["provenance_sha256"] = r.daily.digest(stage / "stage-provenance.json")
        r.daily.write(stage / "stage_receipt.json", receipt)
        r.daily.write(stage / "stage_manifest.json", r.daily.manifest(stage, "stage_manifest.json"))
        return stage

    def test_main_runtime_and_exact_run_source_guard(self):
        with patch.object(r.daily, "now", return_value=r.daily.instant("2026-11-29T11:00:00Z")):
            args = dict(env=self.env, event=self.event, checkout_sha="a" * 40)
            self.assertEqual(r.runtime_context("2026-11-29", None, **args), self.context)
            for env_change in ({"GITHUB_REF": "refs/heads/research/test"}, {"GITHUB_EVENT_NAME": "pull_request"},
                               {"GITHUB_REPOSITORY": "other/repo"}, {"VALIDATED_ATTEMPT": "1"},
                               {"GITHUB_SHA": "b" * 40}):
                with self.subTest(env_change=env_change), self.assertRaises(ValueError):
                    r.runtime_context("2026-11-29", "a" * 40, **{**args, "env": {**self.env, **env_change}})
            with self.assertRaisesRegex(ValueError, "COMMIT_MISMATCH"):
                r.runtime_context("2026-11-29", None, **{**args, "checkout_sha": "b" * 40})
            with self.assertRaises(ValueError):
                r.runtime_context("2026-11-28", None, **args)
            with self.assertRaises(ValueError):
                r.runtime_context("2026-11-29", None, **{**args,
                    "event": {"repository": {"full_name": r.REPOSITORY, "default_branch": "other"}}})

    def test_artifact_identity_missing_ambiguous_stale_and_expired(self):
        artifact = self.metadata("nfl")
        self.assertEqual(r.select_artifact({"total_count": 1, "artifacts": [artifact]}, "nfl", self.context), artifact)
        variants = [{"total_count": 0, "artifacts": []}, {"total_count": 2, "artifacts": [artifact, artifact]},
                    {"total_count": 2, "artifacts": [artifact]}]
        for changes in ({"expired": True}, {"id": True}, {"name": artifact["name"].replace("-2", "-1")},
                        {"workflow_run": {"id": 122, "head_sha": "a" * 40}},
                        {"workflow_run": {"id": 123, "head_sha": "b" * 40}}, {"digest": None}):
            variants.append({"total_count": 1, "artifacts": [{**artifact, **changes}]})
        for response in variants:
            with self.subTest(response=response), self.assertRaises(ValueError):
                r.select_artifact(response, "nfl", self.context)

    def test_lookup_retries_only_transient_or_empty_current_attempt(self):
        artifact = self.metadata("cfb")
        valid = json.dumps({"total_count": 1, "artifacts": [artifact]})
        empty = json.dumps({"total_count": 0, "artifacts": []})
        outage = subprocess.CalledProcessError(1, "gh", stderr="HTTP 503")
        with patch.object(r.time, "sleep"), patch.object(
                r.subprocess, "check_output", side_effect=[outage, empty, valid]) as fetch:
            self.assertEqual(r.discover_artifact("cfb", self.context), artifact)
            self.assertEqual(fetch.call_count, 3)
            self.assertTrue(all(call == fetch.call_args for call in fetch.call_args_list))
        denied = subprocess.CalledProcessError(1, "gh", stderr="HTTP 403")
        wrong = json.dumps({"total_count": 1, "artifacts": [dict(artifact, expired=True)]})
        for failure in (denied, wrong):
            with patch.object(r.subprocess, "check_output", side_effect=[failure, valid]) as fetch:
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    r.discover_artifact("cfb", self.context)
                fetch.assert_called_once()
        with patch.object(r.time, "sleep"), patch.object(r.subprocess, "check_output", return_value=empty) as fetch:
            with self.assertRaisesRegex(ValueError, "EXACT_CURRENT_ATTEMPT_ARTIFACT_REQUIRED"):
                r.discover_artifact("cfb", self.context)
            self.assertEqual(fetch.call_count, 3)

    def test_cfb_download_rejects_changed_archive_before_extraction(self):
        artifact = self.metadata("cfb")
        with patch.object(r.subprocess, "run") as fetch:
            with self.assertRaisesRegex(ValueError, "ARCHIVE_HASH"):
                r.download_artifact(artifact, self.base / "cfb", self.context)
        self.assertTrue(fetch.call_args.args[0][-1].endswith(f"/artifacts/{artifact['id']}/zip"))

    def test_stage_tamper_and_wrong_attempt_refused(self):
        stage = self.stage("nhl", "PARTIAL_NATIVE_OUTPUT")
        card, receipt = r.validate_stage(stage, "nhl", self.context)
        self.assertEqual(receipt["status"], "PARTIAL_NATIVE_OUTPUT")
        original = card.read_bytes()
        card.write_bytes(original + b" ")
        with self.assertRaises(ValueError):
            r.validate_stage(stage, "nhl", self.context)
        card.write_bytes(original)
        value = r.daily.read(stage / "stage_receipt.json")
        value["run_attempt"] = "1"
        (stage / "stage_receipt.json").write_text(json.dumps(value))
        (stage / "stage_manifest.json").write_text(json.dumps(r.daily.manifest(stage, "stage_manifest.json")))
        with self.assertRaisesRegex(ValueError, "STAGE_IDENTITY"):
            r.validate_stage(stage, "nhl", self.context)

    def test_valid_card_without_hosted_producer_proof_cannot_reach_writer(self):
        stage = self.stage("nfl")
        receipt = r.daily.read(stage / "stage_receipt.json")
        receipt["producer"]["execution"] = "local"
        (stage / "stage_receipt.json").write_text(json.dumps(receipt))
        (stage / "stage_manifest.json").write_text(json.dumps(r.daily.manifest(stage, "stage_manifest.json")))
        with self.assertRaisesRegex(ValueError, "HOSTED_PRODUCER_REQUIRED"):
            r.validate_stage(stage, "nfl", self.context)
        receipt["producer"]["execution"] = "github_actions"
        del receipt["provenance_sha256"]
        (stage / "stage_receipt.json").write_text(json.dumps(receipt))
        (stage / "stage_manifest.json").write_text(json.dumps(r.daily.manifest(stage, "stage_manifest.json")))
        with self.assertRaisesRegex(ValueError, "STAGE_PROVENANCE_HASH"):
            r.validate_stage(stage, "nfl", self.context)

    def test_native_nfl_path_and_ambiguous_nested_card(self):
        stage = self.stage("nfl")
        card, _ = r.validate_stage(stage, "nfl", self.context)
        self.assertTrue((card.parent / "draws/nfl_TEST/winner_draws.npy").is_file())
        nested = stage / "restored/diagnostic_card.json"
        nested.parent.mkdir()
        shutil.copyfile(card, nested)
        (stage / "stage_manifest.json").write_text(json.dumps(r.daily.manifest(stage, "stage_manifest.json")))
        with self.assertRaisesRegex(ValueError, "CARD_CENSUS"):
            r.validate_stage(stage, "nfl", self.context)

    def test_scoped_empty_cfb_requires_bound_native_card_and_census(self):
        from scripts import daily_cfb_scope as scope
        stage = self.stage("cfb")
        card_path = stage / "card/diagnostic_card.json"
        card = r.daily.read(card_path)
        card.update(forecasts=[], forecast_count=0, scheduled_game_count=0)
        card_path.write_text(json.dumps(card))
        receipt = r.daily.read(stage / "stage_receipt.json")
        receipt.update(r.daily.verify_draws(card_path, self.context["date"], "cfb"),
                       status=r.daily.EMPTY_FBS_STATUS, native_exit_code=0,
                       retained_empty_card=receipt.pop("card"), source_scope_census="cfb_scope_census.json")
        census = {"schema": scope.SCHEMA, "scope": scope.SCOPE, "status": scope.STATUS,
                  "date": self.context["date"], "run_id": "123", "run_attempt": "2",
                  "code_sha": self.context["source_sha"], "source_scope_zero_verified": True,
                  "independent_full_slate_census_verified": False, "espn_scope_status": "ESPN_SCOPE_LIMITED",
                  "action_authority": False, "native_scheduled": 0, "native_forecast_count": 0,
                  "native_card_sha256": receipt["card_sha256"]}
        def seal(value):
            (stage / "cfb_scope_census.json").write_text(json.dumps(value))
            receipt["source_scope_census_sha256"] = r.daily.digest(stage / "cfb_scope_census.json")
            (stage / "stage_receipt.json").write_text(json.dumps(receipt))
            (stage / "stage_manifest.json").write_text(json.dumps(r.daily.manifest(stage, "stage_manifest.json")))
        seal(census)
        registered_card, observed = r.validate_stage(stage, "cfb", self.context)
        self.assertIsNone(registered_card)
        self.assertEqual(observed["status"], scope.STATUS)
        for changes in ({"independent_full_slate_census_verified": True}, {"run_attempt": "1"},
                        {"code_sha": "b" * 40}, {"native_card_sha256": "c" * 64},
                        {"source_scope_zero_verified": False}, {"native_scheduled": 1}):
            with self.subTest(changes=changes):
                seal({**census, **changes})
                with self.assertRaisesRegex(ValueError, "FBS_SOURCE_CENSUS_BINDING"):
                    r.validate_stage(stage, "cfb", self.context)
        seal(census)
        receipt["card"] = receipt["retained_empty_card"]
        seal(census)
        with self.assertRaisesRegex(ValueError, "EMPTY_SCOPE_CONFLICT"):
            r.validate_stage(stage, "cfb", self.context)

    def test_independent_failures_native_refusal_and_exact_bytes_retained(self):
        fixtures = {league: self.stage(league) for league in r.LEAGUES}
        original = {league: (stage / "card/diagnostic_card.json").read_bytes() for league, stage in fixtures.items()}
        (fixtures["cfb"] / "card/diagnostic_card.json").write_bytes(b"tamper")
        registry, reports = self.base / "registry", self.base / "reports"
        reports.mkdir()
        called = []

        def discovery(league, context):
            if league == "nba":
                raise ValueError("EXACT_CURRENT_ATTEMPT_ARTIFACT_REQUIRED")
            return self.metadata(league)

        def download(artifact, destination, context):
            shutil.copytree(fixtures[destination.name], destination)

        def writer(card, artifact, context, root, report, log):
            league = card.parents[1].name
            called.append((league, artifact["id"], report.name))
            log.write_text("synthetic native writer fixture\n")
            if league == "nfl":
                r.daily.write(report, {"status": "BLOCKED", "reason": "REGISTRATION_NOT_PREGAME:test",
                                       "action_authority": False})
                return 1
            r.daily.write(report, {"status": "REGISTERED", "added": ["synthetic-receipt"], "existing": [],
                                   "action_authority": False})
            return 0

        with patch.object(r, "discover_artifact", side_effect=discovery), \
             patch.object(r, "download_artifact", side_effect=download), \
             patch.object(r, "invoke_writer", side_effect=writer):
            self.assertEqual(r.register_all(self.context, self.base / "downloads", reports, registry), 2)
        summary = r.daily.read(reports / "report.json")
        self.assertEqual([entry[0] for entry in called], ["nhl", "nfl"])
        self.assertEqual(len({entry[2] for entry in called}), 2)
        self.assertEqual(summary["leagues"]["nhl"]["status"], "PARTIAL_REGISTRATION")
        self.assertEqual(summary["leagues"]["nhl"]["native_winner_registration_status"], "REGISTERED")
        self.assertIn("PRICED_REVIEW_MISSING", summary["leagues"]["nhl"]["priced_contracts"]["reason"])
        self.assertIn("REGISTRATION_NOT_PREGAME", summary["leagues"]["nfl"]["reason"])
        self.assertNotIn("cbb", summary["leagues"])
        self.assertFalse(summary["remote_registration_verified"])
        self.assertFalse(summary["action_authority"])
        self.assertEqual(summary["wagering_authority"], "OFF")
        for league in ("nhl", "nfl"):
            self.assertEqual((self.base / "downloads" / league / "card/diagnostic_card.json").read_bytes(), original[league])
        self.assertEqual((registry / "attempts/register-daily-123-2-nfl.json").read_bytes(),
                         (reports / "nfl-attempt.json").read_bytes())
        r.daily.verify_manifest(reports)

    def test_verified_empty_scope_skips_writer_and_existing_attempt_is_immutable(self):
        fixtures = {league: self.stage(league, "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE") for league in r.LEAGUES}
        registry, reports = self.base / "registry", self.base / "reports"
        reports.mkdir()
        existing = registry / "attempts/register-daily-123-2-cfb.json"
        r.daily.write(existing, {"status": "BLOCKED", "reason": "original immutable attempt"})
        frozen = existing.read_bytes()
        def download(artifact, destination, context):
            shutil.copytree(fixtures[destination.name], destination)
        with patch.object(r, "discover_artifact", side_effect=lambda league, context: self.metadata(league)), \
             patch.object(r, "download_artifact", side_effect=download), patch.object(r, "invoke_writer") as writer:
            self.assertEqual(r.register_all(self.context, self.base / "downloads", reports, registry), 2)
        writer.assert_not_called()
        self.assertEqual(existing.read_bytes(), frozen)
        summary = r.daily.read(reports / "report.json")
        self.assertEqual(summary["failed_leagues"], ["cfb"])
        self.assertEqual(summary["leagues"]["nfl"]["status"], "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE")

    def test_workflow_git_persistence_roundtrip_and_rejected_push(self):
        action = yaml.load((r.ROOT / ".github/actions/register-current/action.yml").read_text(), Loader=yaml.BaseLoader)
        shell = next(step["run"] for step in action["runs"]["steps"]
                     if step.get("id") == "persistence")
        self.assertTrue(shell.startswith("python - <<'PY'\n"))
        code = shell.split("\n", 1)[1].rsplit("\nPY", 1)[0]
        for reject in (False, True):
            with self.subTest(reject=reject), tempfile.TemporaryDirectory() as folder:
                work = Path(folder)
                remote, seed, ledger = work / "remote.git", work / "seed", work / "registry"
                def git(*args, cwd=work):
                    return subprocess.check_output(["git", *map(str, args)], cwd=cwd, stderr=subprocess.PIPE)
                git("init", "--bare", "--initial-branch=main", remote)
                git("init", "--initial-branch=main", seed)
                git("config", "user.name", "Synthetic fixture", cwd=seed)
                git("config", "user.email", "fixture@example.invalid", cwd=seed)
                (seed / "README").write_text("TEST_ONLY; not a sports forecast\n")
                git("add", "README", cwd=seed)
                git("commit", "-m", "Synthetic initial state", cwd=seed)
                git("remote", "add", "origin", remote, cwd=seed)
                git("push", "origin", "HEAD:main", cwd=seed)
                before = git("rev-parse", "main", cwd=remote)
                git("clone", remote, ledger)
                registry = ledger / "data/grading/canonical"
                r.daily.write(registry / "registry.json", {"schema": "TEST_ONLY", "forecasts": {"fixture": {}}})
                r.daily.write(registry / "attempts/test.json", {"status": "TEST_ONLY"})
                (registry / "registry.lock").touch()
                r.daily.write(work / "registration/writer/report.json", {"leagues": {
                    "nfl": {"status": "REGISTERED", "added": ["fixture"], "existing": []}}})
                if reject:
                    hook = remote / "hooks/pre-receive"
                    hook.write_text("#!/bin/sh\nexit 1\n")
                    hook.chmod(0o700)
                result = subprocess.run([sys.executable, "-c", code], cwd=work, capture_output=True, text=True)
                receipt = r.daily.read(work / "registration/persistence.json")
                r.daily.verify_manifest(work / "registration")
                if reject:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(receipt["status"], "PERSISTENCE_BLOCKED")
                    self.assertFalse(receipt["remote_registration_verified"])
                    self.assertEqual(git("rev-parse", "main", cwd=remote), before)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(receipt["status"], "REMOTE_GIT_READBACK_VERIFIED")
                    self.assertEqual(receipt["registered_event_models"], 1)
                    self.assertTrue(receipt["remote_registration_verified"])
                    self.assertEqual(git("show", "main:data/grading/canonical/registry.json", cwd=remote),
                                     (registry / "registry.json").read_bytes())
                    self.assertNotIn("registry.lock", git("ls-tree", "-r", "--name-only", "main", cwd=remote).decode())


if __name__ == "__main__":
    unittest.main()
