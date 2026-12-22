"""Visual references exercise synthetic data only."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import slate_references as refs


class ReferenceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.patch = patch.object(refs, 'ROOT', self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.day = '2026-12-21'
        self.cutoff = '2026-12-21T23:00:00Z'
        self.file = self.root / (self.day + '.json')
        self.game = dict(league='NFL', id='42', home='Home', away='Away',
                         start='2026-12-22T01:15:00Z')
        self.event = dict(self.game)
        self.game['quote'] = dict(home_line=-10.5, total=36.5)
        self.s = dict(kind='model', source='Example', origin='provider_api',
                      source_sha256=hashlib.sha256(b'synthetic').hexdigest(),
                      observed='2026-12-21T22:10:00Z', captured=self.cutoff,
                      market='ATS', period='full_including_ot', settlement='two_way_push_refund',
                      sides=[dict(side='away', line=10.5, value=.56)])
        self.event['snapshots'] = [self.s]
        self.doc = dict(schema=refs.SCHEMA, day=self.day, events=[self.event])

    def render(self):
        self.file.write_text(json.dumps(self.doc))
        r = refs.references(self.game, self.day, self.cutoff)
        self.assertEqual(r['sha256'], hashlib.sha256(self.file.read_bytes()).hexdigest())
        return r

    def rejected(self):
        r = self.render()
        self.assertFalse(r['rows'])
        self.assertTrue(r['issues'])

    def test_optional(self):
        r = refs.references(self.game, self.day, self.cutoff)
        self.assertIsNone(r['sha256'])
        self.assertIn('unavailable', r['issues'][0])
        for raw in ('{', '{"day":"x","day":"y"}', '[]'):
            self.file.write_text(raw)
            self.assertTrue(refs.references(self.game, self.day, self.cutoff)['issues'])
        self.doc['schema'] = 'v9'
        self.rejected()

    def test_all_kinds(self):
        self.event['snapshots'] += [
            dict(self.s, kind='offer', market='ML', sides=[dict(side='home', line=None, value=.85)]),
            dict(self.s, kind='position', market='OU', sides=[dict(side='under', line=36.5, value=21.35)])]
        r = self.render()
        self.assertEqual(r['issues'], [])
        self.assertEqual(r['rows'][0], dict(kind='model', source='Example', observed=self.s['observed'],
                                           market='ATS', side='away', line=10.5, value=.56))
        self.assertEqual([x['value'] for x in r['rows']], [.56, .85, 21.35])
        self.game['quote'] = {}
        r = self.render()
        self.assertEqual([x['kind'] for x in r['rows']], ['offer'])
        self.assertEqual(len(r['issues']), 2)

    def test_exact_binding(self):
        for k in ('league', 'id', 'home', 'away', 'start'):
            with self.subTest(k=k), patch.dict(self.event, {k:'other'}):
                self.rejected()
        self.doc['events'].append(self.event)
        self.rejected()

    def test_clocks_provider_scope(self):
        for kw in [dict(observed=''),dict(captured='2026-12-21T23:00:01Z'),
                   dict(observed='2026-12-21T23:00:01Z'),dict(captured='2026-12-21T23:00:00'),
                   dict(source='  '),dict(source_sha256='invalid'),dict(origin='screenshot'),
                   dict(period='first_half'),dict(settlement='three_way')]:
            with self.subTest(kw=kw), patch.dict(self.s, kw):
                self.rejected()
        self.s['captured'] = self.cutoff = self.game['start']
        self.rejected()

    def test_reject_bad_values_and_duplicates(self):
        for kw in [dict(line=-10.5),dict(line=9.5),dict(value=True),dict(value=1.1),
                   dict(value=float('nan')),dict(side='draw'),dict(side='over')]:
            with self.subTest(kw=kw), patch.dict(self.s['sides'][0], kw):
                self.rejected()
        self.event['snapshots'].append(self.s)
        self.rejected()

    def test_soccer(self):
        self.event['league'] = self.game['league'] = 'MLS'
        self.s.update(period='regulation_stoppage', market='ML', settlement='three_way',
                      sides=[dict(side='home', value=.45, line=None),
                             dict(side='away', value=.30, line=None)])
        self.rejected()
        self.s['sides'].append(dict(side='draw', value=.25, line=None))
        self.assertEqual(len(self.render()['rows']), 3)
        self.s['sides'][2]['value'] = .29
        self.rejected()
        self.s['kind'] = 'offer'
        self.assertEqual(len(self.render()['rows']), 3)
        self.s['settlement'] = 'two_way_push_refund'
        self.rejected()

    def test_nine_tracks(self):
        for league in ('NBA','CBB','WNBA','NFL','NHL','FBS','FCS','MLB','MLS'):
            with self.subTest(league=league):
                self.event['league'] = self.game['league'] = league
                self.s['period'] = 'regulation_stoppage' if league == 'MLS' else 'full_including_ot'
                self.assertEqual(len(self.render()['rows']), 1)
