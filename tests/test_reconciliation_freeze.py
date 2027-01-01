"""Exercise the reconciliation guard on actual isolated commits."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.check_reconciliation_freeze import LEDGER, verify


class ReconciliationTests(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root).decode().strip()

    def commit(self):
        self.git("add", "-A")
        self.git("-c", "user.email=test@example.invalid", "-c", "user.name=Test",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.git("init", "-q")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "core.filemode", "false")
        for path, body in [(LEDGER, "original\n"), ("state.json", '{"v":{"old":null}}'),
                           ("docs/progress.md", "log\n"), ("data/frozen", "raw")]:
            p = self.root / path
            p.parent.mkdir(exist_ok=True)
            p.write_text(body)
        self.original = self.commit()
        self.ledger = self.root / LEDGER
        self.ledger.write_text("original\nAUTH-8\n")
        self.auth8 = self.commit()

    def test_exact_ledger_and_additive_journal(self):
        (self.root / "docs/progress.md").write_text("log\nnext\n")
        (self.root / "state.json").write_text('{"v":{"old":null},"future":1}')
        self.commit()
        verify(self.root, self.original, self.auth8)

    def test_unreviewed_append_edit_revert_delete_or_mode(self):
        for body in ("original\nAUTH-8\nAUTH-9\n", "edit\nAUTH-8\n", "original\n", None, "mode"):
            with self.subTest(body=body):
                self.git("reset", "--hard", self.auth8)
                if body is None:
                    self.ledger.unlink()
                elif body == "mode":
                    self.git("update-index", "--chmod=+x", LEDGER)
                else:
                    self.ledger.write_text(body)
                self.commit()
                with self.assertRaisesRegex(ValueError, "differs from AUTH-8"):
                    verify(self.root, self.original, self.auth8)

    def test_wrong_anchor_or_uncommitted_change(self):
        self.ledger.write_text("forged\n")
        with self.assertRaisesRegex(ValueError, "checkout"):
            verify(self.root, self.original, self.auth8)
        forged = self.commit()
        with self.assertRaisesRegex(ValueError, "must extend"):
            verify(self.root, self.original, forged)

    def test_numerical_state_and_journal_freeze(self):
        for path, body in (("data/frozen", "new"), ("state.json", "{}"),
                           ("docs/progress.md", "rewritten")):
            with self.subTest(path=path):
                self.git("reset", "--hard", self.auth8)
                (self.root / path).write_text(body)
                self.commit()
                with self.assertRaises(ValueError):
                    verify(self.root, self.original, self.auth8)
