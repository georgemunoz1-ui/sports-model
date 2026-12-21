"""Fault injection with temporary inputs. No forecast or registry writes."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from harness import pipeline_e2e as board, result_content_checks as evidence
from models.cfb import monte_carlo_v1 as mc
from sports import registry


class Evidence(unittest.TestCase):
    def test_invalid_records_and_unreadable_file(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td, 'probe.json')
            for raw in ('{', '[]', '{"games":"bad"}', '{"games":[1]}', '{"games":null}'):
                path.write_text(raw)
                errors, count = evidence.winner_name_mismatch([], td)
                self.assertEqual(count, 0)
                self.assertIn('CORRUPT_EVIDENCE '+str(path), errors[0])
            with patch('builtins.open', side_effect=PermissionError('denied')):
                self.assertIn('PermissionError', evidence.winner_name_mismatch([], td)[0][0])
            self.assertIn('FileNotFoundError', evidence.winner_name_mismatch([], Path(td,'absent'))[0][0])

    def test_missing_winner_and_metadata(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td,'box_dumps')
            folder.mkdir()
            (folder/'MANIFEST.json').write_text('{"games":{"2026-08-08":15}}')
            Path(td,'game.json').write_text('{"games":[{"away":"A","home":"H"}]}')
            self.assertEqual(evidence.winner_name_mismatch([], td), ([],0))


class Pipeline(unittest.TestCase):
    def test_unexpected_error_inside_negative_probe_escapes(self):
        gate = board.CS.status
        real = board.run_board
        calls = []
        def injected(**kw):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError('probe regression')
            return real(**kw)
        with patch.object(board,'run_board',injected):
            with self.assertRaisesRegex(RuntimeError,'probe regression'):
                board.selftest()
        self.assertIs(board.CS.status,gate)
        self.assertIs(board.run_board, real)

    def test_mutations(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(board.mutation_suite())


class ParkFactors(unittest.TestCase):
    def test_valid_and_broken(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td,'parks.json')
            with patch.object(registry.os.path,'join',return_value=str(p)):
                with self.assertWarns(RuntimeWarning):
                    self.assertEqual(registry._load_pf({'F':1}),{'F':1})
                for raw in ('{','[]','{}','{"A":null}','{"A":0}','{"A":NaN}',
                            '{"A":true}','{"A":1,"A":2}'):
                    p.write_text(raw)
                    with self.assertRaises(ValueError):
                        registry._load_pf({})
                p.write_text('{"A":1.05}')
                self.assertEqual(registry._load_pf({}),{'A':1.05})
                with patch('builtins.open',side_effect=PermissionError):
                    with self.assertRaises(PermissionError):
                        registry._load_pf({})


class Revision(unittest.TestCase):
    def test_git_wins(self):
        with patch.object(mc.subprocess,'check_output',return_value='a'*40+'\n'), patch.dict(os.environ,GITHUB_SHA='b'*40):
            self.assertEqual(mc.runtime_revision(),('a'*40,None))

    def test_no_trusted_checkout(self):
        for error in (FileNotFoundError(),subprocess.CalledProcessError(1,'git'),
                      subprocess.TimeoutExpired('git',5)):
            with patch.object(mc.subprocess,'check_output',side_effect=error):
                with patch.dict(os.environ,GITHUB_SHA='b'*40):
                    self.assertEqual(mc.runtime_revision(),('b'*40,'GITHUB_SHA_UNVERIFIED'))
                for invalid in ('','not-a-sha','0'*40):
                    with patch.dict(os.environ,GITHUB_SHA=invalid):
                        self.assertEqual(mc.runtime_revision(),('UNKNOWN','COMMIT_UNVERIFIED'))

    def test_receipt_flag_and_hash(self):
        state=dict(model_id='test',version='1',code_commit='a'*40,
                   parameters=dict(intercept=0,elo_diff_coefficient=0,neutral_site_coefficient=0,
                                   conference_game_coefficient=0), residual_model=dict(global_sigma=10))
        event=dict(event_id='fixture',week=1,game_start_utc='2026-08-01T00:00:00Z',
                   neutral_site=False,conference_game=False,population='FBS_VS_FBS',elo_diff_with_home_advantage=0)
        with patch.object(mc,'runtime_revision',return_value=('UNKNOWN','COMMIT_UNVERIFIED')):
            out=mc.run(event,state,mc.MIN_SIMS)
        self.assertFalse(out['model']['runtime_commit_verified'])
        self.assertFalse(out['governance']['action_authority'])
        self.assertEqual(out['output_hash'],mc.sha_obj({k:v for k,v in out.items()
                                                      if k not in ('generated_at_utc','output_hash')}))
