"""Synthetic checks only. No model selection on measured outcomes."""
import unittest
from math import fsum
if __package__:
    from .team import forecast
else:
    from team import forecast


def fixture():
    teams = "ABCDE"
    rows = []
    for i in range(3):
        for j, h in enumerate(teams):
            for k, a in enumerate(teams):
                if j == k:
                    continue
                rows.append(dict(event_id=len(rows), home=h, away=a,
                                 home_score=9-j+k+i, away_score=10-k+j-i,
                                 completed_at="2026-01-01T00:00:00Z"))
    rows.append(dict(rows[0], event_id="tie", home_score=11, away_score=11))
    return rows


class TeamTests(unittest.TestCase):
    def run_model(self, rows, h="A", a="E", league="NFL"):
        return forecast(league, h, a, rows, "2026-01-03T00:00:00+00:00")

    def test_mass_and_full_support(self):
        for league in ("NFL", "CFB-FBS", "CFB-FCS", "NBA", "NHL", "CBB", "WNBA", "MLB", "MLS"):
            rows = fixture()
            result = self.run_model(rows, league=league)
            self.assertEqual(result["n"], len(rows))
            pairs = result["pairs"]
            self.assertAlmostEqual(fsum(w for _, _, w in pairs), 1.)
            self.assertTrue(all(w > 0 for _, _, w in pairs))
            self.assertEqual({(x, y) for x, y, _ in pairs},
                             {(r["home_score"], r["away_score"]) for r in rows})
            self.assertTrue(any(x == y for x, y, _ in pairs))

    def test_team_effects(self):
        strong = self.run_model(fixture())
        weak = self.run_model(fixture(), "E", "A")
        self.assertGreater(strong["attack"][0], strong["attack"][1])
        self.assertLess(strong["allowed"][0], strong["allowed"][1])
        win = lambda d: fsum(w for x, y, w in d["pairs"] if x > y)
        self.assertGreater(win(strong), win(weak))

    def test_strict_cutoff_and_ignored_inputs(self):
        rows = fixture()
        future = [dict(completed_at=t) for t in ("2026-01-02T16:00:00-08:00",
                                                "2026-01-04T00:00:00Z")]
        changed = [dict(row, market=.88, p=.013, winner="B") for row in reversed(rows)]
        self.assertEqual(self.run_model(rows), self.run_model(changed + future))

    def test_fails_closed(self):
        rows = fixture()
        for bad in (dict(league="NHL"), dict(completed_at="2026-01-01"),
                    dict(home_score=-1), dict(away_score=1.5), dict(home="B"),
                    dict(event_id=1)):
            with self.assertRaises(ValueError):
                self.run_model([dict(rows[0], **bad)] + rows[1:])
        with self.assertRaises(ValueError):
            self.run_model(rows[:23])
        with self.assertRaises(ValueError):
            self.run_model(rows, "X")
        with self.assertRaises(ValueError):
            self.run_model([dict(r, home_score=1, away_score=2) for r in rows])


if __name__ == "__main__":
    unittest.main()
