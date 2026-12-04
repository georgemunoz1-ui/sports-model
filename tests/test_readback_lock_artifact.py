import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts import daily_card_workflow as daily
from scripts import readback_lock_artifact as lock


class LockReadbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "original"
        self.history = self.source / "history"
        self.history.mkdir(parents=True)
        (self.history / ".collector.lock").write_bytes(b"")
        (self.history / "dependency.lock").write_bytes(b"retained evidence")
        (self.history / "report.json").write_bytes(b'{"status":"SYNTHETIC_FIXTURE"}')
        self.rebuild_manifests()
        self.upload(self.bundle())
        self.miss = subprocess.CalledProcessError(1, ["gh", "api"], stderr=b"gh: Not Found (HTTP 404)")
        self.endpoint = "repos/owner/repo/actions/artifacts/123"
        self.output = self.root / "attempts"

    def rebuild_manifests(self):
        for directory, name in ((self.history, "manifest.json"), (self.source, "stage_manifest.json")):
            (directory / name).write_text(json.dumps(daily.manifest(directory, name)))

    def bundle(self, replace=None, omit=None):
        buf = io.BytesIO()
        with ZipFile(buf, "w") as zip_file:
            for p in sorted(self.source.rglob("*")):
                if p.is_file():
                    name = p.relative_to(self.source).as_posix()
                    if name != omit:
                        zip_file.writestr(name, (replace or {}).get(name, p.read_bytes()))
        return buf.getvalue()

    def upload(self, payload):
        self.payload = payload
        self.digest = hashlib.sha256(payload).hexdigest()
        self.meta = {"id": 123, "name": "contract-lockfile-45-2", "workflow_run": {"id": 45},
                     "expired": False, "digest": "sha256:" + self.digest}

    def api_result(self):
        return json.dumps(self.meta).encode()

    def readback(self):
        return lock.readback("owner/repo", 45, 2, 123, self.digest, self.source, self.output)

    def check_success(self, misses):
        replies = [self.miss] * misses + [self.api_result(), self.payload]
        with patch.object(lock, "api", side_effect=replies) as api, patch.object(lock.time, "sleep") as wait:
            self.readback()
        self.assertEqual([c.args[0] for c in api.call_args_list],
                         [self.endpoint] * (misses + 1) + [self.endpoint + "/zip"])
        self.assertEqual([c.args[0] for c in wait.call_args_list], [10, 20][:misses])
        for attempt in range(1, misses + 1):
            self.assertEqual(list((self.output / str(attempt)).iterdir()), [])
        winner = self.output / str(misses + 1)
        self.assertEqual((winner / "fixture.zip").read_bytes(), self.payload)
        self.assertEqual((winner / "restored/history/dependency.lock").read_bytes(), b"retained evidence")
        self.assertEqual((winner / "restored/history/.collector.lock").read_bytes(), b"")
        self.assertFalse((self.output / str(misses + 2)).exists())

    def test_first_read(self):
        self.check_success(0)

    def test_one_miss_then_download(self):
        self.check_success(1)

    def test_two_misses_then_download(self):
        self.check_success(2)

    def test_three_misses_refuse(self):
        with patch.object(lock, "api", side_effect=self.miss) as api, patch.object(lock.time, "sleep") as wait:
            with self.assertRaisesRegex(RuntimeError, "EXACT_REGRESSION_ARTIFACT_READBACK_REQUIRED"):
                self.readback()
        self.assertEqual(api.call_count, 3)
        self.assertEqual([c.args[0] for c in wait.call_args_list], [10, 20])
        self.assertFalse(list(self.output.rglob("restored")))

    def test_auth_denial_fails_immediately(self):
        error = subprocess.CalledProcessError(1, ["gh", "api"], stderr=b"gh: Bad credentials (HTTP 401)")
        with patch.object(lock, "api", side_effect=error) as api, patch.object(lock.time, "sleep") as wait:
            with self.assertRaisesRegex(RuntimeError, "LOCK_ARTIFACT_REQUEST_REJECTED:HTTP_401"):
                self.readback()
        api.assert_called_once_with(self.endpoint)
        wait.assert_not_called()

    def test_zip_transport_failure_gets_fresh_directory(self):
        with patch.object(lock, "api", side_effect=[self.api_result(), self.miss,
                                                   self.api_result(), self.payload]), patch.object(lock.time, "sleep"):
            self.readback()
        self.assertEqual(list((self.output / "1").iterdir()), [])
        self.assertTrue((self.output / "2/restored/stage_manifest.json").is_file())

    def assert_refused(self, error, zip_bytes=None):
        responses = [self.api_result(), self.payload if zip_bytes is None else zip_bytes]
        with patch.object(lock, "api", side_effect=responses), patch.object(lock.time, "sleep") as wait:
            with self.assertRaisesRegex(ValueError, error):
                self.readback()
            wait.assert_not_called()

    def test_archive_bytes_must_match_upload_receipt(self):
        self.assert_refused("ARCHIVE_SHA256_MISMATCH", self.payload + b"corrupt")

    def test_same_name_wrong_id_refused(self):
        self.meta["id"] = 124
        self.assert_refused("IDENTITY_MISMATCH")

    def test_wrong_run_refused(self):
        self.meta["workflow_run"]["id"] = 46
        self.assert_refused("IDENTITY_MISMATCH")

    def test_other_attempt_refused(self):
        self.meta["name"] = "contract-lockfile-45-1"
        self.assert_refused("IDENTITY_MISMATCH")

    def test_service_digest_must_match_upload(self):
        self.meta["digest"] = "sha256:" + "a" * 64
        self.assert_refused("METADATA_DIGEST_MISMATCH")

    def test_corruption_with_matching_transport_digest_still_fails_outer_manifest(self):
        self.upload(self.bundle(replace={"history/report.json": b"changed bytes"}))
        self.assert_refused("MANIFEST_MISMATCH")

    def test_nested_manifest_cannot_hide_behind_valid_outer(self):
        (self.history / "manifest.json").write_text(json.dumps({"report.json": "0" * 64}))
        (self.source / "stage_manifest.json").write_text(json.dumps(daily.manifest(self.source, "stage_manifest.json")))
        self.upload(self.bundle())
        self.assert_refused("MANIFEST_MISMATCH")

    def test_collector_lock_missing(self):
        self.upload(self.bundle(omit="history/.collector.lock"))
        self.assert_refused("FILE_CENSUS_MISMATCH")

    def test_valid_hashes_still_require_expected_dependency_lock(self):
        (self.history / "dependency.lock").write_bytes(b"")
        self.rebuild_manifests()
        self.upload(self.bundle())
        self.assert_refused("LOCK_DEPENDENCY_CONTENT_CHANGED")
