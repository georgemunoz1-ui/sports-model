"""Synthetic rendering, chronology, market separation and corruption regressions."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from scripts import slate_dashboard as dashboard, slate_panels as panels
from scripts.slate_panel_smoke import example


class VisualCheck(unittest.TestCase):
    def test_mass_and_scenarios(self):
        packed = panels.bundle([0, 2], [1, 0], None, None, [1, 99])
        self.assertEqual(packed, panels.bundle([0]+[2]*99, [1]+[0]*99, None, None))
        self.assertEqual(packed['line'], -1.5)
        self.assertEqual(packed['total'], 2.5)
        self.assertEqual(packed['pairs'], [[0, 1, 1], [2, 0, 99]])
        for w in ([0, 2], [1, 1.3], [1], [1, float('inf')]):
            with self.assertRaises(ValueError):
                panels.bundle([0, 1], [2, 1], 0, 1, w)
        with self.assertRaises(ValueError):
            panels.bundle([1], [2], .25, 4)

    def test_identity_and_untrusted_content(self):
        g = dict(id='1', league='FBS', home='</script><bad>', away='A', start='2026-12-22T01:15:00Z',
                 neutral=True, quote={})
        card = dict(day='2026-12-21', built='2026-12-21T12:00:00Z', games=[g])
        v = panels.bind(card, dict(games=[dict(g, neutral=False, quote={'total':23})]))
        self.assertNotIn('prior_quote', v[0])
        self.assertNotIn('</script><bad>', panels.embed(v, card['day'], linked=True))
        self.assertIn('home', example())

    def test_build_with_hold_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = dict(id='1', home='H', away='A', habbr='H', aabbr='A', hid='h', aid='a',
                        league='NBA', start='2026-12-22T01:15:00Z', neutral=False, quote={})
            np.savez(root/'p.npz', home=[4, 5, 5], away=[1, 0, 0])
            with patch.object(dashboard,'utc',return_value='2026-12-21T15:00:00Z'):
                dashboard.build('2026-12-21', root, [game,dict(game,id='2')], {},
                                {'1':dict(model='f',created='2026-12-21T13:00:00Z',draws='p.npz')})
            card = json.loads((root/'card.json').read_bytes())
            first, second = panels.verify_packet(root, card)
            self.assertEqual(first['visual']['pairs'], [[4, 1, 1], [5, 0, 2]])
            self.assertNotIn('visual', second)
            self.assertFalse(card['authority'])
            html = root/'card.html'
            html.write_text(html.read_text().replace('Monte Carlo heatmap','tamper'))
            with self.assertRaises(ValueError):
                panels.verify_packet(root, card)
