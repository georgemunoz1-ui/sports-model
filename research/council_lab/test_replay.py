import random
import tempfile
import unittest
from pathlib import Path
if __package__:
    from .planner import Planner, Route, RobustPair
    from .replay import acquire, freeze, replay, settle
else:
    from planner import Planner, Route, RobustPair
    from replay import acquire, freeze, replay, settle


def dataset():
    qb, market = [], []
    for year, week, away, home in [(2022,1,"NE","KC"),(2023,1,"NE","KC"),
                                    (2023,1,"SF","LA"),(2023,2,"LA","NE")]:
        key = f"{year}_{week:02}_{away}_{home}"
        qb.append(dict(season=year, week=week, arm='qb', game_id=key, home_margin=3,
                       total_points=43, p_home=.62, pred_margin=3, pred_total=44))
        if year == 2023:
            for k in ("moneyline","spread","total"):
                market.append(dict(game_id=key,market=k,raw_line=2.5 if k=="spread" else 44.5,
                                   away_team=away, home_team=home, away_score=20,
                                   home_score=23, side_odds=-110, opposite_odds=-110))
    return qb, market


class Tests(unittest.TestCase):
    def test_no_label_leakage(self):
        q, _ = dataset()
        original = freeze(q)[0]
        q[1].update(home_margin=-11,total_points=49)
        other = freeze(q[::-1])[0]
        for k in (1,2):
            self.assertEqual(original[q[k]['game_id']],other[q[k]['game_id']])
        self.assertNotEqual(original[q[3]['game_id']],other[q[3]['game_id']])

    def test_price_separation(self):
        q,m = dataset()
        old = replay(q, m)
        new = replay(q,[dict(r,side_odds=200) for r in m])
        for a,b in zip(old,new):
            self.assertNotEqual(a.pop("benchmark"),b.pop("benchmark"))
            self.assertEqual(a,b)

    def test_exact_line_and_away_favorite(self):
        self.assertEqual(settle(-2,[-1,0,1,2],-2),(.5,.25,.25))
        self.assertEqual(settle(-2,[-1,0,1,2],-2.5),(.75,0,.25))
        self.assertEqual(settle(42,[0,1,2,3],44.5),(.25,0,.75))

    def test_reject_conflicts(self):
        q,m = dataset()
        for bad in (m[:-1],m+[m[0]],[dict(m[0],home_score=25)]+m[1:]):
            with self.assertRaises(ValueError):
                replay(q,bad)

    def test_untrusted_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p/'nflverse.csv').write_text("fake")
            inputs, receipt = acquire(p,p)
            self.assertFalse(receipt["complete"])
            self.assertEqual(inputs,{})

    def test_hedge_asymmetry(self):
        def plan(a,b):
            return Planner([Route("a","done"),Route("b","done")],{"done"},
                           1,[(1,{"a":a,"b":b})])
        mix = RobustPair(plan(.9,.3),plan(.2,.6))
        self.assertAlmostEqual(mix.left_probability,.3)
        self.assertAlmostEqual(mix.floor,.48)
        self.assertFalse(mix.run(lambda r:True,lambda r,x:False,random.Random(12))['complete'])
        same = RobustPair(plan(.9,.3),plan(.8,.2))
        self.assertAlmostEqual(same.floor,.8)
