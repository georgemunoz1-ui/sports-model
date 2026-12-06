"""Offline run and aggregate provenance checks; no network or producer execution."""
import hashlib
import io
import json
import unittest
from zipfile import ZipFile

from scripts import daily_card_handoff as h
from scripts import daily_card_workflow as daily

DAY = "2026-12-04"
RUN = 123
ATTEMPT = 2
NAME = f"daily-card-{DAY}-{RUN}-{ATTEMPT}"


def archive_files(files):
    data = io.BytesIO()
    with ZipFile(data, "w") as z:
        for name, value in files.items():
            z.writestr(name, value)
    return data.getvalue()


def checksum(data):
    return hashlib.sha256(data).hexdigest()


class HandoffTests(unittest.TestCase):
    def setUp(self):
        from models.common.discrete_research import digest
        pack=lambda v:json.dumps(v).encode()
        native = {"league":"NBA","card_date":DAY,"as_of_utc":DAY+"T15:00Z","generated_at_utc":DAY+"T15:01Z",
                  "forecasts":[{"event_id":"NBA:1","away_team":"A","home_team":"H","start_time_utc":DAY+"T23:00Z",
                                "forecast_status":"FORECAST_GENERATED","model_p":.7}]}
        f=native["forecasts"][0]
        review={"schema":"sports.cross_league_forecast_review.v1","league":"nba","phase":"pregame","slate":DAY,
                "parent_card_sha256":digest(native),"rows":[{"event_id":f["event_id"],"start":f["start_time_utc"],
                    "home":"H","away":"A","parent_row_sha256":digest(f)}]}
        board=[{"league":"nba","event_id":"NBA:1","home":"H","away":"A","native_status":"FORECAST_GENERATED",
                "start_utc":f["start_time_utc"],"verified_pregame":True}]
        stages={k:{"stage":k,"date":DAY,"run_id":str(RUN),"run_attempt":str(ATTEMPT),
                   "artifact":f"evidence-{k}-{DAY}-{RUN}-{ATTEMPT}","status":"NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE"}
                for k in ("raw-operational","raw-recovery",*daily.LEAGUES)}
        stages["nba"].update(status="VERIFIED_NATIVE_OUTPUT",card="card/diagnostic_card.json",
                             card_sha256=checksum(pack(native)),verified_event_ids=["NBA:1"])
        report={"schema":"sports.daily_card_aggregate.v1","date":DAY,"stage_results":stages,"board_rows":1,
                "action_authority":False,"status":"NATIVE_EVIDENCE_AVAILABLE_FULL_SLATE_NOT_CERTIFIED",
                "failed_stages":[],"failed_jobs":[],"job_results":{}}
        self.files={"report.json":pack(report),"board.json":pack(board),"board.csv":b"fixture",
                    "native/nba/diagnostic_card.json":pack(native),"native/nba/forecast_review.json":pack(review)}

    def pack(self):
        self.files["manifest.json"] = json.dumps({k: checksum(v) for k, v in self.files.items()
                                                  if k != "manifest.json"}).encode()
        return archive_files(self.files)

    def edit_report(self, edit):
        report = json.loads(self.files["report.json"])
        edit(report)
        self.files["report.json"] = json.dumps(report).encode()

    def verify(self, data=None, metadata=None, **kwargs):
        data = data if data is not None else self.pack()
        item = {"id": 42, "name": NAME, "workflow_run": {"id": RUN}, "expired": False,
                "digest": f"sha256:{checksum(data)}", "size_in_bytes": len(data)}
        item.update(metadata or {})

        def download(artifact_id):
            self.assertEqual(artifact_id, 42)
            return data

        return h.verify_handoff(slate_date=DAY, run_id=RUN, run_attempt=ATTEMPT,
                                artifacts=kwargs.pop("artifacts", [item]), download=download, **kwargs)

    def test_real_aggregate_readback(self):
        data = self.pack()
        receipt = self.verify(data=data)
        self.assertEqual((receipt["status"], receipt["board_rows"], receipt["verified_forecast_rows"]),
                         ("FIXTURE_COVERAGE_RECORDED", 1, 1))
        self.assertEqual((receipt["artifact_id"], receipt["run_attempt"]), (42, 2))
        self.assertEqual(receipt["sha256"], checksum(data))

    def test_partial_is_retained(self):
        self.edit_report(lambda r: r.update(status="PARTIAL_OR_BLOCKED", failed_jobs=["recovery"],
                                            job_results={"recovery": "failure"}))
        self.assertEqual(self.verify()["status"], "DELIVERY_INCOMPLETE")

    def test_zero_is_explicit(self):
        def clear(report):
            report.update(board_rows=0, status="PARTIAL_OR_BLOCKED", failed_stages=["nba"])
            report["stage_results"]["nba"] = {"status": "MISSING_OR_INVALID_ARTIFACT",
                                              "artifact": f"evidence-nba-{DAY}-{RUN}-{ATTEMPT}"}
        self.edit_report(clear)
        self.files["board.json"] = b"[]"
        self.assertEqual(self.verify()["status"], "DELIVERY_INCOMPLETE")

    def test_other_attempt_and_same_name_from_other_run(self):
        with self.assertRaises(h.HandoffError) as cm:
            self.verify(metadata={"name": NAME[:-1] + "1"})
        self.assertEqual(cm.exception.code, "ARTIFACT_MISSING")
        for metadata in ({"workflow_run": {"id": 321}}, {"expired": True},
                         {"digest": "sha256:" + "0" * 64}, {"id": -1},
                         {"size_in_bytes": h.MAX_ARCHIVE_BYTES + 1}):
            with self.subTest(metadata=metadata), self.assertRaises(h.HandoffError) as error:
                self.verify(metadata=metadata)
            self.assertEqual(error.exception.code, "ARTIFACT_INVALID")

    def test_integrity(self):
        self.pack()
        self.files["board.csv"] += b'different'
        with self.assertRaisesRegex(h.HandoffError, "digest mismatch"):
            self.verify(data=archive_files(self.files))
        self.files["../board.json"] = b"[]"
        with self.assertRaisesRegex(h.HandoffError, "ZIP member"):
            self.verify()

    def test_wrong_date_stage_and_board_count(self):
        original = self.files["report.json"]
        for edit in (lambda r: r.update(date="2026-12-03"), lambda r: r.update(board_rows=2),
                     lambda r: r["stage_results"]["nhl"].update(status="BLOCKED_OR_FAILED"),
                     lambda r: r["stage_results"]["nba"].update(run_attempt="1"),
                     lambda r: r["stage_results"]["nba"].update(card_sha256="0" * 64),
                     lambda r: r["stage_results"]["nba"].update(verified_event_ids=["NBA:2"])):
            with self.subTest(edit=edit), self.assertRaises(h.HandoffError):
                self.files["report.json"] = original
                self.edit_report(edit)
                self.verify()


class AttemptTests(unittest.TestCase):
    setUp = HandoffTests.setUp
    pack = HandoffTests.pack
    edit_report = HandoffTests.edit_report

    def inspect(self, *, run_patch=None, artifact_patch=None, listing_count=1):
        data=self.pack()
        repo={"full_name":h.REPO,"id":h.REPOSITORY_ID}
        run={"id":RUN,"run_attempt":ATTEMPT,"head_sha":"b"*40,"event":"schedule","head_branch":"main",
             "status":"completed","conclusion":"failure","workflow_id":h.WORKFLOW_ID,"path":h.WORKFLOW_PATH,"repository":repo,"head_repository":repo}
        run.update(run_patch or {})
        item={"id":42,"name":NAME,"expired":False,"workflow_run":{"id":RUN,"head_sha":"b"*40,"head_branch":"main",
               "repository_id":h.REPOSITORY_ID,"head_repository_id":h.REPOSITORY_ID},"digest":"sha256:"+checksum(data),"size_in_bytes":len(data)}
        item.update(artifact_patch or {})
        return h.inspect_attempt(run,{"total_count":listing_count,"artifacts":[item]},DAY,lambda _: data)

    def test_production_event_branch_and_repo_binding(self):
        for edit in ({"event":"pull_request"},{"workflow_id":99},{"head_branch":"test"},{"path":"other.yml"},
                     {"head_repository":{"full_name":"other/repo","id":77}}):
            with self.subTest(edit=edit),self.assertRaises(h.HandoffError):
                self.inspect(run_patch=edit)

    def test_incomplete_list_cannot_be_absence(self):
        with self.assertRaisesRegex(h.HandoffError,"incomplete artifact listing"):
            self.inspect(listing_count=2)
        r=self.inspect(artifact_patch={"name":"other"})
        self.assertEqual((r["status"],r["verified_forecast_rows"],r["slate_binding"]),
                         ("ARTIFACT_MISSING",None,"UNVERIFIED"))

    def test_queued_without_artifact_is_unproven_liveness_and_date(self):
        r=self.inspect(run_patch={"status":"in_progress","conclusion":None})
        self.assertEqual((r["status"],r["liveness"],r["slate_binding"]),("IN_PROGRESS","NOT_ESTABLISHED","UNVERIFIED"))

    def test_missing_review_never_full_and_retimed_review_fails(self):
        path="native/nba/forecast_review.json"
        raw=self.files.pop(path)
        self.assertEqual(self.inspect()["status"],"DELIVERY_INCOMPLETE")
        review=json.loads(raw);review["slate"]="2026-12-01";self.files[path]=json.dumps(review).encode()
        self.assertEqual(self.inspect()["status"],"ARTIFACT_INVALID")

    def test_parent_bound_forecast_and_board_identity(self):
        rows=json.loads(self.files["board.json"]);rows[0]["home"]="incorrect";self.files["board.json"]=json.dumps(rows).encode()
        self.assertEqual(self.inspect()["status"],"ARTIFACT_INVALID")

    def test_failed_run_with_artifact_stays_separate_from_artifact_readback(self):
        self.edit_report(lambda r:r.update(status="PARTIAL_OR_BLOCKED",failed_jobs=["model"],job_results={"model":"failure"}))
        receipt=self.inspect()
        self.assertEqual((receipt["status"],receipt["workflow_conclusion"],receipt["verified_forecast_rows"]),
                         ("DELIVERY_INCOMPLETE","failure",1))
        self.assertFalse(receipt["complete_product_delivery_verified"])

    def test_product_receipt_bound_to_date_attempt_digest_and_board(self):
        stage=json.loads(self.files["report.json"])["stage_results"]
        leagues={lg:{"stage_status":stage[lg]["status"],"native_card_sha256":stage[lg].get("card_sha256"),
                     "stage_manifest_sha256":None,"rows":[{"event_id":"NBA:1"}] if lg=="nba" else []}
                 for lg in daily.LEAGUES}
        obj={"schema":"sports.daily_card_product_coverage.v1","slate":DAY,"run_id":str(RUN),
             "attempt":str(ATTEMPT),"action_authority":False,"full_slate_certified":False,
             "manifest_qualified_complete":False,"delivery_status":"DELIVERY_INCOMPLETE","leagues":leagues}
        def write(v):
            raw=json.dumps(v).encode()
            self.files["product-coverage.json"]=raw
            self.edit_report(lambda r:r.update(product_coverage_sha256=checksum(raw),
                                               delivery_status="DELIVERY_INCOMPLETE",status="PARTIAL_OR_BLOCKED"))
        write(obj)
        self.assertEqual(self.inspect()["product_receipt"],"PRODUCER_GRID_BOUND")
        for edits in ({"run_id":"2"},{"attempt":3},{"slate":"2026-12-01"},{"full_slate_certified":True}):
            write(dict(obj,**edits));self.assertEqual(self.inspect()["status"],"ARTIFACT_INVALID")
        write(obj)
        self.files["product-coverage.json"]+=b" "
        self.assertEqual(self.inspect()["status"],"ARTIFACT_INVALID")
        obj["leagues"]["nba"]["rows"]=[]
        write(obj);self.assertEqual(self.inspect()["status"],"ARTIFACT_INVALID")

    def test_repository_or_commit_mismatch_refuses(self):
        ctx={"id":RUN,"head_sha":"a"*40,"head_branch":"main","repository_id":h.REPOSITORY_ID,"head_repository_id":h.REPOSITORY_ID}
        with self.assertRaisesRegex(h.HandoffError,"artifact commit or repository mismatch"):
            self.inspect(artifact_patch={"workflow_run":ctx})

if __name__ == "__main__":
    unittest.main()
