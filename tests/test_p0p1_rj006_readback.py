import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from scripts import rj006_readback as rb


class TestRJ006Readback(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.stage = self.root / "stage"
        self.stage.mkdir()
        self.payload = self.stage / "payload"
        self.payload.write_bytes(b"frozen")
        self.wanted = {"payload": rb.archive.digest(self.payload)}
        self.identity = rb.archive.identity_from_environment({
            "GITHUB_REPOSITORY": "fixture/test", "GITHUB_WORKFLOW": "archive-test",
            "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_SHA": "a" * 40, "GITHUB_EVENT_NAME": "test",
        })

    def test_reference(self):
        self.assertEqual(rb.expected()["receipt.json"], rb.PIN)
        self.assertEqual(len(rb.expected()), 47)

    def test_source_rejections(self):
        with patch.object(rb, "expected", return_value=self.wanted):
            extra = self.stage / "extra"
            extra.touch()
            with self.assertRaisesRegex(ValueError, "census"):
                rb.sources(self.stage)
            extra.unlink()
            with self.assertRaisesRegex(ValueError, "inside staging"):
                rb.prepare(self.stage, self.stage / "out", self.identity)
            self.payload.replace(self.root / "copy")
            self.payload.symlink_to(self.root / "copy")
            with self.assertRaisesRegex(ValueError, "linked"):
                rb.sources(self.stage)
            self.payload.unlink()
            self.payload.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "bytes differ"):
                rb.sources(self.stage)

    def roundtrip(self, stage):
        output = self.root / "archive"
        before = rb.prepare(stage, output, self.identity)
        local = self.root / "download.zip"
        shutil.copyfile(next(output.glob("*.zip")), local)
        sha = before["archive_sha256"]
        self.assertEqual(rb.check_zip(local, sha, self.identity), before)
        for key in ("durable_archive_verified", "registry_changed", "release_eligible", "action_authority"):
            self.assertIs(before[key], False)
        return local, sha

    def test_download_identity_and_independent_pin(self):
        with patch.object(rb, "expected", return_value=self.wanted):
            local, sha = self.roundtrip(self.stage)
            with self.assertRaisesRegex(ValueError, "identity"):
                rb.check_zip(local, sha, dict(self.identity, run_attempt="2"))
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                rb.check_zip(local, "f" * 64, self.identity)
        # A self-consistent ZIP and matching ZIP hash cannot substitute for the pinned subset.
        with self.assertRaisesRegex(ValueError, "differs from the RJ-006 receipt"):
            rb.check_zip(local, sha, self.identity)

    @unittest.skipUnless(os.environ.get("RJ006_STAGED"), "Requires private extracted evidence")
    def test_real_evidence_offline_roundtrip(self):
        self.roundtrip(Path(os.environ["RJ006_STAGED"]).resolve().parent)
