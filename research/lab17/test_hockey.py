import datetime as dt
import os
import unittest
import numpy as np

if __package__:
    from . import hockey
else:
    import hockey


class TestHockey(unittest.TestCase):
    def test_ordered_score(self):
        r=hockey.metrics(np.array([-1,2]),np.array([.5,.5]),2,"margin")
        self.assertAlmostEqual(r["crps"],.75)
        self.assertAlmostEqual(r["win_brier"],.5)
        self.assertAlmostEqual(r["one_observed"],0)

    def test_goalie_projections_rejected(self):
        with self.assertRaises(ValueError):
            hockey.pregame(0,6,1,dt.datetime.now(dt.timezone.utc),
                            dict(confirmed=False),dict(confirmed=False))

    @unittest.skipUnless(os.environ.get("GITHUB_ACTIONS")=="true","hosted only")
    def test_full_settlement(self):
        margin,total,ot,so=hockey.simulate(0.,6.,12,.1,.2)
        self.assertTrue(np.all(margin!=0))
        self.assertTrue(np.all(total>=abs(margin)))
        self.assertTrue(np.all((margin+total)%2==0))
        self.assertTrue(0<so<ot<1)
