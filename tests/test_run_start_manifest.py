import datetime as dt
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import daily_card_workflow as daily
from scripts.run_start_manifest import binding, verify_stage


class ManifestBinding(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.day = "2026-12-03"
        self.source = self.root / "data/run_start_manifests/2026-12-03.manifest"
        self.source.parent.mkdir(parents=True)
        self.raw = b'{"unit-test":true}  \r\n'
        self.source.write_bytes(self.raw)
        self.pin = hashlib.sha256(self.raw).hexdigest()
        self.env = {"RUN_MANIFEST_MODE": "required", "RUN_MANIFEST_SHA256": self.pin}

    def test_raw_bytes_survive_transport_and_whitespace_edit_is_rejected(self):
        dest = self.root / "stage"
        dest.mkdir()
        result = binding(self.day, repo=self.root, env=self.env, output=dest)
        self.assertFalse(result["schema_validated"])
        self.assertEqual((dest / "run_start.manifest").read_bytes(), self.raw)
        verify_stage(dest, {"run_start_manifest": result}, result)
        (dest / "run_start.manifest").write_bytes(self.raw.strip())
        with self.assertRaisesRegex(ValueError, "READBACK"):
            verify_stage(dest, {"run_start_manifest": result}, result)
        self.source.write_bytes(self.raw.strip())
        with self.assertRaisesRegex(ValueError, "MANIFEST_INVALID"):
            binding(self.day, repo=self.root, env=self.env)

    def test_missing_invalid_mismatch_and_wrong_date(self):
        for bad in ("1" * 64, "X", "0" * 63):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "MANIFEST_INVALID"):
                binding(self.day, repo=self.root, env={**self.env, "RUN_MANIFEST_SHA256": bad})
        with self.assertRaisesRegex(ValueError, "MANIFEST_REQUIRED"):
            binding("2026-12-04", repo=self.root, env=self.env)
        with self.assertRaisesRegex(ValueError, "MANIFEST_REQUIRED"):
            binding(self.day, repo=self.root, env={"RUN_MANIFEST_MODE": "required"})
        self.source.unlink()
        self.source.symlink_to(self.root / "other")
        with self.assertRaisesRegex(ValueError, "MANIFEST_INVALID"):
            binding(self.day, repo=self.root, env=self.env)

    def test_only_explicit_hosted_diagnostic_may_omit_pin(self):
        self.assertEqual(binding(self.day, repo=self.root, env={"RUN_MANIFEST_MODE": "diagnostic"})["status"],
                         "DIAGNOSTIC_UNBOUND")
        for env in ({"VALIDATED_ATTEMPT": "1"}, {**self.env, "RUN_MANIFEST_MODE": "diagnostic"}):
            with self.assertRaisesRegex(ValueError, "CONFLICT"):
                binding(self.day, repo=self.root, env=env)

    def test_validation_retains_bytes_before_stages_and_emits_only_valid_pins(self):
        from scripts import register_daily_card as register
        clock = dt.datetime(2026, 12, 3, 16, tzinfo=dt.timezone.utc)
        output = self.root / "validation"
        github_output = self.root / "outputs"
        env = {**self.env, "GITHUB_RUN_ATTEMPT": "1", "GITHUB_EVENT_NAME": "schedule",
               "GITHUB_RUN_ID": "924", "GITHUB_OUTPUT": str(github_output), "GITHUB_SHA": "a"*40}
        with patch.object(daily, "ROOT", self.root), patch.object(daily, "now", return_value=clock), \
                patch.dict(os.environ, env, clear=True), patch("sys.argv", ["daily", "validate", "--output", str(output)]):
            self.assertEqual(daily.main(), 0)
            self.assertEqual((output/"run_start.manifest").read_bytes(), self.raw)
            self.assertEqual(daily.read(output/"receipt.json")["run_start_manifest"]["sha256"], self.pin)
            self.assertIn("manifest_sha256="+self.pin, github_output.read_text())
        event = {"repository":{"full_name":register.REPOSITORY, "default_branch":"main"}}
        env.update(GITHUB_REPOSITORY=register.REPOSITORY, GITHUB_REF="refs/heads/main", VALIDATED_ATTEMPT="1",
                   RUN_MANIFEST_MODE="diagnostic", RUN_MANIFEST_SHA256="")
        with patch.object(daily, "now", return_value=clock), patch.object(register, "ROOT", self.root):
            with self.assertRaisesRegex(ValueError, "REGISTRATION_REQUIRES_BOUND_MANIFEST"):
                register.runtime_context(self.day, None, env=env, event=event, checkout_sha="a"*40)

    def test_stage_refuses_before_producer_and_finalizer_rejects_mixed_identity(self):
        dest = self.root / "inputs/evidence-nba-2026-12-03-924-1"
        clock = dt.datetime(2026, 12, 3, 16, tzinfo=dt.timezone.utc)
        env = {**self.env, "GITHUB_RUN_ID": "924", "GITHUB_RUN_ATTEMPT": "1", "VALIDATED_ATTEMPT": "1"}
        # stage() resolves the checkout SHA before entering the run.
        with patch.object(daily, "ROOT", self.root), patch.object(daily.subprocess, "check_output", return_value="a"*40), \
                patch.object(daily, "now", return_value=clock), patch.dict(os.environ, env, clear=True):
            with patch.dict(os.environ, {"RUN_MANIFEST_SHA256": "b" * 64}):
                self.assertEqual(daily.stage(self.root/"blocked", self.day, "nba",
                                             lambda root: self.fail("producer ran")), 2)
                self.assertIn("MANIFEST_INVALID", daily.read(self.root/"blocked/stage_receipt.json")["reason"])
            self.assertEqual(daily.stage(dest, self.day, "nba", lambda root: {"status": daily.EMPTY_PROVIDER}), 0)
            valid = daily.read(dest/"stage_receipt.json")
            self.assertEqual(valid["run_start_manifest"]["sha256"], self.pin)
            (dest/"stage_receipt.json").unlink()
            daily.write(dest/"stage_receipt.json", {**valid, "run_start_manifest": {"sha256": "a"*64}})
            (dest/"stage_manifest.json").unlink()
            daily.write(dest/"stage_manifest.json", daily.manifest(dest, "stage_manifest.json"))
            self.assertEqual(daily.finalize(self.day, dest.parent, self.root/"aggregate"), 2)
            report = daily.read(self.root/"aggregate/report.json")
            self.assertEqual(report["stage_results"]["nba"]["reason"], "STAGE_RUN_START_MANIFEST_BINDING")
            self.assertEqual(report["run_start_manifest"]["sha256"], self.pin)
            self.assertFalse(report["full_slate_certified"])
