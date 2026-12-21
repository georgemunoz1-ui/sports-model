"""A patched source and transport exist only during synthetic tests."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from . import paired_feed as feed
from .candidate import encode


@contextmanager
def simulated_feed(root, plan, observed, retrieved, expires_at, *, mutate=None):
    source = feed.Source("fixture.invalid","/v1/pair","Synthetic Book","b"*64,3600)
    key = ("fixture",plan["league"],plan["product"],plan["settlement"])
    keys = ("league","provider_event_id","home","away","event_start","product","settlement")
    pair = dict({k:plan[k] for k in keys},schema="operator.two_way.v1",book=source.book,
                terms_sha256=source.terms_sha256,phase="PREGAME",push_policy="REFUND",
                quote_version="synthetic-pair-1",observed=observed,expires_at=expires_at,offers=[])
    sides = ("OVER","UNDER") if plan["product"]=="total" else ("AWAY","HOME")
    for side in sides:
        line = -plan["line"] if side!=plan["side"] and plan["product"]=="margin" else plan["line"]
        pair["offers"].append(dict(side=side,line=line,status="EXECUTABLE",american_odds=-110))
    if mutate:
        mutate(pair)
    with patch.dict(feed.SOURCES,{key:source}), patch.object(feed,"_utc",return_value=retrieved), \
            patch.object(feed,"_request",return_value=encode(pair)):
        yield "fixture"


OBS = "2026-12-21T17:59:00Z"
GOT = "2026-12-21T17:59:01Z"
NOW = "2026-12-21T17:59:02Z"
END = "2026-12-21T18:00:00Z"


class PairTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.p = dict(league="NFL",event_id="a",model_id="model.v1",model_version="v1",
                      forecast_sha256="a"*64,provider_event_id="b",home="H",away="A",
                      event_start="2026-12-21T19:30:00Z",product="margin",side="AWAY",line=-3,
                      settlement="FULL_GAME_OT_REGULAR",frozen_at="2026-12-21T17:58:00Z",
                      cutoff="2026-12-21T18:01:00Z",source_id="fixture")
        self.args = self.root,self.p,sha256(encode(self.p)).hexdigest(),"fixture"

    def test_no_implicit_or_aggregator_trust(self):
        with patch.object(feed,"_request") as transport:
            with self.assertRaisesRegex(ValueError,"NO_REVIEWED_EXECUTABLE_SOURCE"):
                feed.acquire(*self.args)
            transport.assert_not_called()

    def test_replay_and_tampering(self):
        with simulated_feed(self.root,self.p,OBS,GOT,END):
            pin = feed.acquire(*self.args)
            quote = feed.readback(*self.args,pin,NOW)
            self.assertEqual((quote["line"],quote["opposite_american_odds"]),(-3,-110))
            self.assertTrue(quote["executable"])
            with self.assertRaises(FileExistsError):
                feed.acquire(*self.args)
            for clock in (OBS,END,self.p["event_start"]):
                with self.assertRaisesRegex(ValueError,"OFFER_CLOCK"):
                    feed.readback(*self.args,pin,clock)
            with self.assertRaisesRegex(ValueError,"RECEIPT_PIN"):
                feed.readback(*self.args,"f"*64,NOW)
            (self.root/"paired_feed"/self.args[2]/"response.bin").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError,"RAW_PIN"):
                feed.readback(*self.args,pin,NOW)

    def test_bad_offers_fail_closed(self):
        for change in (
            lambda p:p.update(provider_event_id="wrong"),lambda p:p.update(book="different"),
            lambda p:p.update(terms_sha256="c"*64),lambda p:p.update(phase="LIVE"),
            lambda p:p.update(observed=END),lambda p:p.update(expires_at=GOT),
            lambda p:p["offers"][0].update(american_odds=True),
            lambda p:p["offers"][1].update(status="SUSPENDED"),
            lambda p:p["offers"][1].update(book="other"),
            lambda p:p["offers"][1].update(line=-3),
            lambda p:p["offers"].append(dict(p["offers"][0],side="DRAW")),
            lambda p:p["offers"].pop(),lambda p:p.pop("expires_at"),
        ):
            with TemporaryDirectory() as root, simulated_feed(root,self.p,OBS,GOT,END,mutate=change):
                with self.assertRaises(ValueError):
                    feed.acquire(root,*self.args[1:])
                self.assertTrue((Path(root)/"paired_feed"/self.args[2]/"hold.json").is_file())

    def test_transport_denies_redirect_and_quota_failure(self):
        source = feed.Source("fixture.invalid","/v1/pair","Synthetic Book","b"*64,3600)
        for status in (302,403,429):
            with patch.object(feed.http.client,"HTTPSConnection") as conn:
                conn.return_value.getresponse.return_value.status=status
                with self.assertRaisesRegex(ValueError,"HTTP_"+str(status)):
                    feed._request(source,source.path)
                self.assertEqual(conn.return_value.request.call_count,1)
                conn.return_value.close.assert_called_once()
