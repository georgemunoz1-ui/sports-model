import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from hashlib import sha256

from . import quote_intake as q


def save(path, obj):
    body = json.dumps(obj).encode()
    path.write_bytes(body)
    return sha256(body).hexdigest()


class IntakeTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.plan = self.base/"plan.json"
        self.actual = self.base/"start.json"
        self.folder = self.base/"capture"
        event = dict(event_id="NBA:17",home="H",away="A",sport="NBA",scheduled_start="2026-12-22T20:00Z")
        self.p = dict(event,provider_event_id="p",bookmaker="test",market="h2h",side="AWAY",
                      rule_id="r",model_id="m",forecast_sha256="f"*64,terms_sha256="e"*64,
                      settlement="FULL_GAME_INCLUDING_OVERTIME",frozen_at="2026-12-22T18:00Z",
                      cutoff="2026-12-22T19:00Z",max_age_seconds=90)
        self.pin = save(self.plan, self.p)
        self.a = dict(event,actual_start="2026-12-22T20:03Z",retrieved_at="2026-12-22T21:00Z",
                      source_sha256="a"*64,basis="OFFICIAL_ACTUAL_START")
        self.start_pin = save(self.actual,self.a)

    def capture(self, marker="market", age="18:59", cost=1, extra=False):
        when = "2026-12-22T"+age+"Z"
        outcomes = [dict(name="H",price=-120),dict(name="A",price=105)]
        if extra:
            outcomes.append(dict(name="Other",price=105))
        market = dict(key="h2h",outcomes=outcomes)
        if marker == "market":
            market.update(last_update=when)
        payload = [dict(id="p",sport_key="basketball_nba",home_team="H",away_team="A",
                        commence_time=self.p["scheduled_start"],
                        bookmakers=[dict(key="test",last_update=when,markets=[market])])]
        t = q.source.instant("2026-12-22T18:59:30Z")
        quota = {"x-requests-last":cost,"x-requests-used":5,"x-requests-remaining":0}
        with patch.dict(os.environ,THE_ODDS_API_KEY="fixture-secret"):
            q.source.capture("NBA","h2h",self.folder,free_plan_confirmed=True,clock=lambda:t,
                             fetch=lambda *_:(200,quota,json.dumps(payload).encode()))
        self.receipt_pin = sha256((self.folder/"receipt.json").read_bytes()).hexdigest()

    def read(self):
        return q.readback(self.plan,self.pin,self.folder,self.receipt_pin,self.actual,self.start_pin)

    def test_authority_blocks_call(self):
        with patch.object(q.source,"capture") as fetch, self.assertRaises(ValueError):
            q.acquire(self.plan,self.pin,self.folder)
        fetch.assert_not_called()

    def test_pair_and_clock(self):
        self.capture()
        out = self.read()
        self.assertEqual(out["status"],"PRESTART_PROXY",out)
        self.assertEqual(out["pair"][0]["side"],"A")
        self.assertFalse(out["certified_calibration_eligible"])
        self.assertIsNone(out["clv"])
        self.start_pin = save(self.actual,dict(self.a,actual_start=self.p["cutoff"]))
        self.assertEqual(self.read()["reason"],"ACTUAL_START_NOT_VERIFIED")
        (self.folder/"response.bin").write_bytes(b"changed")
        self.assertEqual(self.read()["reason"],"PIN_MISMATCH")

    def test_invalid_pairs(self):
        for i,(kw,reason) in enumerate([({"marker":"book"},"BOOK_CLOCK_ONLY"),
                                         ({"age":"18:57"},"STALE"),({"extra":True},"NOT_TWO_WAY"),
                                         ({"cost":2},"INVALID_QUOTA")]):
            with self.subTest(reason):
                self.folder = self.base/str(i)
                self.capture(**kw)
                self.assertEqual(self.read()["reason"],reason)
