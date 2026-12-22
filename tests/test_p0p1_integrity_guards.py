"""Regression tests for fail-closed evidence, board checks and park factor reads."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import mock_open, patch

from harness import pipeline_e2e as board, result_content_checks as results
from sports import registry


class IntegrityGuards(unittest.TestCase):
    def test_broken_files_do_not_hide_valid_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for i, raw in enumerate([b'{', b'\xff', b'[]', b'{"games":"invalid"}']):
                (root / f'{i}.json').write_bytes(raw)
            good = dict(away='A', home='B', winner='B')
            (root/'valid.json').write_text(json.dumps(dict(date='2026-07-01', games=[good])))
            row = dict(good, date='2026-07-01', status='final', total=3, home_win=1)
            problems, n = results.winner_name_mismatch([row], td)
            self.assertEqual((len(problems), n), (4, 1))
            self.assertTrue(all('CORRUPT_EVIDENCE' in s for s in problems))
            with patch('builtins.open', side_effect=PermissionError('unreadable')):
                problems, n = results.winner_name_mismatch([row], td)
            self.assertEqual((len(problems), n), (5, 0))

    def test_box_counts_are_metadata_and_must_reconcile(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            day = "2026-08-08"
            meta = dict(record_id="BOXDUMP-EVIDENCE-test", games={day: 1},
                        parsed="test_parsed.json", sha256="1"*64)
            (root/"MANIFEST.json").write_text(json.dumps(meta))
            report = root/meta["parsed"]
            for sha, count in (("1"*64, 1), ("2"*64, 1), ("1"*64, 2)):
                report.write_text(json.dumps(dict(source_sha256=sha, by_date={day: [{}]*count})))
                issues, checked = results.winner_name_mismatch([], td)
                self.assertEqual(checked, 0)
                self.assertEqual(len(issues), int(sha != meta["sha256"] or count != 1))
            report.unlink()
            self.assertIn("CORRUPT_EVIDENCE", results.winner_name_mismatch([], td)[0][0])

    def test_unexpected_probe_error_propagates_and_restores(self):
        original = board.run_board
        gate = board.CS.status
        calls = []
        def interrupted(**kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError('probe failed')
            return original(**kwargs)
        with patch.object(board, 'run_board', interrupted):
            with self.assertRaisesRegex(RuntimeError, 'probe failed'):
                board.selftest()
        self.assertIs(board.CS.status, gate)
        self.assertTrue(board.selftest())

    def test_park_factors(self):
        default = {'Field': 1.05}
        with patch('builtins.open', mock_open(read_data='{"Field": 1.1}')):
            self.assertEqual(registry._load_pf(default), {'Field': 1.1})
        for raw in ('{', 'null', '{}', '{"Field":NaN}', '{"Field":0}', '{"Field":true}'):
            with self.subTest(raw=raw), patch('builtins.open', mock_open(read_data=raw)):
                with self.assertRaises(ValueError):
                    registry._load_pf(default)
        with patch('builtins.open', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                registry._load_pf(default)
        with patch('builtins.open', side_effect=FileNotFoundError):
            with self.assertWarnsRegex(RuntimeWarning, 'pre-backfill'):
                self.assertIs(registry._load_pf(default), default)
