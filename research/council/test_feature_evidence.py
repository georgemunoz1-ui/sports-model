"""Small synthetic receipts. No provider calls or forecast execution."""
import copy
import unittest
from collections import Counter

if __package__:
    from . import feature_evidence as f
else:
    import feature_evidence as f

ASOF = "2026-01-01T15:00:00Z"
LATE = "2026-01-01T15:00:01Z"
MODEL = "wnba.rs.ff7_logit_ridge.v1_0.shadow"
REV = "c" * 40


def example_trace(eid, proof, cutoff, products):
    return dict(schema="council.consumption.v1", event_id=eid, revision=REV,
                map_sha256=f.SHA((f.MAP / "fields.json").read_bytes()),
                model=MODEL, forecast_sha256=proof, cutoff=cutoff, state_sha256="d"*64,
                rows=[dict(group="WNBA regular season", name="efg_edge", product=p,
                           observed=cutoff, retrieved=cutoff, source_sha256="a"*64,
                           value=0, value_sha256=f.SHA(b"0"), status="derived", active=True,
                           term=0.25) for p in products])


class TestTrace(unittest.TestCase):
    def setUp(self):
        self.arm = dict(name=MODEL, proof="b"*64, products=["winner"], cutoff=ASOF, role="control")
        self.trace = example_trace("WNBA:1", self.arm["proof"], ASOF, ["winner"])

    def read(self, doc):
        return f.verify_trace(f.canonical(doc), {"event_id": "WNBA:1"}, self.arm, REV)

    def test_zero_is_observed_but_zero_influence_is_not_citable(self):
        self.assertEqual(self.read(self.trace)[0]["status"], "VERIFIED")
        self.trace["rows"][0]["term"] = 0
        self.assertEqual(self.read(self.trace)[0]["status"], "ZERO_TERM")

    def test_scope_and_receipt(self):
        for key, value in dict(revision="a"*40, event_id="WNBA:2", map_sha256="a"*64, forecast_sha256="1"*64,
                               model=f.NFL, state_sha256="", cutoff=LATE, rows=[]).items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.read(dict(self.trace, **{key: value}))
        self.trace["rows"] *= 2
        with self.assertRaises(ValueError):
            self.read(self.trace)

    def test_bad_feature_rejected(self):
        for key, value in dict(observed=LATE, retrieved=LATE, value=None, active=1, term=False,
                               status="imputed", name="qb_quality_sum", source_sha256="?",
                               group="Quarterback", product="total", value_sha256="9"*64).items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                doc = copy.deepcopy(self.trace)
                doc["rows"][0][key] = value
                self.read(doc)

    def test_name_collision_and_full_partition(self):
        fields = f.declarations()
        self.assertGreater(Counter(n for _, n in fields)["neutral_site"], 1)
        rows = [dict(group="NFL team, weather and venue", name="neutral_site",
                     product="winner_non_tie", status="VERIFIED")]
        missing, traced = f.audit([("f"*64, "NFL:1", f.NFL, rows)])
        self.assertEqual(len(missing) + len(traced), len(fields))
        self.assertIn(["Selected FBS vector", "neutral_site"], [r[:2] for r in missing])
        self.assertEqual(len(f.audit([])[0]), len(fields))

    def test_nfl_pinned_winner_term(self):
        reporter = f.SHA((f.ROOT/"models/nfl/contextual/capabilities.py").read_bytes())
        row = dict(feature="neutral_site", active_in_run=True, value_status="derived",
                   implemented=True, fitted_artifact_available=True, pregame_eligible=True,
                   source_available=True, source_fresh=True, source_age_seconds=3, raw_value=0,
                   feature_group="rest_venue", contribution_units={"home_win":"log_odds"},
                   contribution_method="exact_centered_linear_term", exclusion_reason=None,
                   contribution={"home_win": -.3}, lineage=dict(source_sha256="4"*64,
                   model_artifact_sha256="2"*64, feature_value_sha256=f.SHA(b"0")))
        doc = dict(schema="nfl.integrated_context_forecast.v1", selected_arm="qb",
                   model_id=f.NFL, cutoff_utc=ASOF, mode="research_pregame", research_only=True,
                   market_input=False, action_authority=False, model_artifact_sha256="2"*64,
                   event=dict(event_id="a", start_time_utc=LATE, home_team="X", away_team="Y"),
                   capability_report=dict(schema="nfl.capabilities.v1", reporter_sha256=reporter,
                       model_id=f.NFL, event_id="a", cutoff_utc=ASOF, rows=[row], active_matrix_features=1),
                   code_hashes={"capabilities.py":reporter}, features={"neutral_site":0,"away_west_hours":1},
                   feature_coverage={"missingness_indicators":{}}, prediction={"home_win":.45},
                   contribution_trace={"home_win":{"neutral_site":-.3}})
        fixture = dict(event_id="NFL:a", home_id="X", away_id="Y", start_utc=LATE)
        arm = dict(role="control", name=f.NFL, products=["winner_non_tie"], cutoff=ASOF, ph=.45)
        verified = f.verify_trace(f.canonical(doc), fixture, arm, REV)
        self.assertEqual({r["status"] for r in verified}, {"VERIFIED", "PRESENT_ONLY"})
        for data in (dict(arm, ph=.5), dict(arm, cutoff=LATE)):
            with self.assertRaises(ValueError):
                f.verify_trace(f.canonical(doc), fixture, data, REV)
        row["source_age_seconds"] = -2
        self.assertNotIn("VERIFIED", f.native_nfl(doc).values())
        row["contribution"]["home_win"] = .3
        with self.assertRaises(ValueError):
            f.native_nfl(doc)
