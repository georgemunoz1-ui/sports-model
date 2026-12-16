"""Deterministic, fabricated schedules and integer math only."""
import unittest
from dataclasses import replace
from fractions import Fraction as Q

from nba import TeamHistory, candidate, history_changes

FIXTURE = dict(home="A", away="B", slate="2030-01-21",
               tip="2030-01-22T02:00Z", cutoff="2030-01-21T16:00Z")
RATIOS = dict(margin_ratio=Q(1, 2), low_ratio=Q(1, 2))
SOURCE = ((2, 0), (2, 0), (1, 4))


def team(key):
    rows = tuple((f"2030-01-{day:02d}T18:00Z", f"{key}{day}") for day in range(1, 17))
    return TeamHistory(key, "2030-01-21T15:00Z", rows, rows[-15:])


A, B = team("A"), team("B")


def build(pairs=SOURCE, histories=(A, B), **ratios):
    return candidate(pairs, histories, **FIXTURE, **(RATIOS | ratios))


class HistoryTests(unittest.TestCase):
    def test_previous_pacific_evening_is_in_all_windows_for_both_teams(self):
        # The previous evening Pacific and today's target slate share a UTC date.
        late = (("2030-01-21T01:00Z", "shared"),)
        histories = tuple(replace(t, finals=t.finals+late) for t in (A, B))
        self.assertEqual(history_changes(histories, **FIXTURE),
                         {"A": (5, 10, 15), "B": (5, 10, 15)})
        with self.assertRaisesRegex(ValueError, "HOLD"):
            build(histories=histories)

    def test_changed_15_only_still_blocks_all_products(self):
        stale = replace(A, retained=A.finals[:1]+A.retained[1:])
        self.assertEqual(history_changes((stale, B), **FIXTURE), {"A": (15,)})
        with self.assertRaisesRegex(ValueError, "HOLD"):
            build(histories=(stale, B))

    def test_same_day_excluded_and_offset_equivalence(self):
        rows = A.finals + (("2030-01-21T08:00Z", "same"),)
        same = replace(A, finals=rows[::-1],
                       retained=A.retained[:-1]+(("2030-01-16T10:00-08:00", "A16"),))
        self.assertEqual(history_changes((same, B), **FIXTURE), {})

    def test_summer_pacific_boundary(self):
        times = (("2030-06-21T06:59Z", "prior"), ("2030-06-21T07:00Z", "today"))
        day = {k: v.replace("01-2", "06-2") for k, v in FIXTURE.items()}
        summer = tuple(replace(t, captured="2030-06-21T15:00Z", finals=t.finals+times,
                               retained=t.retained[1:]+times[:1]) for t in (A, B))
        self.assertEqual(history_changes(summer, **day), {})

    def test_fail_closed(self):
        for bad in [replace(A, team_id="X"), replace(A, captured="2030-01-21T17:00Z"),
                    replace(A, captured="2030-01-21T15:00"), replace(A, finals=A.finals[:4]),
                    replace(A, finals=A.finals+A.finals[:1]), replace(A, retained=A.retained[::-1]),
                    replace(A, finals=A.finals+(("2030-01-21T16:00Z", "future"),))]:
            with self.subTest(item=bad), self.assertRaises(ValueError):
                build(histories=(bad, B))

    def test_slate_and_cutoff(self):
        for edit in [dict(slate="2030-01-22"), dict(cutoff=FIXTURE["tip"])]:
            with self.assertRaises(ValueError):
                history_changes((A, B), **(FIXTURE | edit))


class JointLawTests(unittest.TestCase):
    def test_exact_single_atom_and_normalization(self):
        # For (2, 0) and both ratios 1/2, Z_margin = 11/4, Z_low = 2.
        law = build([(2, 0)])
        self.assertEqual(law.score_mass(2, 0), Q(2, 11))
        self.assertEqual(law.home_win, Q(10, 11))
        self.assertEqual(law.mean_margin, Q(24, 11))
        self.assertEqual(law.mean_total, Q(50, 11))
        # Partition an infinite grid exactly into a finite rectangle and tails.
        inside = sum(law.score_mass(k+max(m, 0), k+max(-m, 0))
                     for k in range(6) for m in range(-8, 9))
        outside_margin = (Q(1, 2)**7 + Q(1, 2)**11) * 2 / Q(11, 4)
        self.assertEqual(inside, (1-outside_margin)*(1-Q(1, 2)**6))

    def test_sparse_pair_repetitions_and_one_point_gaps(self):
        pairs = [(60+i, 58+i) if i%2 else (58+i, 60+i) for i in range(29)]
        pairs = (pairs*7)[:180]
        self.assertEqual(len(set(pairs)), 29)
        self.assertTrue(all(abs(h-a) == 2 for h, a in pairs))
        law = build(pairs)
        self.assertGreater(law.margin(1).equal, 0)
        self.assertGreater(law.margin(-1).equal, 0)
        self.assertEqual(law.home_win - law.margin(Q(3, 2)).greater, law.margin(1).equal)
        self.assertEqual(law.margin(Q(-3, 2)).greater - law.home_win, law.margin(-1).equal)

    def test_no_ties_and_unbounded_legal_pairs(self):
        law = build([(8, 2)])
        for h, a in [(-1, 3), (3, -1), (0, 0), (21, 21)]:
            self.assertEqual(law.score_mass(h, a), 0)
        for h, a in [(0, 1), (1, 0), (51, 50), (1203, 1204)]:
            self.assertGreater(law.score_mass(h, a), 0)
        self.assertEqual(law.margin(0).equal, 0)

    def test_total_lattice_by_independent_pair_sum(self):
        law = build(low_ratio=Q(1, 3))
        lower = 0
        for n in range(16):
            mass = sum(law.score_mass(k, n-k) for k in range(n+1))
            self.assertEqual(law.total(n), (lower, mass, 1-lower-mass))
            lower += mass
            self.assertEqual(law.total(n+Q(1, 2)), (lower, 0, 1-lower))

    def test_exchange_symmetry(self):
        law, swap = build(), build([(a, h) for h, a in SOURCE])
        self.assertEqual(law.home_win + swap.home_win, 1)
        self.assertEqual(law.mean_margin, -swap.mean_margin)
        self.assertEqual(law.mean_total, swap.mean_total)
        for x in [-3, Q(-3, 2), 0, 1, Q(5, 2), 4]:
            self.assertEqual(law.margin(x), swap.margin(-x)[::-1])
            self.assertEqual(law.total(x), swap.total(x))

    def test_duplicate_multiplicity_preserved(self):
        law, first, last = build(), build(SOURCE[:1]), build(SOURCE[-1:])
        self.assertEqual(law.home_win, (2*first.home_win+last.home_win)/3)
        self.assertEqual(law.score_mass(4, 2),
                         (2*first.score_mass(4, 2)+last.score_mass(4, 2))/3)

    def test_inputs_and_thresholds(self):
        for pairs in [[], [(1, 1)], [(1, -1)], [(2.0, 1)], [(True, 0)]]:
            with self.assertRaises(ValueError):
                build(pairs)
        for ratio in [Q(0), Q(1), Q(-1), 0.5, True]:
            with self.assertRaises(ValueError):
                build(margin_ratio=ratio)
        with self.assertRaises(ValueError):
            build().margin(1.5)


if __name__ == "__main__":
    unittest.main()
