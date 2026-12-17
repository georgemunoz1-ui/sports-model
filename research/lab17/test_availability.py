"""Schema and fail-closed checks only. No engine execution."""
import unittest
try:
    from .availability import TEAMS, reconcile, net_epm, parse, DAY, ET
except ImportError:
    from availability import TEAMS, reconcile, net_epm, parse, DAY, ET
from datetime import datetime


class AvailabilityTests(unittest.TestCase):
    def setUp(self):
        self.r={t:[dict(id=t+str(k),displayName=t+' Player '+str(k)) for k in range(6)] for t in TEAMS}
        self.m={t:{x['id']:2 for x in self.r[t]} for t in TEAMS}
        self.rows=[dict(team='LAL',player='LAL Player 0',status='Out',event='NBA:test')]

    def test_all_teams(self):
        table,err=reconcile(self.r,self.m,self.rows)
        self.assertEqual(len(table),30)
        self.assertFalse(err)
        self.assertEqual(table['LAL']['LAL0']['status'],'Out')

    def test_out_unmatched(self):
        self.m['LAL'].pop('LAL0')
        self.assertIn(['LAL','OUT_ZERO_ROTATION','LAL Player 0'],reconcile(self.r,self.m,self.rows)[1])

    def test_ambiguous(self):
        self.r['LAL'][1]['displayName']='LAL Player 0'
        self.assertTrue(reconcile(self.r,self.m,self.rows)[1])

    def test_duplicate_id(self):
        self.r['LAL'][1]['id']='NY0'
        self.assertTrue(reconcile(self.r,self.m,self.rows)[1])

    def test_missing_rotation(self):
        self.m.pop('BOS')
        self.assertTrue(reconcile(self.r,self.m,self.rows)[1])

    def test_out_still_active(self):
        table,_=reconcile(self.r,self.m,self.rows)
        rows={k:dict(pre=40,post=40,epm=0.) for k in table['LAL']}
        with self.assertRaisesRegex(ValueError,'Out still active'):
            net_epm(table['LAL'],rows)

    def test_single_matchup(self):
        stamp=datetime(DAY.year,DAY.month,DAY.day,18,0,tzinfo=ET)
        body=stamp.strftime('Injury Report: %m/%d/%y %I:%M %p\n%m/%d/%Y 08:00 (ET) GSW@BOS Golden State Warriors Last, First Out reason\nBoston Celtics NOT YET SUBMITTED')
        games={'GSW@BOS':('1',('GS','Golden State Warriors'),('BOS','Boston Celtics'))}
        self.assertEqual(parse(body,stamp,'fixture',games)[0]['player'],'First Last')


if __name__=='__main__':
    unittest.main()
