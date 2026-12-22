from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch
from .lab_bridge import LAB, POOL, law, pool
from .freeze import compare
from .grade import describe
from .hosted import eligible
from .models import TRACKS


class Lab(TestCase):
    def test_exact_cells(self):
        history={str(i):('1','2',i%6+1,i%4,False,'earlier') for i in range(40)}
        for league in TRACKS:
            row=dict(league=league,hid='1',aid='2',neutral=True)
            pairs,trace=law(history,row,'2026-12-20T00:00Z','2026-12-20T01:00Z')
            self.assertTrue(trace['neutral_average'])
            row['laws']={LAB:pairs,'incumbent':pairs}
            if league=='NFL':
                row['qb']=dict(ml_home=.6)
            c=compare(row,dict(home_line=-2.5,total=5,home_ml=-110,away_ml=105))
            for key in ('ML','OU','ATS'):
                self.assertAlmostEqual(sum(c[key]['arms'][POOL]['p']),1)
                self.assertIn(LAB,c[key]['arms'])
            if league=='MLS':
                self.assertEqual(len(c['ML']['arms'][POOL]['p']),3)
            del row['laws']['incumbent']
            self.assertNotIn(POOL,compare(row,dict(home_line=-1))['ATS']['arms'])

    def test_pool_preserves_push_and_matching(self):
        arm=pool(dict(push=.2,p=[.2,.8]),dict(push=0.,p=[.7,.3]))
        self.assertAlmostEqual(arm['push'],.13)
        self.assertAlmostEqual(arm['p'][0],(.65*.8*.2+.35*.7)/.87)
        rows=[({LAB:[.2,.8], 'market':[.4,.6]},1)]
        self.assertEqual(describe(rows)['comparisons'][LAB+'+incumbent+market']['graded'],0)
        self.assertEqual(describe(rows)['comparisons']['market+'+LAB]['graded'],1)

    def test_parent(self):
        repo=dict(full_name='a/b')
        w=dict(path='.github/workflows/daily-card.yml', head_branch='main', status='completed',
               event='schedule',head_repository=repo,repository=repo,created_at='2026-12-22T14:00:00Z')
        with patch.dict('os.environ',GITHUB_REPOSITORY='a/b'):
            self.assertTrue(eligible(w,'2026-12-22'))
            for bad in [dict(head_branch='other'),dict(event='pull_request'),
                        dict(head_repository={'full_name':'x/y'}),dict(status='queued')]:
                self.assertFalse(eligible(dict(w,**bad),'2026-12-22'))
