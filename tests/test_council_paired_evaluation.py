"""Synthetic rows test diagnostics only, without running a model or grader."""
from copy import deepcopy
import json
import math
import sys
import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.council_paired_evaluation import digest, evaluate, main


def fixture(day=15, league="NBA"):
    def stamp(hour):
        return f"2026-12-{day}T{hour}:00:00Z"

    game = dict(league=league, event_id=f"test-{day}", start_utc=stamp(18),
                away="Visitor", home="Host")
    baseline = dict(source_id="base.v1", cutoff_utc=stamp(15), issued_utc=stamp(16),
                    p=[.7, 0, .3], scores=[95, 101])
    candidate = dict(source_id="review.v2", cutoff_utc=stamp(15), issued_utc=stamp(17),
                     p=[.4, 0, .6], scores=[103, 100])
    ml = dict(line=None, flagged=True, agreement="split", control=baseline, council=candidate)
    pregame = dict(game, products={"ML": ml})
    result = dict(game, status="FINAL", final_utc=stamp(21), scores=[105, 100],
                  settlements={"ML": {"line": None, "result": "L"}})
    return pregame, result


class TestPaired(unittest.TestCase):
    def test_paired_performance_and_signed_scores(self):
        g, f = fixture()
        original = deepcopy(g)
        report = evaluate([g], [f], digest([g]))
        self.assertEqual(original, g)
        self.assertTrue(report["input_digest_matched"])
        self.assertFalse(report["weights_changed"])
        self.assertFalse(report["registered"])
        self.assertEqual(report["wagering"], "OFF")
        nba = report["leagues"]["NBA"]
        self.assertEqual(nba["TOTAL"]["scheduled"], 1)
        self.assertEqual(nba["TOTAL"]["paired_settled"], 0)
        paired = nba["ML"]["paired"]
        self.assertEqual(paired["council_minus_control"]["accuracy"], 1)
        self.assertAlmostEqual(paired["control"]["brier_wpl_sum"], .98)
        self.assertAlmostEqual(paired["council"]["log_loss"], -math.log(.6))
        self.assertEqual(paired["control"]["home_or_over_reliability"][0]["observed"], 0)
        errors = paired["control"]["actual_minus_projected"]
        self.assertEqual([errors[k]["bias"] for k in ("away", "home", "total", "margin")],
                         [10, -1, 9, -11])
        self.assertEqual(errors["margin"]["mae"], 11)
        self.assertEqual(errors["margin"]["rmse"], 11)
        self.assertAlmostEqual(paired["control"]["binary_brier"], .49)
        self.assertEqual(paired["council_minus_control"]["margin_mae"], -9)
        self.assertEqual(nba["ML"]["screening"]["overall"]["recall"], 1)
        self.assertEqual(nba["ML"]["screening"]["overall"]["retention"], 0)

    def test_slate_split_and_no_selection_bias_on_holds(self):
        p, f = zip(*(fixture(day) for day in range(15, 19)))
        p[1]["products"]["ML"].update(agreement="same", flagged=False)
        p[2]["products"]["ML"].pop("council")
        gs, fs = fixture(15, "NHL")
        report = evaluate([*p, gs], [*f[:3], fs])["leagues"]
        self.assertEqual(report["NHL"]["ML"]["scheduled"], 1)
        ml = report["NBA"]["ML"]
        self.assertEqual(ml["scheduled"], 4)
        self.assertEqual(ml["available"], {"control": 4, "council": 3})
        self.assertEqual(ml["finals"], 3)
        self.assertEqual(ml["both_frozen"], 3)
        self.assertEqual(ml["paired_settled"], 2)
        self.assertEqual(list(ml["paired_by_slate_pt"]), ["2026-12-15", "2026-12-16"])
        self.assertEqual(ml["agreement"]["same"]["paired"]["control"]["n"], 1)
        flags = ml["flagged"]["true"]
        self.assertEqual(flags["control_including_abstentions"]["errors"], 2)
        self.assertEqual(flags["paired"]["control"]["n"], 1)

    def test_equal_slate_sensitivity_separates_cluster_and_game_means(self):
        p, f = fixture()
        other, final = fixture(16)
        final.update(scores=[90, 112], settlements={"ML": dict(line=None, result="W")})
        report = evaluate([p, dict(p, event_id="second"), other],
                          [f, dict(f, event_id="second"), final])
        ml = report["leagues"]["NBA"]["ML"]
        self.assertAlmostEqual(ml["paired"]["council_minus_control"]["accuracy"], 1 / 3)
        sensitivity = ml["equal_slate_sensitivity"]["accuracy"]
        self.assertEqual(sensitivity["slates"], 2)
        self.assertEqual(sensitivity["mean_delta"], 0)
        self.assertAlmostEqual(sensitivity["se_if_slates_independent"], 1)

    def test_no_reconstructed_settlements_or_missing_probabilities(self):
        g, f = fixture()
        f["settlements"] = {}
        ml = evaluate([g], [f])["leagues"]["NBA"]["ML"]
        self.assertEqual(ml["paired_settled"], 0)
        self.assertIsNone(ml["paired"]["control"]["accuracy"])
        del g["products"]["ML"]["control"]["p"]
        with self.assertRaises(ValueError):
            evaluate([g], [])

    def test_push_neutral_and_zero_mass(self):
        g, f = fixture()
        g["products"]["ATS"] = deepcopy(g["products"]["ML"])
        ats = g["products"]["ATS"]
        ats["line"] = 5
        ats["control"]["p"] = [.6, .1, .3]
        f["settlements"]["ATS"] = dict(line=5, result="P")
        g["products"]["TOTAL"] = deepcopy(g["products"]["ML"])
        tot = g["products"]["TOTAL"]
        tot["line"] = 206.5
        tot["control"]["p"] = [.5, 0, .5]
        f["settlements"]["TOTAL"] = dict(line=206.5, result="L")
        group = evaluate([g], [f])["leagues"]["NBA"]
        self.assertEqual(group["ATS"]["paired_pushes"], 1)
        self.assertEqual(group["ATS"]["paired"]["control"]["calls"], 0)
        self.assertEqual(group["ATS"]["paired"]["council"]["log_loss"], "infinite")
        self.assertEqual(group["TOTAL"]["paired"]["council"]["calls"], 0)
        self.assertEqual(group["TOTAL"]["paired"]["control"]["n"], 1)
        ats["line"] = f["settlements"]["ATS"]["line"] = 5.5
        f["settlements"]["ATS"]["result"] = "W"
        with self.assertRaisesRegex(ValueError, "half line"):
            evaluate([g], [f])

    def test_identity_and_no_in_place_updates(self):
        g, f = fixture()
        for bad in (dict(f, home="different"), dict(f, event_id="unknown"),
                    dict(f, final_utc=g["start_utc"]), dict(f, status="POSTPONED"),
                    dict(f, scores=[0, True]), dict(f, scores=[95, 100])):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                evaluate([g], [bad])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            evaluate([g, g], [])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            evaluate([g], [f, f])
        g["products"]["ML"]["council"]["p"] = [.9, 0, .1]
        with self.assertRaisesRegex(ValueError, "digest"):
            evaluate([g], [f], digest([fixture()[0]]))

    def test_mismatched_lines_procedure_and_clocks(self):
        g, f = fixture()
        g["products"]["TOTAL"] = dict(g["products"]["ML"], line=217.5)
        f["settlements"]["TOTAL"] = dict(line=216.5, result="L")
        with self.assertRaisesRegex(ValueError, "line mismatch"):
            evaluate([g], [f])
        g2, f2 = fixture(16)
        g2["products"]["ML"]["council"]["source_id"] = "refit"
        with self.assertRaisesRegex(ValueError, "version drift"):
            evaluate([g, g2], [])
        for change in (dict(issued_utc=g["start_utc"]),
                       dict(issued_utc="2026-12-15T12:00:00"),
                       dict(cutoff_utc="2026-12-15T16:30:00Z"),
                       dict(p=[.2, .2, .2]), dict(p=[True, 0, 0]),
                       dict(weights=[.5, .5]), dict(line=8.5), dict(source_id="base.v1")):
            copy = deepcopy(g2)
            copy["products"]["ML"]["council"].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                evaluate([copy], [f2])

    def test_cli_refuses_to_replace_report(self):
        g, f = fixture()
        with TemporaryDirectory() as td:
            pre, results, out = [Path(td, k) for k in ("pre", "results", "report")]
            pre.write_text(json.dumps([g]))
            results.write_text(json.dumps([f]))
            with patch.object(sys, "argv", ["evaluate", str(pre), str(results),
                                            "--output", str(out)]):
                main()
                self.assertEqual(json.loads(out.read_text())["pregame_sha256"], digest([g]))
                with self.assertRaises(FileExistsError):
                    main()
