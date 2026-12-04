"""Readback checks use the real aggregate writer and GitHub artifact-list shape."""
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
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
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        inputs = root / "inputs"
        for label in ("raw-operational", "raw-recovery", *daily.LEAGUES):
            stage = inputs / f"evidence-{label}-{DAY}-{RUN}-{ATTEMPT}"
            stage.mkdir(parents=True)
            receipt = {"stage": label, "date": DAY, "run_id": str(RUN), "run_attempt": str(ATTEMPT),
                       "action_authority": False, "status": "NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE"}
            if label == "nba":
                card = stage / "card" / "diagnostic_card.json"
                card.parent.mkdir()
                daily.write(card, {"forecasts": [{"event_id": "NBA:1", "start_time_utc": DAY + "T23:00:00Z",
                                                  "forecast_status": "FORECAST_GENERATED", "model_p": 0.7}]})
                receipt.update(card="card/diagnostic_card.json", card_sha256=daily.digest(card),
                               status="VERIFIED_NATIVE_OUTPUT", verified_event_ids=["NBA:1"])
            daily.write(stage / "stage_receipt.json", receipt)
            daily.write(stage / "stage_manifest.json", daily.manifest(stage, "stage_manifest.json"))
        dest = root / "aggregate"
        with patch.dict(os.environ, {"GITHUB_RUN_ID": str(RUN), "GITHUB_RUN_ATTEMPT": str(ATTEMPT),
                                      "JOB_RESULTS": "{}", "DOWNLOAD_OUTCOME": "success"}):
            self.assertEqual(daily.finalize(DAY, inputs, dest), 0)
        self.files = {str(p.relative_to(dest)): p.read_bytes() for p in dest.rglob("*") if p.is_file()}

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
                         ("COVERAGE_RECORDED", 1, 1))
        self.assertEqual((receipt["artifact_id"], receipt["run_attempt"]), (42, 2))
        self.assertEqual(receipt["sha256"], checksum(data))

    def test_partial_is_retained(self):
        self.edit_report(lambda r: r.update(status="PARTIAL_OR_BLOCKED", failed_jobs=["recovery"],
                                            job_results={"recovery": "failure"}))
        self.assertEqual(self.verify()["status"], "PARTIAL")

    def test_zero_is_explicit(self):
        def clear(report):
            report.update(board_rows=0, status="PARTIAL_OR_BLOCKED", failed_stages=["nba"])
            report["stage_results"]["nba"] = {"status": "MISSING_OR_INVALID_ARTIFACT",
                                              "artifact": f"evidence-nba-{DAY}-{RUN}-{ATTEMPT}"}
        self.edit_report(clear)
        self.files["board.json"] = b"[]"
        self.assertEqual(self.verify()["status"], "EMPTY")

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
