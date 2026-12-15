import json
import os
from pathlib import Path
import tempfile
import unittest

from scripts.recover_rj006 import BUNDLE, OWNER, SOURCE, V1, V2, recover, verify


class TestRecovery(unittest.TestCase):
    def test_changed_archive_fails_before_git(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "bad").write_bytes(b"unknown archive")
            with self.assertRaisesRegex(ValueError, "bundle SHA-256"):
                recover(root / "bad", root / "evidence")
            self.assertEqual(list(root.iterdir()), [root / "bad"])

    def test_protect_existing(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileExistsError):
                recover(Path(d) / "missing", Path(d))

    def test_reference(self):
        receipt = json.loads((Path(__file__).resolve().parents[1] /
                              "docs/releases/2026-12-14-rj006/receipt.json").read_bytes())
        self.assertEqual(receipt["bundle_sha256"], BUNDLE)
        for path, sha in OWNER.items():
            self.assertEqual(receipt["sha256"][path], sha)
        self.assertEqual(receipt["v1_disposition"], "REJECTED_DO_NOT_USE")
        self.assertFalse(receipt["registry_changed"])
        self.assertFalse(receipt["release_eligible"])
        self.assertFalse(receipt["action_authority"])

    @unittest.skipUnless(os.environ.get("RJ006_STAGED"), "Requires extracted historical evidence")
    def test_verified_and_negative_fixtures(self):
        source = Path(os.environ["RJ006_STAGED"]).resolve()
        receipt = verify(source)
        self.assertEqual(receipt["source_files_verified"], 12)
        self.assertEqual(receipt["v2_verified"], 9)
        with tempfile.TemporaryDirectory(dir=source.parent) as d:
            clone = Path(d)
            for rel in receipt["sha256"]:
                target = clone / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                os.link(source / rel, target)
            for rel in (V2 + "features.csv", V1 + "INVALIDATION.json",
                        SOURCE + "play_by_play_2015.csv.gz"):
                target = clone / rel
                target.unlink()
                target.write_bytes(b"corrupt")
                with self.assertRaises(ValueError):
                    verify(clone)
                target.unlink()
                os.link(source / rel, target)
            (clone / V2 / "additional").touch()
            with self.assertRaisesRegex(ValueError, "v2 census"):
                verify(clone)
