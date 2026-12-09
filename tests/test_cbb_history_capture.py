import hashlib
import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
import subprocess
from unittest import TestCase, mock

from scripts import cbb_history_capture as cbb


HEAD = "a" * 40
FIXED = datetime(2026, 12, 8, 15, tzinfo=timezone.utc)


class HistoryCaptureTests(TestCase):
    def test_retries_an_unavailable_git_reference_and_excludes_credentials(self):
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "test-only"}), mock.patch.object(cbb.time, "sleep"), mock.patch.object(
                cbb.subprocess, "run", side_effect=[subprocess.TimeoutExpired("git", 20),
                        subprocess.CompletedProcess([], 0, f"{HEAD}\trefs/heads/main\n")]) as run:
            self.assertEqual(cbb.public_revision(), HEAD)
        self.assertEqual(run.call_count, 2)
        self.assertNotIn("GITHUB_TOKEN", run.call_args.kwargs["env"])
        self.assertEqual(run.call_args.args[0][-2:], [cbb.URL, cbb.REF])

    def test_rejects_wrong_ambiguous_or_empty_reference_and_exhaustion(self):
        for output in ("", f"{HEAD}\trefs/heads/other\n", f"{HEAD}\t{cbb.REF}\n" * 2,
                       f"{'0'*40}\t{cbb.REF}\n", f"bad\t{cbb.REF}\n"):
            with self.subTest(output=output), mock.patch.object(cbb.subprocess, "run", return_value=
                    subprocess.CompletedProcess([], 0, output)), self.assertRaisesRegex(ValueError, "MALFORMED"):
                cbb.public_revision()
        with mock.patch.object(cbb.time, "sleep"), mock.patch.object(cbb.subprocess, "run",
                side_effect=subprocess.CalledProcessError(2, ["git"])) as run, self.assertRaises(subprocess.CalledProcessError):
            cbb.public_revision()
        self.assertEqual(run.call_count, 3)

    def test_input_manifest_matches_original_pinned_capture_except_for_ref_receipt(self):
        if "CBB_PINNED_CHECKOUT" not in os.environ:
            self.skipTest("requires pinned CBB checkout")
        import tempfile
        native = cbb.load_pinned_capture(Path(os.environ["CBB_PINNED_CHECKOUT"]))
        branch_api = f"https://api.github.com/repos/{cbb.HISTORY_REPO}/branches/main"
        def retained_bytes(url):
            if url == branch_api:
                return json.dumps({"commit": {"sha": HEAD}}).encode()
            return url.encode()
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(native, "now", return_value=FIXED), mock.patch.object(
                native, "remote", side_effect=retained_bytes) as get, mock.patch.object(cbb, "public_revision", return_value=HEAD):
            root = Path(tmp)
            day = date(2026, 12, 8)
            native.capture(day, root / "before")
            get.reset_mock()
            cbb.capture(native, day, root / "after")
            self.assertNotIn(mock.call(branch_api), get.call_args_list)
            def load(name):
                return json.loads((root / name / "manifest.json").read_bytes())
            original, repaired = load("before"), load("after")
            reference = json.loads((root / "after" / "history-ref.json").read_bytes())
            self.assertEqual(reference["sha"], HEAD)
            self.assertEqual(reference["source_manifest_sha256"], hashlib.sha256((root/"after"/"manifest.json").read_bytes()).hexdigest())
            self.assertEqual(original, repaired)
            for row in repaired["entries"]:
                self.assertEqual(hashlib.sha256((root/"after"/row["file"]).read_bytes()).hexdigest(), row["sha256"])
