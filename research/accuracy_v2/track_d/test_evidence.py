import csv
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from hashlib import sha256
from pathlib import Path
import unittest

from .__main__ import report
from .evidence import Contract, Paired, align, archive_row, receipt_window, replay, surface


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[2] / "council_baseline" / "totals.csv"
        with path.open(encoding="utf-8") as stream:
            self.rows = [row for row in csv.DictReader(stream) if row["matched"] == "True"]
        self.tampa = next(r for r in self.rows if r["game"].startswith("Tampa Bay"))
        self.t = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.secs = timedelta(seconds=1)
        self.contract = Contract("1", "CBB", "ML", "HOME", None, "FULL_GAME_OT")

    def test_frozen_totals(self):
        out = report()
        self.assertEqual(out["input_sha256"],
                         "0ef24a890d195c3a2149d71ef6c218c0c77978e15678ce3182a824b46d5d7995")
        self.assertEqual(out["n"], 34)
        self.assertEqual(out["evaluation"]["status"], "BLOCKED")
        self.assertIsNone(out["evaluation"]["scores"])
        self.assertEqual(out["cbb"]["verified_consumption"], 0)
        self.assertAlmostEqual(out["gap_pp"], -3.282752587)
        self.assertAlmostEqual(out["model_brier"], .271933746)
        self.assertAlmostEqual(out["market_brier"], .248328256)
        self.assertEqual(out["qualification_credit"], 0)
        self.assertEqual(replay(self.rows), replay(reversed(self.rows)))
        self.assertRaises(ValueError, replay, self.rows + [self.rows[0]])

    def test_under_is_not_over(self):
        pair, outcome = archive_row(self.tampa)
        self.assertEqual(outcome, 0)
        self.assertAlmostEqual(pair.gap*100, -3.48631279)
        self.assertAlmostEqual(pair.q, 1-float(self.tampa["saved_no_vig"]))
        self.assertFalse(pair.qualifies)
        for patch in [dict(call="Over 6.5"), dict(call="Over 5.5"), dict(price="-110"),
                      dict(capture=self.tampa["forecast"]), dict(bridge_latest_over="NaN")]:
            self.assertRaises(ValueError, archive_row, self.tampa | patch)

    def test_orient_before_comparing(self):
        c = self.contract
        self.assertAlmostEqual(align(c, .7, replace(c, side="AWAY"), 150, -150, .4).q, .6)
        for patch in [dict(event_id="2"), dict(league="NBA"), dict(settlement_id="REG"),
                      dict(side="UNDER"), dict(line=0), dict(product="ATS",line=-2.5)]:
            self.assertRaises(ValueError, align, c, .7, replace(c,**patch), 150, -150, .4)

    def test_open_window_race(self):
        d = self.secs
        payload = b"two archived sides"
        record = dict(source=self.t, received=self.t+d, sealed=self.t+2*d, issued=self.t+3*d,
                      start=self.t+4*d, max_age_seconds=3, payload=payload,
                      expected_digest=sha256(payload).hexdigest())
        self.assertEqual(receipt_window(**record), "UNAUTHENTICATED")
        for patch in [dict(sealed=self.t+3*d), dict(sealed=self.t+4*d), dict(received=self.t-d),
                      dict(max_age_seconds=2), dict(payload=b"tampered"), dict(start=self.t+3*d)]:
            self.assertRaises(ValueError, receipt_window, **(record | patch))

    def test_inversion_is_not_automatic_alignment(self):
        key = ("book","run",self.t,self.t+self.secs,self.t+2*self.secs,"frozen")
        ml = Paired(self.contract, .6, .5)
        ats = Paired(replace(self.contract, product="ATS",line=-1.5), .6, .44)
        scores = [(85,70,6),(55,70,4)]
        def run(first=ml, second=ats, rows=scores, k=key):
            return surface(first,second,rows,ml_key=key,ats_key=k)
        result = run()
        self.assertEqual(result.label, "MIXED_RESIDUAL")
        self.assertEqual(run(second=replace(ats,q=.499)).label,"UNSTABLE")
        self.assertRaises(TypeError, replace, result, official_units=1)
        self.assertRaises(ValueError, run, k=("other", *key[1:]))
        self.assertRaises(ValueError, run, first=replace(ml,p=.5))
        self.assertRaises(ValueError, run, rows=[(85,70,-1)])
        self.assertRaises(ValueError, run, rows=[])
