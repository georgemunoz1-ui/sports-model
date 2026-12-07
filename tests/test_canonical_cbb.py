"""Writer mechanics only. The native records below are synthetic fixed bytes."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import numpy as np
import yaml

from scripts import canonical_cbb as cbb
from scripts import forecast_provenance as provenance
from scripts import canonical_forecasts as canonical
from scripts import canonical_results as results
from scripts import register_daily_card as daily_reg

d = cbb.daily
DAY = "2031-01-22"
CAPTURE = DAY + "T10:00:00Z"
GENERATED = DAY + "T10:02:00Z"
OBSERVED = DAY + "T10:03:00Z"
WRITER = DAY + "T10:04:00Z"
TIP = DAY + "T11:00:00Z"
LATE = DAY + "T12:00:00Z"


class ArtifactDownloadRetry(unittest.TestCase):
    def test_partial_503_is_discarded_before_retry_of_same_id(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "fixture.zip"
            with zipfile.ZipFile(source, "w") as z:
                z.writestr("example.txt", "fixed")
            archive = source.read_bytes()
            artifact = {"id": 55, "digest": "sha256:" + hashlib.sha256(archive).hexdigest()}
            context = {"repository": daily_reg.REPOSITORY}
            calls = []

            def request(cmd, *, stdout, stderr, check):
                calls.append(cmd)
                if len(calls) == 1:
                    stdout.write(b"x" * (len(archive) + 10))
                    raise cbb.subprocess.CalledProcessError(1, cmd, stderr=b"gh: HTTP 503")
                stdout.write(archive)

            with patch.object(cbb.subprocess, "run", side_effect=request), patch.object(cbb.time, "sleep") as sleep:
                cbb.download(artifact, root / "result", context)
            expected = ["gh", "api", f"repos/{daily_reg.REPOSITORY}/actions/artifacts/55/zip"]
            self.assertEqual(calls, [expected, expected])
            sleep.assert_called_once_with(1)
            self.assertEqual((root / "result/example.txt").read_bytes(), b"fixed")

    def test_non_transient_errors_stop_and_transient_retries_are_bounded(self):
        for status, attempts in [(403, 1), (404, 1), (503, 3)]:
            with self.subTest(status=status), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "result"
                error = cbb.subprocess.CalledProcessError(1, ["gh", "api"], stderr=f"gh: HTTP {status}".encode())
                with patch.object(cbb.subprocess, "run", side_effect=error) as run, patch.object(cbb.time, "sleep") as sleep:
                    with self.assertRaises(cbb.subprocess.CalledProcessError):
                        cbb.download({"id": 55, "digest": "sha256:" + "0" * 64}, root, {"repository": daily_reg.REPOSITORY})
                self.assertEqual(run.call_count, attempts)
                self.assertEqual(sleep.call_count, attempts - 1)
                self.assertEqual(list(root.iterdir()), [])


class CbbWriter(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.stage = self.work / "fixture"
        self.root = self.work / "canonical"
        self.reports = self.work / "reports"
        self.reports.mkdir()
        self.context = {"run_id": "15", "run_attempt": "2", "date": DAY,
                        "repository": daily_reg.REPOSITORY, "source_sha": "c" * 40}
        self.artifact = {"name": daily_reg.artifact_name("cbb", self.context), "id": 55, "expired": False,
                         "digest": "sha256:" + "b" * 64, "created_at": OBSERVED,
                         "workflow_run": {"id": 15, "head_sha": "c" * 40}}
        self.card_path = self.stage / "native/card.json"
        src = {"url": "https://example.invalid/synthetic", "file": "source.json", "retrieved_at_utc": CAPTURE}
        d.write(self.stage / "inputs/source.json", {"TEST_ONLY": True})
        src["sha256"] = d.digest(self.stage / "inputs/source.json")
        d.write(self.stage / "reconciliation/source.json", {"TEST_ONLY": True})
        d.write(self.stage / "reconciliation/coverage.json", {"TEST_ONLY": True})
        coverage = d.digest(self.stage / "reconciliation/coverage.json")
        d.write(self.stage / "inputs/manifest.json", {"date": DAY, "captured_at_utc": CAPTURE, "entries": [src]})
        d.write(self.stage / "reconciliation/manifest.json",
                {"date": DAY.replace("-", ""), "finished_at_utc": CAPTURE, "sources": [src], "coverage_sha256": coverage})
        self.card = {"schema": "sports.cbb.shadow_card.v1", "league": "CBB", "date": DAY, "model": {"model_id": cbb.MODEL},
                     "market_input": False, "canonical_registration": False, "official_release_eligible": False,
                     "action_authority": False, "state_sha256": "d" * 64,
                     "input_manifest_sha256": d.digest(self.stage / "inputs/manifest.json"),
                     "reconciliation_manifest_sha256": d.digest(self.stage / "reconciliation/manifest.json"),
                     "reconciliation_coverage_sha256": coverage, "scheduled": 3, "forecast_count": 2,
                     "as_of_utc": CAPTURE, "generated_at_utc": GENERATED}
        self.card_path.parent.mkdir()
        self.card["forecasts"] = [self.record("101", TIP), self.record("102", LATE),
                    {"event_id": "CBB:103", "forecast_status": "UNAVAILABLE", "reason": "OUTSIDE_VERIFIED_D1_PAIR"}]
        self.seal()

    def record(self, eid, ncaa):
        home = np.full(d.DRAWS, 2, dtype="<i4")
        away = np.ones(d.DRAWS, dtype="<i4")
        away[::2] = 3
        path = self.card_path.parent / (eid + ".npz")
        np.savez_compressed(path, home=home, away=away)
        snap = {"d1": True, "id": eid, "h": "1", "a": "2", "hn": "Synthetic Home", "an": "Synthetic Away",
                "utc": LATE, "state_sha256": self.card["state_sha256"]}
        return {"forecast_status": "FORECAST_GENERATED", "event_id": "CBB:" + eid, "model_id": cbb.MODEL,
                "home_team": snap["hn"], "away_team": snap["an"], "start_time_utc": LATE, "pregame_cutoff_utc": ncaa,
                "schedule_reconciliation": {"ncaa_start_time_utc": ncaa, "pregame_cutoff_utc": ncaa,
                     "capture_manifest_sha256": self.card["reconciliation_manifest_sha256"],
                     "coverage_sha256": self.card["reconciliation_coverage_sha256"]},
                "qualification": "NO_PICK", "action_authority": False, "source_status": "STATUS_SCHEDULED",
                "settlement": "FULL_GAME_INCLUDING_OVERTIME", "model_input_snapshot": snap,
                "input_snapshot_hash": canonical.identity(snap), "model_state_config_hash": canonical.identity(self.card["model"]),
                "p_home_win": .52, "p_home_win_sim": .5,
                "simulation": {"file": path.name, "n": d.DRAWS, "seed": 0, "rng": "numpy.PCG64", "sha256": d.digest(path),
                               "packed_pair_sha256": hashlib.sha256(np.column_stack((home, away)).tobytes()).hexdigest()}}

    def seal(self):
        def replace(name, value):
            path = self.stage / name
            path.unlink(missing_ok=True)
            d.write(path, value)
        replace("native/card.json", self.card)
        pin = d.digest(self.card_path)
        replace("verification.json", {"status": "PASS", "qualification": "DIAGNOSTIC_ONLY", "card_sha256": pin,
                "action_authority": False, "frozen_rows": 3, "forecasts_replayed": 2, "paired_draws_replayed": d.DRAWS * 2})
        replace("stage_receipt.json", {"schema": "sports.daily_card_stage.v1", "stage": "cbb", "date": DAY,
                "run_id": "15", "run_attempt": "2", "code_sha": "c" * 40, "status": "PARTIAL_NATIVE_OUTPUT",
                "scope": "CBB_MENS_D1_NATIVE_RECONCILIATION", "action_authority": False, "official_units": 0,
                "qualification": "NO_PICK", "cbb_code_sha": d.CBB_COMMIT, "card": "native/card.json",
                "card_sha256": pin, "native_scheduled": 3, "native_forecast_count": 2, "held_or_excluded_rows": 1,
                "verified_event_ids": ["CBB:101", "CBB:102"], "retained_paired_draws_verified": 2 * d.DRAWS})
        receipt = d.read(self.stage / "stage_receipt.json")
        receipt["producer"] = {"execution": "github_actions", "commit": receipt["code_sha"], "run_id": "15",
                               "run_attempt": "2", "runtime": {"python": "3.12", "numpy": "2.3.5"}}
        replace("stage-provenance.json", provenance.stage_evidence(self.stage, receipt, self.card))
        receipt["provenance_sha256"] = d.digest(self.stage / "stage-provenance.json")
        replace("stage_receipt.json", receipt)
        replace("stage_manifest.json", d.manifest(self.stage, "stage_manifest.json"))

    def test_hosted_job_routes_independently_and_registers_exact_research_winners(self):
        wf = yaml.load((d.ROOT / ".github/workflows/daily-card.yml").read_text(), Loader=yaml.BaseLoader)
        job = wf["jobs"]["register_cbb"]
        self.assertEqual(job["needs"], ["validate", "cbb_card"])
        self.assertIn("github.event.repository.default_branch", job["if"])
        self.assertEqual(job["env"]["REGISTRATION_GROUP"], "cbb")
        self.assertEqual(job["steps"], wf["jobs"]["register"]["steps"])
        inputs = self.work / "downloads"
        with patch.object(daily_reg, "discover_artifact", return_value=self.artifact), \
             patch.object(daily_reg, "download_artifact", side_effect=lambda a, dest, ctx: shutil.copytree(self.stage, dest)), \
             patch.object(cbb, "utcnow", return_value=WRITER):
            self.assertEqual(daily_reg.register_all(self.context, inputs, self.reports, self.root, ("cbb",)), 2)
        report = d.read(self.reports / "report.json")
        self.assertFalse(report["remote_registration_verified"])
        outcome = report["leagues"]["cbb"]
        self.assertEqual(outcome["native_winner_registration_status"], "REGISTERED")
        self.assertIn("PRICED_REVIEW_MISSING", outcome["priced_contracts"]["reason"])
        self.assertEqual(len(outcome["added"]), 2)
        self.assertEqual(outcome["held_or_excluded"], {"CBB:103": "OUTSIDE_VERIFIED_D1_PAIR"})
        before = (self.root / "registry.json").read_bytes()
        for receipt in json.loads(before)["forecasts"].values():
            self.assertEqual(receipt["registered_at_utc"], WRITER)
            self.assertEqual(receipt["probabilities"], {"analytic": .52, "simulation": .5})
            self.assertEqual(receipt["unsupported_products"], ["cover", "total"])
            canonical.verify_receipt(self.root, receipt)
            self.assertIn("mens-college-basketball", results.source_url(receipt))
            self.assertIn("groups=50", results.source_url(receipt))
        with patch.object(cbb, "utcnow", return_value=LATE):
            retry = cbb.register(self.card_path, self.artifact, self.context, self.root)
        self.assertEqual(retry["status"], "ALREADY_REGISTERED")
        self.assertEqual(set(retry["existing"]), set(outcome["added"]))
        self.assertEqual((self.root / "registry.json").read_bytes(), before)

    def test_fresh_registration_requires_hosted_provenance_before_any_receipt(self):
        doc = d.read(self.stage / "stage-provenance.json")
        doc["fixtures"][0]["input_snapshot_hash"] = "f" * 64
        (self.stage / "stage-provenance.json").write_text(json.dumps(doc))
        receipt = d.read(self.stage / "stage_receipt.json")
        receipt["provenance_sha256"] = d.digest(self.stage / "stage-provenance.json")
        (self.stage / "stage_receipt.json").write_text(json.dumps(receipt))
        (self.stage / "stage_manifest.json").write_text(json.dumps(d.manifest(self.stage, "stage_manifest.json")))
        with patch.object(cbb, "utcnow", return_value=WRITER), self.assertRaisesRegex(ValueError, "STAGE_PROVENANCE_MISMATCH"):
            cbb.register(self.card_path, self.artifact, self.context, self.root)
        self.assertFalse((self.root / "registry.json").exists())
        self.assertFalse((self.root / "draws").exists())

    def test_writer_clock_and_partial_registration(self):
        with patch.object(cbb, "utcnow", return_value=TIP):
            report = cbb.register(self.card_path, self.artifact, self.context, self.root)
        self.assertEqual(report["status"], "PARTIAL_REGISTRATION")
        self.assertEqual(report["late_event_ids"], ["CBB:101"])
        self.assertEqual(len(report["added"]), 1)
        with patch.object(cbb, "utcnow", return_value=LATE):
            blocked = cbb.register(self.card_path, self.artifact, self.context, self.work / "empty")
        self.assertEqual(blocked["status"], "BLOCKED")
        self.assertFalse((self.work / "empty/registry.json").exists())

    def test_tip_crossed_during_prepare_and_interruption_retry(self):
        with patch.object(cbb, "utcnow", side_effect=[WRITER, WRITER, WRITER, TIP, TIP, TIP]):
            result = cbb.register(self.card_path, self.artifact, self.context, self.root)
        self.assertEqual(result["late_event_ids"], ["CBB:101"])
        self.assertEqual(len(result["added"]), 1)
        empty = self.work / "interrupted"
        replace = cbb.os.replace
        def interrupt(src, dest):
            if Path(dest).name == "registry.json":
                raise InterruptedError("synthetic writer interruption")
            return replace(src, dest)
        with patch.object(cbb.os, "replace", side_effect=interrupt), patch.object(cbb, "utcnow", return_value=WRITER):
            with self.assertRaises(InterruptedError):
                cbb.register(self.card_path, self.artifact, self.context, empty)
        self.assertFalse((empty / "registry.json").exists())
        with patch.object(cbb, "utcnow", return_value=LATE):
            self.assertEqual(cbb.register(self.card_path, self.artifact, self.context, empty)["status"], "BLOCKED")

    def test_reject_source_draw_pit_scope_tamper(self):
        (self.stage / "inputs/source.json").write_bytes(b"changed")
        (self.stage / "stage_manifest.json").unlink()
        d.write(self.stage / "stage_manifest.json", d.manifest(self.stage, "stage_manifest.json"))
        with self.assertRaisesRegex(ValueError, "SOURCE_RECEIPT_BINDING"):
            daily_reg.validate_stage(self.stage, "cbb", self.context)
        row = self.card["forecasts"][0]
        for changes, reason in (({"p_home_win_sim": .51}, "PAIRED_WINNER"), ({"pregame_cutoff_utc": LATE}, "CHRONOLOGY"),
                                ({"model_input_snapshot": {**row["model_input_snapshot"], "d1": False}}, "IDENTITY")):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, reason):
                cbb.winner(self.card, {**row, **changes}, self.card_path.parent / "101.npz")

    def test_concurrent_writers_and_previously_partial_retry(self):
        def attempt(_):
            return cbb.register(self.card_path, self.artifact, self.context, self.root)
        with patch.object(cbb, "utcnow", return_value=WRITER), ThreadPoolExecutor(max_workers=2) as pool:
            reports = list(pool.map(attempt, (1, 2)))
        self.assertEqual(sorted(r["status"] for r in reports), ["ALREADY_REGISTERED", "REGISTERED"])
        # Retain only the first receipt to exercise an incomplete earlier enrollment.
        # At the later deadline its prior timestamp cannot admit a previously absent key.
        reg = d.read(self.root / "registry.json")
        subset = {k: v for k, v in reg["forecasts"].items() if v["event_id"] == "CBB:101"}
        from scripts.register_mlb_calibration import atomic_json
        atomic_json(self.root / "registry.json", {**reg, "forecasts": subset})
        before = (self.root / "registry.json").read_bytes()
        with patch.object(cbb, "utcnow", return_value=LATE):
            retry = attempt(None)
        self.assertEqual(retry["existing"], list(subset))
        self.assertEqual(retry["late_event_ids"], ["CBB:102"])
        self.assertEqual((self.root / "registry.json").read_bytes(), before)

    def test_frozen_proof_corruption_is_visible_on_readback(self):
        with patch.object(cbb, "utcnow", return_value=WRITER):
            cbb.register(self.card_path, self.artifact, self.context, self.root)
        row = next(iter(d.read(self.root / "registry.json")["forecasts"].values()))
        (self.root / "cbb-proof" / (row["proof_sha256"]["verification.json"] + ".json")).write_text("{}")
        with self.assertRaisesRegex(ValueError, "REGISTERED_PROOF_HASH"):
            canonical.verify_receipt(self.root, row)

    def test_archive_digest_checked_before_extracting(self):
        archive = self.work / "archive.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("example.txt", "synthetic")
        def download(cmd, stdout, stderr, check):
            self.assertEqual(cmd[-1], "repos/" + daily_reg.REPOSITORY + "/actions/artifacts/55/zip")
            stdout.write(archive.read_bytes())
            stdout.flush()
        with patch.object(cbb.subprocess, "run", side_effect=download):
            with self.assertRaisesRegex(ValueError, "ARTIFACT_ARCHIVE_HASH"):
                cbb.download(self.artifact, self.work / "bad", self.context)
            self.assertFalse((self.work / "bad/example.txt").exists())
            cbb.download({**self.artifact, "digest": "sha256:" + d.digest(archive)}, self.work / "good", self.context)
        self.assertEqual((self.work / "good/example.txt").read_text(), "synthetic")
