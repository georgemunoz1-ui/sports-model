"""Historical diagnostic only. No eligibility or promotion."""
from copy import deepcopy
import json
import os
import unittest

from .empirical import ROOT
from .exclusion_bias import _pair, report


class ExclusionTests(unittest.TestCase):
    def test_reprice_rejects_wrong_contract(self):
        q = dict(event_start="start", provider="P", product="margin", side="HOME", line=-6, american_odds=-110)
        book = dict(provider=dict(name="P"), pointSpread=dict(
            home={"close":dict(line="-6", odds="-110")}, away={"close":dict(line="+6", odds="-110")}))
        event = dict(date="start", competitions=[dict(odds=[book])])
        self.assertAlmostEqual(_pair(event, q), .5)
        for change in (dict(line=-6.5),dict(american_odds=-109),dict(event_start="other")):
            with self.assertRaises(ValueError):
                _pair(event,dict(q,**change))
        altered = deepcopy(event)
        altered["competitions"][0]["odds"][0]["pointSpread"]["away"]["close"]["line"] = "+7"
        with self.assertRaises(ValueError):
            _pair(altered,q)

    @unittest.skipUnless(os.getenv("GITHUB_ACTIONS")=="true", "Hosted archive only")
    def test_frozen_seven(self):
        data = report(ROOT/"data/grading/canonical")
        self.assertEqual((len(data["rows"]),data["events"],data["event_products"]),(7,2,4))
        self.assertEqual(data["abs_gap_ge_12pp"],5)
        self.assertEqual({r["event_id"] for r in data["rows"][:5]}, {"2026_13_DAL_SEA"})
        self.assertEqual(data["eligible"],0)
        print("EXCLUSION_BIAS",json.dumps(data,allow_nan=False),flush=True)
