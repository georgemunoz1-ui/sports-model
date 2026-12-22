"""Cross-PR fixtures keep held CFB rows distinct from active paired distributions."""
import csv
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from scripts import council_views, slate_dashboard, slate_panels, slate_verify


class MixedReadback(unittest.TestCase):
    def make(self, root, prior=None):
        day = '2026-12-21'
        captured = '2026-12-21T10:00:00Z'
        first = dict(id='1', league='FBS', start='2026-12-21T22:00:00Z', home='A',
                     away='B', hid='10', aid='20', neutral=True, habbr='A', aabbr='B',
                     captured=captured, quote={})
        games = [first, dict(first,id='2',league='FCS'), dict(first,id='3',league='NBA')]
        root.mkdir()
        (root/'slate.json').write_text(json.dumps(games))
        (root/'raw.gz').write_bytes(gzip.compress(b'{}'))
        sources = [dict(league=league,date=date,status='ok',file='raw.gz',
                        sha256_raw=hashlib.sha256(b'{}').hexdigest())
                   for league in ('FBS','FCS','NBA','NHL','MLB','NFL','CBB','MLS','WNBA')
                   for date in ('20261221','20261222')]
        (root/'sources.json').write_text(json.dumps(dict(day=day, complete_sources=True,
            sources=sources, counts={'FBS':1,'FCS':1,'NBA':1}, excluded=[])))
        np.savez(root/'pairs.npz',home=[110,104,106],away=[106,110,108])
        data = {'3':dict(created=captured,draws='pairs.npz',model='synthetic')}
        with patch.object(slate_dashboard, 'utc', return_value='2026-12-21T10:15:00Z'):
            summary = slate_dashboard.build(day,root,games,{},data,prior)
        self.assertEqual(summary['paired'],1)
        self.assertEqual(summary['sides'],6)
        return json.loads((root/'card.json').read_bytes())

    def test_held_census_and_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            prior = None
            for stage in ('initial','refresh'):
                root = Path(tmp)/stage
                card = self.make(root,prior)
                self.assertFalse(card['authority'])
                views = slate_panels.verify_packet(root,card)
                self.assertEqual([v.get('visual',{}).get('n',0) for v in views],[0,0,3])
                self.assertEqual(council_views.render(root)['missing_sides'],12)
                report,records = slate_verify.verify(root,prior)
                self.assertEqual(report['counts']['cfb_held'],2)
                self.assertEqual([r['event'] for r in records],['3'])
                prior = root

    def test_partial_exit_retains_independent_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/'initial'
            self.make(root)
            council_views.render(root)
            result = subprocess.run([sys.executable, 'scripts/slate_verify.py', str(root)],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Partial coverage', result.stderr)
            self.assertEqual(json.loads(result.stdout)['counts']['cfb_held'], 2)
            with (root/'event-audit.csv').open() as f:
                self.assertEqual([r['event'] for r in csv.DictReader(f)], ['3'])

    def test_held_game_cannot_inherit_draws_even_with_new_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/'initial'
            card = self.make(root)
            views = slate_panels.verify_packet(root,card)
            def html():
                return slate_panels.embed(views,card['day'],linked=True)
            old = html()
            views[0]['visual'] = views[2]['visual']
            page = (root/'card.html').read_text().replace(old,html())
            (root/'card.html').write_text(page)
            (root/'visual-manifest.json').write_text(json.dumps(slate_panels.manifest(card,views,page)))
            with self.assertRaises((ValueError, AssertionError)):
                slate_verify.verify(root)
