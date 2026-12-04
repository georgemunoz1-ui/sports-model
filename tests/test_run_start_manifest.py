import datetime as dt
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import daily_card_workflow as daily
from scripts import daily_product_source as product_source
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
            self.assertIn("manifest_schema_validated=false", github_output.read_text())
        import yaml
        workflow = yaml.load((daily.ROOT/".github/workflows/daily-card.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertIn("needs.validate.outputs.manifest_schema_validated == 'true'", workflow["jobs"]["register"]["if"])
        self.assertEqual(workflow["jobs"]["validate"]["outputs"]["manifest_schema_validated"],
                         "${{ steps.date.outputs.manifest_schema_validated }}")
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
            # Substitute authenticated network I/O only; stage verification and typed admission are real.
            op = dest.parent / "evidence-raw-operational-2026-12-03-924-1"
            self.assertEqual(daily.stage(op, self.day, "raw-operational", lambda root: {"status": "ACQUIRED"}), 0)
            run = {"id": 924, "run_attempt": 1, "head_sha": "a"*40,
                   "repository": {"full_name": product_source.REPOSITORY}, "path": ".github/workflows/daily-card.yml"}
            metadata = {"run_id": "924", "attempt": "1", "source_commit": "a"*40, "run": run,
                        "artifacts": [{"id": i, "name": folder.name, "digest": "sha256:"+"b"*64,
                                       "workflow_run": run} for i, folder in enumerate((op, dest), 1)]}
            with patch.object(product_source, "resolve_producer_metadata", return_value=metadata), \
                    patch.object(product_source, "verify_artifact_archive", return_value="b"*64):
                def check(name, reason, expected_binding):
                    out = self.root / name
                    self.assertEqual(daily.finalize(self.day, dest.parent, out), 2)
                    report = daily.read(out / "report.json")
                    self.assertEqual(report["run_start_manifest"], expected_binding)
                    self.assertFalse(report["full_slate_certified"])
                    stage = report["stage_results"]["nba"]
                    if reason:
                        self.assertEqual(stage["reason"], reason)
                        self.assertEqual(stage["status"], "MISSING_OR_INVALID_ARTIFACT")
                    else:
                        self.assertEqual(stage["status"], daily.EMPTY_PROVIDER)
                    self.assertEqual(daily.read(out / "product_manifest.json")["admitted_count"], 0)
                    return out

                def rewrite(receipt):
                    (dest/"stage_receipt.json").unlink()
                    daily.write(dest/"stage_receipt.json", receipt)
                    (dest/"stage_manifest.json").unlink()
                    daily.write(dest/"stage_manifest.json", daily.manifest(dest, "stage_manifest.json"))

                bound = valid["run_start_manifest"]
                out = check("wrong-declaration", "STAGE_RUN_START_MANIFEST_BINDING", bound)
                self.assertEqual((out/"run_start.manifest").read_bytes(), self.raw)
                self.assertEqual(daily.read(out/"product_manifest.json")["artifact_files"]["run_start.manifest"], self.pin)
                (dest/"run_start.manifest").write_bytes(self.raw.strip())
                rewrite(valid)
                check("wrong-bytes", "STAGE_RUN_START_MANIFEST_READBACK", bound)
                (dest/"run_start.manifest").write_bytes(self.raw)
                rewrite(valid)
                check("matched-binding", None, bound)
                with patch.dict(os.environ, {"RUN_MANIFEST_MODE": "diagnostic", "RUN_MANIFEST_SHA256": ""}):
                    for stage in (op, dest):
                        rec = daily.read(stage/"stage_receipt.json")
                        rec["run_start_manifest"] = binding(self.day, repo=self.root)
                        (stage/"run_start.manifest").unlink()
                        (stage/"stage_receipt.json").unlink()
                        daily.write(stage/"stage_receipt.json", rec)
                        (stage/"stage_manifest.json").unlink()
                        daily.write(stage/"stage_manifest.json", daily.manifest(stage, "stage_manifest.json"))
                    unbound = check("diagnostic", None, binding(self.day, repo=self.root))
                    self.assertFalse((unbound/"run_start.manifest").exists())
                    (dest/"run_start.manifest").write_bytes(self.raw)
                    (dest/"stage_manifest.json").unlink()
                    daily.write(dest/"stage_manifest.json", daily.manifest(dest, "stage_manifest.json"))
                    check("unexpected-bytes", "DIAGNOSTIC_UNEXPECTED_RUN_START_MANIFEST", binding(self.day, repo=self.root))
