"""No models or live data. Exercise persisted synthetic decisions only."""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import event_ledger as ledger
from .quarantine import decompose_quarantine_gap


def fixture():
    row = dict(league="NFL", event_id="synthetic-1", model_id="fixture",
               market_type="ML", settlement_id="FULL_GAME_OT_REGULAR",
               side="away", line=None, snapshot_hash=sha256(b"fixture").hexdigest(),
               model_prob=.6, fair_prob=.48, outcome=1)
    return row, decompose_quarantine_gap(1., 13., -1., .6, .48)


class EventLedger(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)/"rows.jsonl"
        self.row, self.bridge = fixture()
        self.record = ledger.make_record(self.row, self.bridge)

    def test_persisted_quarantine(self):
        result = ledger.write_ledger(self.path, [self.record])
        self.assertEqual(result["identified_quarantine"], 1)
        [r] = ledger.read_ledger(self.path, result["sha256"])
        self.assertEqual(len(ledger.FIELDS), 17)
        self.assertTrue(set(ledger.FIELDS) <= r.keys())
        self.assertEqual(r["disposition"], "QUARANTINE_12PP")
        self.assertAlmostEqual(r["model_brier"], .16)
        self.assertAlmostEqual(r["market_brier"], .2704)
        self.assertAlmostEqual(r["mu_component_pp"]+r["sigma_component_pp"]+r["shape_pp"], 12)
        for k,v in ledger.ALIASES.items():
            self.assertEqual(r[k], self.bridge[v])
        with self.assertRaises(FileExistsError):
            ledger.write_ledger(self.path, [self.record])
        self.path.write_bytes(self.path.read_bytes()+b"\n")
        with self.assertRaisesRegex(ValueError, "LEDGER_DIGEST"):
            ledger.read_ledger(self.path, result["sha256"])

    def test_same_side(self):
        r = ledger.make_record(dict(self.row,side="home",model_prob=.4,fair_prob=.52,
                                    outcome=0), self.bridge)
        self.assertAlmostEqual(r["mu_component_pp"]+r["sigma_component_pp"]+r["shape_pp"], -12)
        ledger.write_ledger(self.path,[r])
        self.assertEqual(ledger.make_record(dict(self.row, model_prob=.59999999))["gap_band"],
                         "LT_12PP")

    def test_fixture_hold_and_selection(self):
        a = dict(self.row, model_prob=.51, disposition="FIT_QUARANTINE", selection_id="a"*64)
        held = ledger.make_record(a)
        result = ledger.write_ledger(self.path,[held])
        [r] = ledger.read_ledger(self.path,result["sha256"])
        self.assertEqual((r["selection_disposition"],r["selection_id"],r["gap_band"]),
                         ("FIT_QUARANTINE","a"*64,"LT_12PP"))
        self.assertEqual(result["quarantine"], 0)
        with self.assertRaisesRegex(ValueError,"UNBOUND_SELECTION"):
            ledger.make_record(dict(self.row, disposition="SELECT"))

    def test_bad_rows_even_if_rehashed(self):
        for key in ("model_brier", "market_brier", "mu_component_pp", "sigma_component_pp",
                    "shape_pp", "sigma_ratio", "mu_mkt_proxy", "sigma_mkt_proxy", "disposition"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                data = ledger._encode(dict(self.record,**{key:123}))+b"\n"
                self.path.write_bytes(data)
                ledger.read_ledger(self.path, sha256(data).hexdigest())
        for change in (dict(snapshot_hash="b"*64), dict(event_id="other")):
            with self.assertRaisesRegex(ValueError,"DUPLICATE"):
                ledger.write_ledger(self.path,[self.record, dict(self.record,**change)])
        with self.assertRaisesRegex(ValueError,"BRIDGE_MISMATCH"):
            ledger.make_record(self.row,dict(self.bridge,shape_pp=100))

    def test_missing_scale(self):
        bridge = decompose_quarantine_gap(1., 13., 0., .6, .48)
        r = ledger.make_record(self.row, bridge)
        self.assertEqual(r["scale_status"], "UNIDENTIFIED_MARKET_SCALE")
        self.assertIsNone(r["sigma_ratio"])
        self.assertEqual(ledger.write_ledger(self.path,[r])["identified"],0)
        self.assertEqual(ledger.make_record(self.row)["scale_status"],"MISSING_NATIVE_BRIDGE")
        for m, side, line in (("ATS","away",1),("TOTAL","over",45)):
            row = dict(self.row, market_type=m, side=side,line=line)
            unsupported = ledger.make_record(row)
            self.assertEqual(unsupported["scale_status"], "UNSUPPORTED_METHOD")
            self.assertTrue(all(unsupported[k] is None for k in ledger.COMPONENTS))
            with self.assertRaisesRegex(ValueError, "WRONG_BRIDGE_SCOPE"):
                ledger.make_record(row, self.bridge)

    @patch.dict("os.environ", GITHUB_ACTIONS="false")
    def test_hosted_only(self):
        with self.assertRaises(RuntimeError):
            ledger.export_history(self.path)
