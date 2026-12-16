"""Synthetic contract tests only. Run from this directory."""
import unittest

if __package__:
    from . import football as f
else:
    import football as f


class FootballAudit(unittest.TestCase):
    def scope(self, **changes):
        args = dict(league="CFB", phase="REG", week=1, fbs_pair=True,
                    scope="FBS_VS_FBS_WEEK1", neutral=True,
                    settlement="FULL_GAME_OT_REGULAR")
        return f.scope_issues(**{**args, **changes})

    def test_week(self):
        self.assertEqual(self.scope(), [])
        self.assertTrue(self.scope(week=2))
        self.assertTrue(self.scope(week=True))
        self.assertTrue(self.scope(fbs_pair=False))
        self.assertTrue(self.scope(neutral=None))
        self.assertTrue(self.scope(phase="UNKNOWN"))

    def test_postseason_week_restart(self):
        self.assertEqual(self.scope(phase="POST"), ["NO_SEPARATE_POSTSEASON_VALIDATION",
                         "REGULAR_SCOPE_CONFLICT", "SETTLEMENT_CONFLICT"])
        self.assertEqual(self.scope(league="NFL", phase="POST", scope="NFL_POSTSEASON",
                                    settlement="FULL_GAME_OT_POSTSEASON"),
                         ["NO_SEPARATE_POSTSEASON_VALIDATION"])

    def test_counts(self):
        cohort = f.profile([("a", 3, 0), ("b", 0, 3), ("c", 30, 3), ("d", 6, 6)],
                           league="NFL", phase="REG")
        self.assertEqual(cohort["absolute"][3], 2)
        self.assertEqual(cohort["signed"][-3], 1)
        self.assertEqual((cohort["ties"], cohort["abs_over_21"]), (1, 1))

    def test_reject_finals(self):
        for league, phase in [("NFL", "POST"), ("CFB", "REG"), ("CFB", "POST")]:
            with self.assertRaises(ValueError):
                f.profile([("x", 3, 3)], league=league, phase=phase)
        for rows in ([], [("a", 1, 0), ("a", 3, 6)], [("b", True, 0)], [("c", 1, -1)]):
            with self.assertRaises(ValueError):
                f.profile(rows, league="NFL", phase="REG")

    def check(self, pairs, **changes):
        args = dict(league="NFL", phase="REG", source_product="final_margin", reference_mean=0)
        return f.audit_lattice(pairs, **{**args, **changes})

    def test_drift(self):
        self.assertTrue(self.check([(-3, .5), (3, .5)])["preserves_mean"])
        self.assertFalse(self.check([(-3, .25), (3, .75)])["preserves_mean"])
        self.assertEqual(self.check([(0, 1)])["tie_mass"], 1)

    def test_mass(self):
        for pairs in ([(3, .8)], [(3, .5), (3, .5)], [(3.2, 1)], [(0, float("nan"))],
                      [(3, 1.1), (-3, -.1)], [(True, 1)]):
            with self.assertRaises(ValueError):
                self.check(pairs)
        for kw in [dict(source_product="winner"), dict(phase="POST"), dict(league="CFB")]:
            with self.assertRaises(ValueError):
                self.check([(0, 1)], **kw)

    def test_grid_orientation(self):
        cohort = f.profile([("a", 13, 10)], league="NFL", phase="REG")
        rows = [dict(home_handicap=h, events=1, observed_push_rate=int(h == -3),
                     predicted_push_rate=.1) for h in (0, 3, -3, 7, -7, 10, -10, 14, -14)]
        self.assertIsNone(f.compare_grid(cohort, rows)["absolute"][6])
        rows[1]["observed_push_rate"] = 1
        with self.assertRaises(ValueError):
            f.compare_grid(cohort, rows)

    def test_pin(self):
        with self.assertRaises(ValueError):
            f._checked(".", __file__, "0" * 64)


if __name__ == "__main__":
    unittest.main()
