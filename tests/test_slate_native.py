"""Offline verification of stage identity, times, path multiplicity and failure isolation."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from slate_native import native, sha


class TestNative(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / 'evidence-cbb-2026-12-20-123-1'
        (self.folder / 'native').mkdir(parents=True)
        env = patch.dict(os.environ, GITHUB_RUN_ID='123', GITHUB_RUN_ATTEMPT='1', GITHUB_SHA='abcd')
        env.start()
        self.addCleanup(env.stop)
        start = '2026-12-21T01:00:00Z'
        self.games = []
        rows = []
        for key in ('1234', '5678'):
            g = dict(id=key, league='CBB', start=start, hid='h'+key, aid='a'+key, neutral=False)
            self.games.append(g)
            home = np.array([80, 80, 80, 74], np.int32)
            away = np.array([67, 67, 67, 76], np.int32)
            name = key+'.npz'
            file = self.folder / 'native' / name
            np.savez_compressed(file, home=home, away=away)
            sim = dict(n=len(home), file=name, seed=1, sha256=sha(file.read_bytes()),
                       packed_pair_sha256=sha(np.column_stack((home, away)).tobytes()))
            rows.append(dict(event_id='CBB:'+key, model_id='test', action_authority=False,
                             start_time_utc=start, forecast_status='FORECAST_GENERATED',
                             model_input_snapshot=dict(h=g['hid'], a=g['aid'], id=key, neutral=False, utc=start),
                             simulation=sim, p_home_win_sim=.75, settlement='FULL_GAME_INCLUDING_OVERTIME'))
        self.card = dict(generated_at_utc='2026-12-20T23:00:00Z', as_of_utc='2026-12-20T22:00:00Z',
                         league='CBB', forecasts=rows)
        self.receipt = dict(schema='sports.daily_card_stage.v1', stage='cbb', date='2026-12-20',
                            code_sha='abcd', run_id='123', run_attempt='1', status='PARTIAL_NATIVE_OUTPUT',
                            official_units=0, action_authority=False, research_only=True, market_overlay=False,
                            card='native/card.json', started_at_utc='2026-12-20T22:00:00Z',
                            finished_at_utc='2026-12-21T01:01:00Z', verified_event_ids=[x['event_id'] for x in rows])
        self.seal()

    def seal(self):
        p = self.folder / 'native/card.json'
        p.write_text(json.dumps(self.card))
        self.receipt['card_sha256'] = sha(p.read_bytes())
        (self.folder / 'stage_receipt.json').write_text(json.dumps(self.receipt))
        hashes = {str(x.relative_to(self.folder)):sha(x.read_bytes()) for x in self.folder.rglob('*')
                  if x.is_file() and x.name != 'stage_manifest.json'}
        (self.folder / 'stage_manifest.json').write_text(json.dumps(hashes))

    def test_bad_pair_isolated(self):
        (self.folder/'native/1234.npz').write_bytes(b'corrupted')
        result = native(self.games, self.root, self.root)
        self.assertEqual(list(result), ['5678'])
        with np.load(self.root/result['5678']['draws']) as z:
            self.assertEqual((z['home'] > z['away']).mean(), .75)

    def test_clock(self):
        self.card['generated_at_utc'] = self.games[0]['start']
        self.seal()
        self.assertFalse(native(self.games, self.root, self.root))

    def test_team_and_time(self):
        self.games[0]['hid'] = 'unknown'
        self.games[1]['start'] = '2026-12-21T01:10:00Z'
        self.assertFalse(native(self.games, self.root, self.root))

    def test_bad_receipt(self):
        (self.folder/'stage_receipt.json').write_text('{}')
        self.assertFalse(native(self.games, self.root, self.root))

    def test_wrong_producer(self):
        os.environ['GITHUB_SHA'] = 'wrong'
        self.assertFalse(native(self.games, self.root, self.root))
