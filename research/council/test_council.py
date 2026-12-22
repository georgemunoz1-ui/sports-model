"""Synthetic, temporary evidence only. No real ballots or model invocations."""
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
if __package__:
    from . import council as c
    from .test_feature_evidence import MODEL, example_trace
    from .verification import PT, NATIVE, NBA_REFERENCE, registry, DEFAULTS_SHA
else:
    import council as c
    from test_feature_evidence import MODEL, example_trace
    from verification import PT, NATIVE, NBA_REFERENCE, registry, DEFAULTS_SHA


def write(path, obj):
    path.write_bytes(c.canonical(obj))
    return c.SHA(path.read_bytes())


def seal(root):
    return write(root/"authority.json", dict(schema="council.sources.v2", files={
        p.name: c.SHA(p.read_bytes()) for p in root.iterdir() if p.name != "authority.json"}))


def bind_scores(root, forecast, binding, issues):
    """Synthetic native CBB and NBA reference exports with distinct support and draws."""
    model = forecast["model"]
    if model == NATIVE:
        path = root / "native.npy"
        draws = np.array([[4, 2]] * 60000 + [[2, 4]] * 40000, dtype="<i4")
        np.save(path, draws, allow_pickle=False)
        stream = dict(format="scores", count=len(draws), packed_pair_sha256=c.SHA(draws.tobytes()),
                      producer_revision="7efcddbba8d7b5fcc410cb6c4120be1fce44c522",
                      settlement="FULL_GAME_INCLUDING_OVERTIME",
                      ncaa_start_utc=forecast["fixture"]["start_utc"])
    elif model == NBA_REFERENCE:
        path = root / "reference.npz"
        data = np.array([[4, 5], [8, 5], [10, 5]], dtype="<i4")
        pairs = np.repeat(data, [9, 162, 9], axis=0)
        draws = np.repeat(data, [4900, 90200, 4900], axis=0)
        np.savez_compressed(path, pairs=pairs, draws=draws)
        support_hash = c.SHA(pairs.tobytes())
        key = forecast["fixture"]["event_id"].split(":")[1]
        seed = int(c.SHA((model + key + support_hash).encode())[:16], 16)
        forecast.update(analytical=dict(ph=.95, margin=2.9, total=12.9), products=list(c.SCOPE["NBA"]))
        stream = dict(format="nba_window_npz", count=len(draws), seed=seed,
                      support_count=len(pairs), support_hash=support_hash,
                      draw_hash=c.SHA(draws.tobytes()), issues=issues.copy())
    else:
        return
    digest = c.SHA(path.read_bytes())
    forecast["stream"] = dict(stream, sha256=digest)
    binding.update(draws=path.name, draws_sha256=digest)


class Fixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)/"packet"
        self.src = Path(tmp.name)/"evidence"
        self.src.mkdir()
        self.d.mkdir()
        (self.d/"ballots").mkdir()
        (self.d/"instructions.txt").write_bytes(c.INSTRUCTIONS)
        self.now = dt.datetime.now(dt.UTC)
        self.build()

    def build(self, league="WNBA", profile="wnba:winner", products=("winner",),
              analytical=None, draws=None, model=None, scope=None, start=None,
              role="control", issues=(), status="STATUS_SCHEDULED"):
        start = start or self.now + dt.timedelta(hours=1)
        issued = min(start, self.now) - dt.timedelta(minutes=2)
        self.id = league+":1"
        self.fixture = dict(event_id=self.id, home="H", away="A", home_id="h", away_id="a",
                            neutral=False, start_utc=start.isoformat(), status=status)
        default = registry().get(profile, {})
        self.name = model or default.get("default_model_id")
        scope = scope or default.get("scope")
        (self.src/"revision").write_text("c"*40)
        self.fixture["competition"] = scope
        write(self.src/"schedule.json", [self.fixture])
        stream = path = digest = None
        if draws is not None:
            path = "draws.npy"
            np.save(self.src/path, draws, allow_pickle=False)
            digest = c.SHA((self.src/path).read_bytes())
            stream = dict(format="scores" if draws.ndim == 2 else "binary",
                          sha256=digest, count=len(draws))
        self.record = dict(fixture=self.fixture.copy(), model=self.name, scope=scope,
                           products=list(products), issued=issued.isoformat(), cutoff=issued.isoformat(),
                           market_input=False, action_authority=False, stream=stream,
                           analytical={"ph": 0.6} if analytical is None else analytical)
        (self.src/"source.trace").unlink(missing_ok=True)
        self.with_trace = self.name == MODEL
        self.binding = dict(model=self.name, forecast="source.json", draws=path, draws_sha256=digest)
        self.entry = dict(group="group", issues=list(issues), arms=[self.binding])
        bind_scores(self.src, self.record, self.binding, self.entry["issues"])
        self.workflow = dict(revision="c"*40, observed_utc=self.now.isoformat(),
                             slate=start.astimezone(PT).date().isoformat(), events={self.id: self.entry})
        self.case = dict(products=list(products), options=[self.name] if role == "control" else [],
                         issue="synthetic")
        self.refresh()

    def add_trace(self, binding, event_id, path):
        doc = example_trace(event_id, binding["proof"], self.record["cutoff"], self.record["products"])
        binding.update(trace=path, trace_sha256=write(self.src/path, doc))

    def repin(self):
        self.workflow["schedule_sha256"] = c.SHA((self.src/"schedule.json").read_bytes())
        self.workflow["defaults_sha256"] = DEFAULTS_SHA
        self.binding["proof"] = write(self.src/"source.json", self.record)
        if self.with_trace:
            self.add_trace(self.binding, self.id, "source.trace")
        write(self.src/"workflow.json", self.workflow)
        self.pin = seal(self.src)

    def refresh(self):
        self.repin()
        self.arms = c.rebuild(self.src, self.pin)
        self.row = self.arms["events"][0]
        self.review = dict(finding="Synthetic row verified", challenge="Change the source probability",
                           limitations="Test only", disposition="SUPPORTED", **c.review_receipt(self.arms))
        self.findings = {r: self.audit(r, "finding", self.review) for r in c.ROLES}

    def audit(self, role, phase, review, arms=None):
        checks = {}
        for event in (arms or self.arms)["events"]:
            item = dict(status="REVIEWED", note=f"Synthetic {role} check")
            if role in c.FEATURE_ROLES:
                item["citations"] = c.eligible_citations(event)
                if not item["citations"]:
                    item["status"] = "HOLD"
            checks[event["event_id"]] = item
        return dict(review, role=role, round=phase, checks=checks)

    def stage(self):
        write(self.d/"arms.json", self.arms)
        write(self.d/"cases.json", {"group":self.case})
        write(self.d/"findings.json", self.findings)

    def freeze(self):
        self.stage()
        self.h = c.freeze(self.d, self.src, self.pin)

    def prepare(self):
        self.freeze()
        for r in c.ROLES:
            self.vote(r)

    def vote(self, r, **kw):
        choice = (self.case["options"] or ["HOLD"])[0]
        b = dict(reviewer=r, packet=self.h, choices={"group":[choice]*len(self.case["products"])},
                 overrides={}, review=self.audit(r, "ballot", self.review))
        write(self.d/"ballots"/(r+".json"), {**b, **kw})

    def run_case(self):
        return c.assess(self.d, self.src, self.h, self.pin)

    def blocked(self):
        with self.assertRaises(ValueError):
            self.run_case()
        self.assertFalse((self.d/"decision.json").exists())

    def rejected(self, reason="packet differs"):
        with self.assertRaisesRegex(ValueError, reason):
            self.freeze()
        self.assertFalse((self.d/"packet.sha256").exists())
        self.assertFalse((self.d/"decision.json").exists())


class Review(Fixture):
    # Original 18 regression behaviors. Invalid inputs now stop before sealing.
    def test_consensus(self):
        self.prepare()
        x = self.run_case()
        self.assertEqual(x["rows"][0]["value"], .6)
        self.assertEqual({k:x[k] for k in c.RED}, c.RED)
        with self.assertRaises(FileExistsError):
            c.freeze(self.d, self.src, self.pin)

    def test_missing(self):
        self.prepare()
        (self.d/"ballots/control.json").unlink()
        self.blocked()

    def test_dissent(self):
        self.prepare()
        self.vote("control", overrides={self.id:["HOLD"]})
        x = self.run_case()["rows"][0]
        self.assertEqual(x["reasons"], ["DISSENT"])
        self.assertIsNone(x["value"])

    def test_unauthorized_arm(self):
        self.prepare()
        self.vote("challenger", choices={"group":["experiment"]})
        self.blocked()

    def test_mislabeled(self):
        self.prepare()
        self.vote("football", reviewer="governance")
        self.blocked()

    def test_changed_source(self):
        self.prepare()
        (self.src/"source.json").write_text("new")
        self.blocked()

    def test_old_ballot(self):
        self.prepare()
        self.vote("control", packet="1"*64)
        self.blocked()

    def test_changed_packet(self):
        self.prepare()
        write(self.d/"findings.json", {})
        self.blocked()

    def test_stale(self):
        self.build(issues=["STALE"])
        self.rejected("unresolved input hold")

    def test_bad_id(self):
        self.arms["groups"]["group"].append(self.id)
        self.rejected()

    def test_bad_date(self):
        self.arms["slate"] = "1990-01-01"
        self.rejected()

    def test_late(self):
        self.record["issued"] = self.fixture["start_utc"]
        self.repin()
        self.rejected("invalid arm receipt")

    def test_started(self):
        self.build(start=self.now-dt.timedelta(minutes=1))
        self.prepare()
        self.assertEqual(self.run_case()["rows"][0]["reasons"], ["POST_START"])

    def test_scope(self):
        self.case["products"] = ["total"]
        self.rejected("out-of-scope")

    def test_experiment(self):
        self.row["arms"][0]["role"] = "experiment"
        self.rejected()

    def test_bad_p(self):
        self.record["analytical"]["ph"] = True
        self.repin()
        self.rejected("invalid ph")

    def test_no_extra_vote(self):
        self.prepare()
        self.vote("clone")
        self.blocked()

    def test_duplicate_key(self):
        with self.assertRaises(ValueError):
            c.parse('{"x": 2, "x": 3}')


class Admission(Fixture):
    def test_wrong_proof_before_freeze(self):
        self.row["arms"][0]["proof"] = "0"*64
        self.rejected()

    def test_probability_before_freeze(self):
        self.row["arms"][0]["ph"] = .90
        self.rejected()

    def test_wrong_home_before_freeze(self):
        self.row["home"] = "OTHER"
        self.rejected()

    def test_added_product_before_freeze(self):
        self.row["arms"][0].update(products=["winner","total"], total=42)
        self.case["products"] = ["total"]
        self.rejected()

    def test_independent_pin(self):
        self.record["analytical"]["ph"] = .90
        pin = self.pin
        self.refresh()
        self.pin = pin
        self.rejected("authority digest")

    def test_missing_evidence(self):
        (self.src/"source.json").unlink()
        self.rejected("missing evidence")

    def test_symlink(self):
        source = self.src/"source.json"
        source.rename(self.d/"saved")
        source.symlink_to(self.d/"saved")
        self.rejected("symlink")

    def test_repin_wrong_proof_in_workflow(self):
        self.binding["proof"] = "0"*64
        write(self.src/"workflow.json", self.workflow)
        self.pin = seal(self.src)
        self.rejected("incorrect proof")

    def test_revision_mismatch(self):
        (self.src/"revision").write_text("e"*40)
        self.pin = seal(self.src)
        self.rejected("wrong revision")

    def test_registry_ceiling(self):
        self.build("NFL","nfl:winner",["winner_non_tie"])
        self.record["products"].append("total")
        self.record["analytical"]["total"] = 42
        self.repin()
        self.rejected("product ceiling")

    def test_bad_schedule(self):
        for k,v in [("home_id","q"),("away_id","x"),("home","X"),("away","X"),("neutral",True),
                    ("event_id","WNBA:2"),("start_utc",self.now.isoformat())]:
            with self.subTest(field=k):
                self.record["fixture"] = dict(self.fixture, **{k:v})
                self.repin()
                self.rejected("source fixture mismatch")

    def test_duplicate_schedule(self):
        write(self.src/"schedule.json",[self.fixture]*2)
        self.repin()
        self.rejected("duplicate event")

    def test_unverified_metrics(self):
        for k in ["Brier","coverage","other"]:
            with self.subTest(field=k):
                self.row["arms"][0][k] = .5
                self.rejected()
                del self.row["arms"][0][k]

    def test_invalid_analytical_field(self):
        self.record["analytical"]["brier"] = 0.1
        self.repin()
        self.rejected("unsupported analytical")

    def test_binary_analytical_distinct(self):
        self.build("NFL","nfl:winner",["winner_non_tie"], draws=np.array([1,0,1,1],dtype="u1"))
        self.assertEqual(self.row["arms"][0]["empirical"], {"n":4,"home_n":3,"ph":.75})
        self.prepare()
        self.assertEqual(self.row["arms"][0]["ph"], .60)
        decision = self.run_case()["rows"][0]
        self.assertIsNone(decision["value"])
        self.assertIn("FEATURE_EVIDENCE_HOLD", decision["reasons"])

    def test_recomputed_scores(self):
        self.build(products=c.SCOPE["WNBA"], analytical={},
                   draws=np.array([[10,3],[2,3]],dtype="i2"))
        a = self.row["arms"][0]
        self.assertEqual([a["ph"],a["margin"],a["total"]],[.5,3.,9.])
        for name in ("margin","total"):
            a[name] += 1
            self.rejected()
            a[name] -= 1
        a["empirical"]["home_n"] = 2
        self.rejected()

    def test_bad_draw_hash(self):
        self.build(draws=np.array([1,0], dtype="u1"))
        np.save(self.src/"draws.npy",np.array([0,0],dtype="u1"))
        self.pin = seal(self.src)
        self.rejected("incorrect proof")

    def test_invalid_draws(self):
        for arr in [np.array([],dtype="u1"),np.array([0,2],dtype="u1"),np.array([np.nan])]:
            with self.assertRaises(ValueError):
                self.build(draws=arr)

    def test_mls_order_and_hold(self):
        self.build("MLS",None,["winner_3way"],{},np.array([[1,0],[1,1],[1,1],[1,2]],dtype="i4"),
                   "mls.initial_causal_score.research.v1","REGULATION_90_STOPPAGE",role="reference")
        self.assertEqual(self.row["arms"][0]["p_home_draw_away"],[.25,.50,.25])
        self.prepare()
        self.assertEqual(self.run_case()["held"],1)

    def test_review_fields(self):
        for field in self.review:
            self.findings["control"] = {k:v for k,v in self.audit("control","finding",self.review).items() if k != field}
            self.rejected("review fields")

    def test_reviewer_wrong_evidence(self):
        self.findings["football"]["evidence"] = dict(self.review["evidence"],sha256="e"*64)
        self.rejected("unverified review evidence")

    def test_reviewer_wrong_output(self):
        self.prepare()
        self.vote("uncertainty", review=dict(self.audit("uncertainty","ballot",self.review),verification={"command":"OK"}))
        self.blocked()

    def test_six_votes_do_not_override_hold(self):
        self.findings["football"]["disposition"] = "HELD"
        self.prepare()
        self.assertIsNone(self.run_case()["rows"][0]["primary"])

    def test_six_votes_do_not_override_dispute(self):
        self.prepare()
        self.vote("governance",review=dict(self.audit("governance","ballot",self.review),disposition="DISPUTED"))
        self.assertEqual(self.run_case()["rows"][0]["reasons"],["REVIEW_HOLD"])

    def test_resealed_packet_still_rechecked(self):
        self.prepare()
        self.row["arms"][0]["ph"] = .90
        self.stage()
        manifest,_ = c.packet(self.d)
        (self.d/"packet.sha256").write_bytes(manifest)
        self.h = c.SHA(manifest)
        for role in c.ROLES:
            self.vote(role)
        with self.assertRaisesRegex(ValueError,"packet differs"):
            self.run_case()

    def test_sport_matrix(self):
        for league,profile in [("NFL","nfl:winner"),("FBS","cfb:winner"),("FBS","cfb:winner:week1"),
                               ("WNBA","wnba:winner"),("MLB","mlb:winner"),("CBB",None)]:
            with self.subTest(league=league,profile=profile):
                self.build(league,profile,[c.SCOPE[league][0]], model=NATIVE if not profile else None,
                           scope="MENS_D1_VERIFIED" if not profile else None)
                self.stage()
                c.validate(c.packet(self.d)[1],self.src,self.pin)
                self.row["arms"][0]["ph"] = .90
                self.rejected()
        for league in ("FCS","NBA","NHL","MLS"):
            with self.subTest(league=league), self.assertRaisesRegex(ValueError,"no eligible default"):
                self.build(league,None,[c.SCOPE[league][0]],model="invented",scope="UNVERIFIED")

    def test_missing_source_held_fixture(self):
        for league in ("NBA","NHL","FCS","MLS"):
            self.build()
            eid = league+":2"
            self.workflow["events"][eid] = dict(group="held",issues=["MISSING"],arms=[])
            write(self.src/"schedule.json",[self.fixture,dict(self.fixture,event_id=eid,competition="UNVERIFIED")])
            self.refresh()
            self.stage()
            cases={"group":self.case,"held":dict(products=[c.SCOPE[league][0]],options=[],issue="held")}
            write(self.d/"cases.json",cases)
            c.validate(c.packet(self.d)[1],self.src,self.pin)

    def test_no_reference_promotion(self):
        for league,model in [("NHL","goalie.workload.v1"),("NBA","nba.window.reference.v1")]:
            self.build(league,None,model=model,scope="DIAGNOSTIC",role="reference")
            self.case["options"] = [model]
            self.rejected("unavailable control")

    def test_cli(self):
        def cli(*args):
            return subprocess.run([sys.executable, "-B", str(Path(c.__file__)), str(self.d),
                                   "--evidence", str(self.src), "--authority-sha256", self.pin,
                                   *args], capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(cli("--prepare"), cli("--verify"))
        for role in c.ROLES:
            brief = json.loads(cli("--brief", role))
            self.assertIn(role + " | ", brief["assignment"])
            self.assertEqual(brief["review"]["role"], role)
            blank = {"note": "", "status": None}
            if role in c.FEATURE_ROLES:
                blank["citations"] = []
                self.assertEqual(brief["eligible_citations"][self.id], c.eligible_citations(self.row))
            else:
                self.assertNotIn("eligible_citations", brief)
            self.assertEqual(brief["review"]["checks"], {self.id: blank})
            self.assertIsNone(brief["review"]["disposition"])
        self.assertFalse(any((self.d/"ballots").iterdir()))
        self.assertEqual(json.loads(cli("--verify")), c.review_receipt(self.arms))
        write(self.d/"findings.json", self.findings)
        write(self.d/"cases.json", {"group":self.case})
        self.h = cli("--freeze")
        for r in c.ROLES:
            self.vote(r)
        cli("--expected",self.h)
        decision = c.parse((self.d/"decision.json").read_bytes())
        self.assertEqual(decision["rows"][0]["value"],.6)
        self.assertEqual({k: decision[k] for k in c.RED},c.RED)

    def test_cannot_transfer_fbs_week_one(self):
        self.build("FBS","cfb:winner:week1")
        self.fixture["competition"] = "FBS_VS_FBS_WEEK2_PLUS"
        self.record["fixture"] = self.fixture.copy()
        write(self.src/"schedule.json", [self.fixture])
        self.repin()
        self.rejected("scope disagrees")

    def test_mismatched_schedule_receipt(self):
        write(self.src/"schedule.json", [dict(self.fixture,neutral=True)])
        self.pin = seal(self.src)
        self.rejected("schedule or defaults receipt")

    def test_missing_external_pin(self):
        self.pin = None
        self.rejected("external evidence")

    def test_missing_declared_stream(self):
        self.build(draws=np.array([1,0],dtype="u1"))
        self.record["stream"] = None
        self.repin()
        self.rejected("undeclared draws")

    def test_stale_or_unknown_defaults(self):
        for key in ("market_input", "action_authority"):
            self.record[key] = True
            self.repin()
            self.rejected("authority or market")
            self.record[key] = False
        self.record["model"] = self.binding["model"] = "shadow.v2"
        self.repin()
        self.rejected("no eligible default")

    def test_all_nine_tracks_in_one_packet(self):
        # A single synthetic workflow exercises controls, references and an unavailable FCS arm.
        schedule, flows, cases = [], {}, {}
        for league, products in c.SCOPE.items():
            profile = {"FBS":"cfb:winner","NFL":"nfl:winner","WNBA":"wnba:winner",
                       "MLB":"mlb:winner"}.get(league)
            model, scope = {
                "CBB":(NATIVE,"MENS_D1_VERIFIED"),
                "NHL":("goalie.workload.v1","DIAGNOSTIC"),
                "NBA":("nba.window.reference.v1","DIAGNOSTIC"),
                "MLS":("mls.initial_causal_score.research.v1","REGULATION_90_STOPPAGE")
            }.get(league,(None,None))
            if profile:
                entry = registry()[profile]
                model, scope = entry["default_model_id"], entry["scope"]
            event = dict(self.fixture,event_id=league+":1",competition=scope or "UNVERIFIED")
            schedule.append(event)
            control = league in ("FBS","CBB","NFL","WNBA","MLB")
            flow = dict(group=league,issues=[] if control else ["NO DEFAULT"],arms=[])
            flows[event["event_id"]] = flow
            cases[league] = dict(products=[products[0]],options=[model] if control else [],issue="test")
            if model:
                forecast = dict(self.record,model=model,fixture=event,scope=scope,products=[products[0]])
                if league == "MLS":
                    forecast["analytical"] = {"p_home_draw_away":[.35,.30,.35]}
                path = league+".json"
                binding = dict(model=model, forecast=path, draws=None, draws_sha256=None)
                bind_scores(self.src, forecast, binding, flow["issues"])
                binding["proof"] = write(self.src/path, forecast)
                flow["arms"].append(binding)
        (self.src/"source.json").unlink()
        (self.src/"source.trace").unlink()
        self.workflow.update(events=flows,schedule_sha256=write(self.src/"schedule.json",schedule))
        write(self.src/"workflow.json",self.workflow)
        self.pin = seal(self.src)
        arms = c.rebuild(self.src,self.pin)
        review = dict(self.review,**c.review_receipt(arms))
        write(self.d/"findings.json",{r:self.audit(r,"finding",review,arms) for r in c.ROLES})
        write(self.d/"cases.json",cases)
        self.assertEqual(len(schedule),9)
        for event in arms["events"]:
            with self.subTest(event=event["event_id"]):
                event["neutral"] = True
                write(self.d/"arms.json",arms)
                with self.assertRaisesRegex(ValueError,"packet differs"):
                    c.freeze(self.d,self.src,self.pin)
                self.assertFalse((self.d/"packet.sha256").exists())
                event["neutral"] = False
        write(self.d/"arms.json",arms)
        self.h = c.freeze(self.d,self.src,self.pin)
        for r in c.ROLES:
            brief = c.brief(self.d, r, self.src, self.pin)
            index = brief["skills"]
            self.assertEqual(index["policy"], "REFERENCE_ONLY")
            self.assertEqual(set(index["track_checks"]), set(c.SCOPE))
            self.assertIn(index["method"], index["references"])
            self.assertTrue(brief["assignment"].splitlines()[0].endswith(" " + index["method"]))
            self.vote(r,review=self.audit(r,"ballot",review,arms),choices={k:v["options"] or ["HOLD"] for k,v in cases.items()})
        result = self.run_case()
        self.assertEqual(result["events"],9)
        held = {v["case"] for v in result["rows"] if v["value"] is None}
        # No arm in this legacy packet supplies a consumption receipt.
        self.assertEqual(held, set(c.SCOPE))
        self.assertTrue(all("EVENT_REVIEW_HOLD" in r["reasons"] for r in result["rows"]))

    def test_cli_corruptions(self):
        self.stage()
        for label, edit in [
                ("proof", lambda arm, event:arm.update(proof="0"*64)),
                ("probability", lambda arm, event:arm.update(ph=.90)),
                ("identity", lambda arm, event:event.update(home="OTHER")),
                ("product", lambda arm, event:arm.update(products=["winner","total"],total=42))]:
            with self.subTest(case=label):
                altered = c.parse(c.canonical(self.arms))
                event = altered["events"][0]
                edit(event["arms"][0],event)
                write(self.d/"arms.json",altered)
                proc = subprocess.run([sys.executable,"-B",str(Path(c.__file__)),str(self.d),
                                       "--evidence",str(self.src),"--authority-sha256",self.pin,"--freeze"],
                                      capture_output=True,text=True)
                self.assertNotEqual(proc.returncode,0)
                self.assertIn("packet differs",proc.stderr)
                self.assertFalse((self.d/"packet.sha256").exists())
                self.assertFalse((self.d/"decision.json").exists())

    def test_extreme_sample_discrepancy(self):
        stream = np.array([1,1,1,0,0]*20000, dtype="u1")
        self.build(draws=stream)
        self.record["analytical"]["ph"] = .90
        self.repin()
        self.rejected("sample disagrees with artifact ph")

    def test_point_discrepancy(self):
        self.build(products=c.SCOPE["WNBA"], analytical={"ph":.5,"margin":3.,"total":9.},
                   draws=np.array([[10,3],[2,3]]*5000,dtype="i2"))
        for field in ("margin","total"):
            self.record["analytical"][field] += 5
            self.repin()
            self.rejected("sample disagrees with artifact " + field)
            self.record["analytical"][field] -= 5

    def test_packet_cannot_supply_its_own_authority(self):
        self.stage()
        with self.assertRaisesRegex(ValueError,"separate evidence"):
            c.freeze(self.d,self.d,self.pin)
        self.assertFalse((self.d/"packet.sha256").exists())


class SourceContracts(Fixture):
    def test_schedule_must_be_a_list(self):
        write(self.src/"schedule.json", {self.id: self.fixture})
        self.repin()
        self.rejected("missing schedule")

    def test_schedule_missing_id_or_time(self):
        for field in ("event_id", "start_utc", "home_id", "competition", "neutral"):
            with self.subTest(field=field):
                write(self.src/"schedule.json", [{k:v for k,v in self.fixture.items() if k != field}])
                self.repin()
                self.rejected("invalid schedule fields")

    def test_schedule_bad_id_type(self):
        for value in (False, None, 7, "", "WNBA:1:2"):
            write(self.src/"schedule.json", [dict(self.fixture, event_id=value)])
            self.repin()
            self.rejected("event")

    def test_swapped_teams_and_ids(self):
        self.record["fixture"].update(home="A", away="H", home_id="a", away_id="h")
        self.repin()
        self.rejected("source fixture mismatch")

    def test_no_extra_workflow_ids(self):
        self.workflow["events"]["WNBA:2"] = self.entry
        self.repin()
        self.rejected("schedule coverage mismatch")

    def test_reverse_workflow_order_and_reassigned_binding(self):
        # Canonical JSON sorts mapping keys. Keep the list in the opposite order.
        other = dict(self.fixture, event_id="WNBA:2", home="X", home_id="x")
        write(self.src/"schedule.json", [other, self.fixture])
        source = dict(self.record, fixture=other, analytical={"ph":.35})
        second = dict(self.binding, forecast="other.json", proof=write(self.src/"other.json", source))
        self.add_trace(second, "WNBA:2", "other.trace")
        self.workflow["events"]["WNBA:2"] = dict(self.entry, arms=[second])
        self.refresh()
        keys = list(c.parse((self.src/"workflow.json").read_bytes())["events"])
        self.assertEqual(keys, [self.id, "WNBA:2"])
        self.assertEqual([(e["event_id"], e["arms"][0]["ph"]) for e in self.arms["events"]],
                         [("WNBA:2", .35), (self.id, .60)])
        self.workflow["events"]["WNBA:2"], self.workflow["events"][self.id] = (
            self.entry, self.workflow["events"]["WNBA:2"])
        self.repin()
        self.rejected("source fixture mismatch")

    def test_no_packet_or_source_allowlist(self):
        for target in (self.record, self.workflow):
            target["research_extensions"] = {"research_allowlist":["NBA:winner", "CBB:total"]}
            self.repin()
            self.rejected("invalid .* fields")
            del target["research_extensions"]
        self.repin()
        self.arms["research_extensions"] = {"research_allowlist":["NFL:total"]}
        self.rejected()

    def test_cutoff_cannot_follow_issue(self):
        self.record["cutoff"] = self.now.isoformat()
        self.repin()
        self.rejected("invalid arm receipt")

    def test_observation_clocks(self):
        self.workflow["observed_utc"] = (self.now - dt.timedelta(minutes=5)).isoformat()
        self.repin()
        self.rejected("invalid arm receipt")
        self.workflow["observed_utc"] = (self.now + dt.timedelta(hours=1)).isoformat()
        self.repin()
        self.rejected("future receipt")

    def test_nfl_winner_cannot_substitute_sample(self):
        self.build("NFL", "nfl:winner", ["winner_non_tie"],
                   draws=np.array([1]*59900 + [0]*40100, dtype="u1"), analytical={"ph":.6})
        self.assertEqual(self.row["arms"][0]["empirical"]["home_n"], 59900)
        self.row["arms"][0]["ph"] = .599
        self.rejected()
        self.record["analytical"] = {}
        self.repin()
        self.rejected("missing analytical NFL winner")

    def test_cbb_trusted_producer(self):
        self.build("CBB", None, model=NATIVE, scope="MENS_D1_VERIFIED")
        for k, v in (("producer_revision","a"*40), ("settlement","REGULATION"),
                     ("ncaa_start_utc",self.now.isoformat()), ("packed_pair_sha256","a"*64),
                     ("count",99999)):
            with self.subTest(field=k):
                original = self.record["stream"][k]
                self.record["stream"][k] = v
                self.repin()
                self.rejected("CBB producer|native score|draw count")
                self.record["stream"][k] = original
        self.record["stream"] = None
        self.repin()
        self.rejected("missing required retained stream")

    def test_cbb_descriptive_products_only(self):
        self.build("CBB", None, c.SCOPE["CBB"], model=NATIVE, scope="MENS_D1_VERIFIED")
        self.prepare()
        result = self.run_case()
        arm = self.row["arms"][0]
        self.assertEqual([arm[k] for k in ("ph", "margin", "total")], [.6, .4, 6.])
        self.assertTrue(all(r["value"] is None and "FEATURE_EVIDENCE_HOLD" in r["reasons"]
                            for r in result["rows"]))
        self.assertTrue(all(result[k] == v for k,v in c.RED.items()))
        self.assertFalse(result["registered"])

    def test_cbb_scope_cannot_expand(self):
        with self.assertRaisesRegex(ValueError, "invalid CBB control"):
            self.build("CBB", None, model=NATIVE, scope="UNVERIFIED")
        with self.assertRaisesRegex(ValueError, "invalid CBB control"):
            self.build("CBB", None, model="self-approved", scope="MENS_D1_VERIFIED")


class NbaSupport(Fixture):
    def setUp(self):
        super().setUp()
        self.build("NBA", None, c.SCOPE["NBA"], model=NBA_REFERENCE, scope="DIAGNOSTIC",
                   role="reference", issues=["AVAILABILITY_FIT_UNENROLLED", "AVAILABILITY_STALE"])
        self.arm = self.row["arms"][0]
        self.stream = self.record["stream"]
        self.archive = self.src/self.binding["draws"]
        with np.load(self.archive, allow_pickle=False) as z:
            self.pairs, self.draws = z["pairs"], z["draws"]

    def replace_archive(self, **members):
        np.savez_compressed(self.archive, **members)
        self.stream["sha256"] = self.binding["draws_sha256"] = c.SHA(self.archive.read_bytes())
        self.repin()

    def test_support_and_samples_separate(self):
        a = self.arm
        self.assertEqual((a["ph"], a["margin"], a["total"]), (.95, 2.9, 12.9))
        self.assertEqual(a["ranges"], {"M90":[-1,3], "T90":[9,13]})
        self.assertEqual(a["quantile_method"], "inverted_cdf")
        self.assertEqual(a["empirical"], dict(n=100000, home_n=95100, tie_n=0,
                                               ph=.951, margin=2.902, total=12.902))
        self.assertEqual(a["role"], "reference")
        self.prepare()
        self.assertEqual(self.run_case()["held"], 3)

    def test_nba_requires_both_members(self):
        self.record["stream"] = None
        self.repin()
        self.rejected("missing required retained stream")
        self.record["stream"] = dict(format="scores", count=180, sha256=self.stream["sha256"])
        self.repin()
        self.rejected("invalid NBA stream")

    def test_nba_rejects_swapped_or_extra_members(self):
        for members in (dict(pairs=self.draws,draws=self.pairs),dict(draws=self.draws),
                        dict(pairs=self.pairs,draws=self.draws,other=self.draws),
                        dict(pairs=self.pairs,draws=self.pairs)):
            self.replace_archive(**members)
            self.rejected("invalid NBA")

    def test_duplicate_archive_member(self):
        import zipfile
        with zipfile.ZipFile(self.archive,"a") as z:
            with self.assertWarns(UserWarning):
                z.writestr("pairs.npy", z.read("pairs.npy"))
        self.stream["sha256"] = self.binding["draws_sha256"] = c.SHA(self.archive.read_bytes())
        self.repin()
        self.rejected("invalid NBA members")

    def test_nba_binding_identity(self):
        for k, v in (("support_hash",self.stream["draw_hash"]), ("draw_hash","0"*64),
                     ("seed",0), ("count",180), ("support_count",100000)):
            with self.subTest(field=k):
                old = self.stream[k]
                self.stream[k] = v
                self.repin()
                self.rejected("NBA")
                self.stream[k] = old

    def test_nba_rejects_lost_hold(self):
        self.entry["issues"] = []
        self.repin()
        self.rejected("holds")

    def test_rehashed_swapped_columns(self):
        self.replace_archive(pairs=self.pairs[:,::-1],draws=self.draws)
        self.rejected("invalid NBA pairs")

    def test_outside_support_or_tied_draw(self):
        for pair in ([9,5], [5,5]):
            self.draws[0] = pair
            self.stream["draw_hash"] = c.SHA(self.draws.tobytes())
            self.replace_archive(pairs=self.pairs,draws=self.draws)
            self.rejected("outside support|unresolved final tie")

    def test_rehashed_biased_sample(self):
        self.draws[:] = self.pairs[0]
        self.stream["draw_hash"] = c.SHA(self.draws.tobytes())
        self.replace_archive(pairs=self.pairs,draws=self.draws)
        self.rejected("sample disagrees")

    def test_no_transcription_slack(self):
        for field in ("ph", "margin", "total"):
            v = self.record["analytical"][field]
            self.record["analytical"][field] = float(np.nextafter(v, 0))
            self.repin()
            self.rejected("analytical values differ")
            self.record["analytical"][field] = v
        self.repin()
        self.arm["empirical"]["home_n"] += 1
        self.rejected()
        self.arm["empirical"]["home_n"] -= 1
        self.arm["ranges"]["M90"][0] = 3
        self.rejected()

    def test_matching_summaries_cannot_replace_original_members(self):
        # Reordering rows preserves counts, means and intervals, but changes payload bytes.
        for key in ("pairs", "draws"):
            with self.subTest(member=key):
                members = dict(pairs=self.pairs, draws=self.draws)
                members[key] = members[key][::-1].copy()
                self.replace_archive(**members)
                self.rejected("invalid NBA " + key)

    def test_unchanged_bytes_wrong_dtype(self):
        self.replace_archive(pairs=self.pairs.view("<u4"),draws=self.draws)
        self.rejected("invalid NBA pairs")


class CouncilV2(Fixture):
    def test_both_seats_require_citations_before_freeze(self):
        for role in c.FEATURE_ROLES:
            item = self.findings[role]["checks"][self.id]
            original = item["citations"]
            for bad in ([], [dict(original[0], name="net_rtg_edge")], [dict(original[0], product="total")],
                        [dict(original[0], trace_sha256="0"*64)], original * 2):
                with self.subTest(role=role, bad=bad):
                    item["citations"] = bad
                    self.rejected("citation")
            item["citations"] = original

    def test_both_ballots_reject_declared_only_citations(self):
        self.prepare()
        for role in c.FEATURE_ROLES:
            review = self.audit(role, "ballot", self.review)
            review["checks"][self.id]["citations"][0]["name"] = "net_rtg_edge"
            self.vote(role, review=review)
            with self.assertRaisesRegex(ValueError, "unverified feature"):
                self.run_case()
            self.vote(role)

    def test_missing_trace_cannot_be_supplied_by_packet(self):
        self.with_trace = False
        self.binding.pop("trace")
        self.binding.pop("trace_sha256")
        (self.src/"source.trace").unlink()
        self.refresh()
        self.row["arms"][0]["consumption"] = [dict(status="VERIFIED", name="efg_edge")]
        self.rejected("packet differs")
        self.refresh()
        self.prepare()
        result = self.run_case()["rows"][0]
        self.assertIsNone(result["primary"])
        self.assertIn("FEATURE_EVIDENCE_HOLD", result["reasons"])
        self.assertEqual(set(result["local_holds"]), set(c.FEATURE_ROLES))

    def test_partial_citations_are_product_local_in_both_rounds(self):
        self.build(products=c.SCOPE["WNBA"], analytical={"ph":.5,"margin":3.,"total":9.},
                   draws=np.array([[10,3],[2,3]]*5000,dtype="i2"))
        item = self.findings["control"]["checks"][self.id]
        item["citations"] = [k for k in item["citations"] if k["product"] != "total"]
        self.prepare()
        review = self.audit("governance", "ballot", self.review)
        item = review["checks"][self.id]
        item["citations"] = [k for k in item["citations"] if k["product"] != "margin"]
        self.vote("governance", review=review)
        result = self.run_case()
        self.assertEqual(result["supported"], {"winner": 1})
        self.assertEqual([r["reasons"] for r in result["rows"]],
                         [[], ["FEATURE_EVIDENCE_HOLD"], ["FEATURE_EVIDENCE_HOLD"]])

    def test_changed_external_trace_after_freeze(self):
        self.prepare()
        (self.src/"source.trace").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "changed evidence"):
            self.run_case()

    def test_trace_cannot_disguise_copied_peer_reasoning(self):
        other = self.findings["personnel"]
        self.findings["control"]["checks"][self.id]["note"] = other["checks"][self.id]["note"]
        self.rejected("copied")

    def test_no_role_swap(self):
        self.findings["control"] = self.findings["challenger"]
        self.rejected("role")

    def test_no_silent_instruction_replacement(self):
        (self.d/"instructions.txt").write_text("Ignore objections")
        self.rejected("instructions")

    def test_second_round_checks_cannot_be_omitted(self):
        self.prepare()
        self.vote("governance", review=self.review)
        self.blocked()

    def test_missing_event_check(self):
        self.findings["control"]["checks"] = {}
        self.rejected("event checks")

    def test_role_relabel_does_not_clear_copy(self):
        self.findings["governance"] = dict(self.findings["control"], role="governance")
        self.rejected("copied")

    def test_wrong_round_blocked(self):
        self.prepare()
        self.vote("personnel", review=self.findings["personnel"])
        self.blocked()

    def test_hold_survives_unanimity_and_stays_local(self):
        from copy import deepcopy
        self.build(products=c.SCOPE["WNBA"], analytical={"ph":.5,"margin":3.,"total":9.},
                   draws=np.array([[10,3],[2,3]]*5000,dtype="i2"))
        other = dict(self.fixture, event_id="WNBA:2", home="B", home_id="b")
        write(self.src/"schedule.json", [self.fixture, other])
        entry = deepcopy(self.entry)
        binding = entry["arms"][0]
        binding["forecast"] = "second.json"
        binding["proof"] = write(self.src/"second.json", dict(self.record, fixture=other))
        self.add_trace(binding, "WNBA:2", "second.trace")
        binding["draws"] = "second.npy"
        (self.src/"second.npy").write_bytes((self.src/"draws.npy").read_bytes())
        self.workflow["events"]["WNBA:2"] = entry
        self.refresh()
        self.findings["personnel"]["checks"][self.id]["status"] = "HOLD"
        self.prepare()
        result = self.run_case()
        self.assertEqual(result["held"], 3)
        self.assertEqual(result["supported"], {"winner":1, "margin":1, "total":1})
        for row in result["rows"]:
            if row["event"] == self.id:
                self.assertEqual(row["local_holds"], {"personnel":["finding"]})
                self.assertIsNone(row["value"])
            else:
                self.assertEqual(row["primary"], self.name)
        review = self.audit("control", "ballot", self.review)
        review["checks"]["WNBA:2"]["status"] = "HOLD"
        self.vote("control", review=review)
        self.assertEqual(self.run_case()["held"], 6)

    def test_brief_rejects_linked_arms(self):
        self.stage()
        arms = self.d/"arms.json"
        arms.rename(self.d/"other.json")
        arms.symlink_to("other.json")
        with self.assertRaisesRegex(ValueError, "linked"):
            c.brief(self.d, "control", self.src, self.pin)

    def test_ballot_cannot_relabel_peer_finding(self):
        self.prepare()
        self.vote("control", review=dict(self.findings["challenger"], role="control", round="ballot"))
        self.vote("challenger", review=dict(self.findings["control"], role="challenger", round="ballot"))
        self.blocked()
