"""Deterministic synthetic-only invariants, no forecasts of real games or network."""
from unittest import TestCase
from unittest.mock import patch

from . import fbs_recovery as x
from . import freeze as f


class OfflineRecovery(TestCase):
    def setUp(self):
        self.rows = [dict(league='FBS',id=k,home='Home',away='Away',hid='1',aid='2',
                          neutral=True,start='2026-12-22T22:00:00Z',quote={'home_ml':-125})
                     for k in sorted(x.IDS)]
        self.card = dict(run=x.RUN, revision=x.SHA, day=x.DAY, authority=False,
                         games=self.rows, built='2026-12-22T17:00:00Z')
        self.now = f.CLOCK('2026-12-22T17:50:00Z')
        self.law = dict(f.identity(self.rows[0]), issues=[],
                        laws={f.LAB:[[17,10,.6],[14,21,.4]]})
        stamp = '2026-12-22T17:55:00Z'
        self.fresh = dict(self.rows[0],source='raw/file',captured=stamp,
                          quote=dict(captured=stamp,home_ml=-110,away_ml=-110,home_line=-3.5,total=32.5))
        self.issued = f.CLOCK('2026-12-22T18:00:00Z')

    def test_prices_and_original_clock(self):
        out = x.projection(self.card,self.rows,self.now)
        self.assertTrue(all('quote' not in g for g in out['games']))
        self.assertNotEqual(out['built'],out['initial_built'])
        self.assertEqual(out['initial_built'],self.card['built'])
        for override in (dict(authority=True),dict(built='2026-12-22T18:30Z'),
                         dict(built='2026-12-22T11:30Z'),dict(revision='a'*40)):
            with self.assertRaises(ValueError):
                x.projection(dict(self.card,**override),self.rows,self.now)
        with self.assertRaises(ValueError):
            x.projection(self.card,self.rows[:2],self.now)

    def test_new_quote_and_no_native(self):
        result, = x.settle([self.law],[self.fresh],self.now,self.issued)
        for c in result['cells'].values():
            self.assertEqual(set(c['arms']),{f.LAB})
        self.assertEqual(result['cells']['ML']['market'],[.5,.5])
        for invalid in ('incumbent', 'stage_control', 'qb'):
            with self.assertRaises(ValueError):
                x.settle([dict(self.law,**{invalid:{}})],[self.fresh],self.now,self.issued)
        with self.assertRaises(ValueError):
            x.settle([self.law],[dict(self.fresh,captured='2026-12-22T17:49Z')],self.now,self.issued)

    def test_start_and_orientation(self):
        for rows in ([],[dict(self.fresh,hid='3')],[self.fresh,self.fresh]):
            result, = x.settle([self.law],rows,self.now,self.issued)
            self.assertNotIn('cells',result)
        result, = x.settle([self.law],[self.fresh],self.now,f.CLOCK(self.law['start']))
        self.assertEqual(result['hold'],'POST_START')

    def test_wrong_attempt(self):
        with patch.dict('os.environ',GITHUB_REPOSITORY=x.REPO,GITHUB_ACTIONS='true'), \
             patch.object(x.hosted,'api',return_value=dict(id=int(x.RUN),run_attempt=2)), \
             self.assertRaises(ValueError):
            x.acquire(None)
