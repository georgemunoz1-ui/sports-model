"""Native proof admission, independent of operator or settlement authorization."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import native_contract as n


class NativeContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.inputs=Path(self.tmp.name)
        self.args=(self.inputs,"CBB","2026-12-21","23","1","f"*40)
        self.row=dict(event_id="CBB:1",home_team="H",away_team="A",forecast_status="FORECAST_GENERATED",
                      start_time_utc="2026-12-21T22:00Z",model_id="cbb.test.v1")
        self.q=dict(home="H",away="A",event_start=self.row["start_time_utc"],provider_event_id="OP1",
                    product="margin",side="AWAY",line=1.5,settlement="FULL_GAME_INCLUDING_OVERTIME")
        self.plan=dict(self.q,event_id="CBB:1",forecast_sha256=n._hash(self.row),league="CBB",
                       model_id="cbb.test.v1",model_version="v1",frozen_at="2026-12-21T20:00Z",
                       cutoff="2026-12-21T20:01Z",day=self.args[2],run="23",attempt="1",sha=self.args[-1])
        self.stage=dict(rows={"CBB:1":self.row},receipt=dict(verified_event_ids=["CBB:1"],
                                                             finished_at_utc="2026-12-21T19:59Z"))

    def test_stage_pin_layouts(self):
        r=self.inputs/"cbb"
        r.mkdir()
        (r/"stage_manifest.json").write_bytes(b"abc")
        pins=dict(run="23",attempt="1",sha=self.args[-1],manifest_sha256=n.sha256(b"abc").hexdigest())
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaisesRegex(ValueError,"HOSTED_NATIVE_REQUIRED"):
                n._location(*self.args,None)
            self.assertEqual(n._location(*self.args,pins),(r,"cbb"))
            named=self.inputs/"evidence-cbb-2026-12-21-23-1"
            r.rename(named)
            self.assertEqual(n._location(*self.args,pins),(named,"cbb"))
            for k in pins:
                with self.assertRaises(ValueError):
                    n._location(*self.args,dict(pins,**{k:"9"*64}))
            r.mkdir()
            with self.assertRaisesRegex(ValueError,"CENSUS"):
                n._location(*self.args,pins)

    def test_native_binding(self):
        mass=dict(win=.55,push=0,loss=.45)
        with patch.object(n,"load_verified",return_value=self.stage),\
             patch.object(n,"_score",return_value=("cbb.test.v1",mass)):
            self.assertEqual(n.verify(self.inputs,self.plan,self.q),mass)
            for change in (dict(model_version="v2"),dict(model_id="other"),dict(forecast_sha256="0"*64),
                           dict(side="HOME"),dict(line=2),dict(provider_event_id="other"),
                           dict(frozen_at="2026-12-21T19:00Z"),dict(cutoff=self.q["event_start"])):
                with self.assertRaises(ValueError):
                    n.verify(self.inputs,dict(self.plan,**change),self.q)
            self.stage["receipt"]["verified_event_ids"]=[]
            with self.assertRaisesRegex(ValueError,"NATIVE_FIXTURE"):
                n.verify(self.inputs,self.plan,self.q)

    def test_no_mass_or_contract_substitution(self):
        for p in (dict(win=.7,push=0.,loss=.3,half_loss=.2),dict(win=.7,push=.1,loss=.4),
                  dict(win=float("nan"),push=0,loss=.3),dict(win=0,push=1,loss=0)):
            with self.assertRaises(ValueError):
                n._mass(p)
        for change in (dict(side="UNDER"),dict(line=1.25),dict(product="moneyline")):
            with self.assertRaises(ValueError):
                n._check_quote(dict(self.q,**change))
