"""P0-A contracts against the actual finalizer and its persisted publication.

The only substitute is trusted external evidence I/O. No test classifier, law
oracle or fixture ID is reachable by production code. A8 is intentionally the
legacy archive integrity/count replay, not a claim of new H1 admission.
"""
from __future__ import annotations

from contextlib import ExitStack, redirect_stdout
from copy import deepcopy
import csv
import datetime as dt
import hashlib
from html.parser import HTMLParser
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts import daily_card_workflow as d
from harness import card_product_gate as gate

FIXTURES = Path(__file__).parent / "fixtures"
PACKET_PATH = FIXTURES / "product-gate-fixtures-v2.json"
PACKET_SHA256 = "65d30108d8ddc2c95b2378ff25912e10760410e8004f3abd85898b297f97cd72"
PACKET = json.loads(PACKET_PATH.read_text())
CASES = {c["id"]: c for c in PACKET["cases"]}
DAY = "2026-11-29"
CLOCK = dt.datetime(2026, 11, 29, 22, tzinfo=dt.timezone.utc)


def sha_object(value):
    """Fixture I/O content addressing; not an admission decision."""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return "sha256:" + hashlib.sha256(raw).hexdigest()


class TableParser(HTMLParser):
    """Read rendered table values independently of the writer's renderer."""
    def __init__(self):
        super().__init__()
        self.rows = []
        self.cells = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.cells = []
        elif tag in {"td", "th"}:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self.cell is not None:
            if self.cells is not None:
                self.cells.append("".join(self.cell))
            self.cell = None
        elif tag == "tr" and self.cells is not None:
            self.rows.append(self.cells)
            self.cells = None


def fixture_sources(case, *, allow_fixture=True, registry=True):
    """Supply exact fixture bytes only at finalize's external input boundary."""
    payload = deepcopy(case["input"])
    control = case.get("test_context", {})
    scope = case["scope"]
    objects = deepcopy(PACKET["evidence_catalog"])
    aggregate_claims = []
    if scope == "record":
        records = [payload]
    elif scope == "aggregate":
        records = []
        aggregate_claims = [payload["aggregate_claim"]]
    elif control.get("operation") == "mutate_prepared_manifest":
        # The normative controls explicitly start with a valid writer output,
        # then mutate one persisted manifest field before publication readback.
        records = [deepcopy(CASES["A1"]["input"])]
    else:
        records = deepcopy(payload.get("records", []))
    slots = deepcopy(control.get("expected_slots", payload.get("expected_census")))
    artifact = {"kind": "SYNTHETIC_ARTIFACT", "fixture_only": True,
                "name": "isolated-finalize-input", "records": deepcopy(records)}
    artifact_ref = sha_object(artifact)
    objects[artifact_ref] = artifact
    source_run = {"kind": "SOURCE_RUN", "fixture_only": True,
                  "run_id": "fixture-producer-001", "attempt": 1,
                  "source_commit": "fixture-only-commit", "artifact_ref": artifact_ref}
    source_run_ref = sha_object(source_run)
    objects[source_run_ref] = source_run
    provenance = {"execution_run_id": source_run["run_id"], "execution_attempt": 1,
                  "source_commit": source_run["source_commit"],
                  "source_run_evidence_ref": source_run_ref,
                  "consumed_artifact_digests": [artifact_ref],
                  "invoking_run_id": "fixture-delivery-001"}
    if scope == "manifest" and not control.get("operation"):
        # Preserve A9's exact producer/delivery distinction and R11's missing
        # proof. Never repair a deliberately missing source-run attestation.
        provenance = {k: deepcopy(v) for k, v in payload.items() if k != "records"}
        ref = provenance.get("source_run_evidence_ref")
        if ref in objects:
            provenance["source_commit"] = objects[ref]["source_commit"]
    resolver = gate.EvidenceResolver(
        objects, trusted_refs=set(objects),
        allowed_registry_refs={PACKET["law_registry"]["digest"]} if registry else set(),
        allow_fixture=allow_fixture,
    )
    context = {"approved_cohorts": [("fixture-only-cohort", "fixture-only-2026-11-29")],
               "source_provenance": provenance}
    if slots is not None:
        context["expected_slots"] = slots
    return {"records": records, "resolver": resolver, "context": context,
            "provenance": provenance, "expected_slots": slots,
            "aggregate_claims": aggregate_claims, "stages": {}, "jobs": {},
            "native_files": []}


def find_receipt_and_tamper(value):
    if isinstance(value, dict):
        if "admission_receipt_digest" in value:
            value["admission_receipt_digest"] = "sha256:" + "0" * 64
            return True
        return any(find_receipt_and_tamper(v) for v in value.values())
    if isinstance(value, list):
        return any(find_receipt_and_tamper(v) for v in value)
    return False


class ProductGateWriterContracts(unittest.TestCase):
    maxDiff = None

    def assert_expected(self, observed, expected, prefix=""):
        for key, wanted in expected.items():
            self.assertIn(key, observed, f"Missing persisted observable: {prefix}{key}")
            actual = observed[key]
            if isinstance(wanted, dict):
                self.assertIsInstance(actual, dict, f"{prefix}{key}")
                self.assert_expected(actual, wanted, f"{prefix}{key}.")
            elif isinstance(wanted, float):
                self.assertIsInstance(actual, (int, float), f"{prefix}{key}")
                self.assertNotIsInstance(actual, bool)
                self.assertAlmostEqual(actual, wanted, delta=1e-12, msg=f"{prefix}{key}")
            else:
                self.assertEqual(actual, wanted, f"{prefix}{key}")

    def retain(self, label, root, observed, case=None):
        destination = os.environ.get("P0A_EVIDENCE_DIR")
        if not destination:
            return
        target = Path(destination) / label
        self.assertFalse(target.exists(), f"Refuse to overwrite prior test evidence: {target}")
        shutil.copytree(root, target)
        report = {"fixture_only": True, "production_authority": "OFF",
                  "entrypoint": "scripts.daily_card_workflow.finalize",
                  "observed": observed}
        if case is not None:
            report.update(fixture_id=case["id"], expected=case["expected"])
        (target / "observed.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")

    def invoke(self, case, *, source_override=None, writer_mutation=None):
        root = Path(self._temp.name)
        output = root / "card"
        inputs = root / "inputs"
        inputs.mkdir()
        sources = source_override or fixture_sources(case)
        mutation = case.get("test_context", {}).get("mutation")
        mutated = []
        original_write = d.write

        def write_then_mutate(path, value):
            result = original_write(path, value)
            if Path(path).name == "product_manifest.json" and mutation:
                changed = json.loads(Path(path).read_text())
                if mutation == "record_count_mismatch":
                    changed["record_count"] += 1
                elif mutation == "admission_receipt_digest_tamper":
                    self.assertTrue(find_receipt_and_tamper(changed))
                else:
                    self.fail(f"Unknown normative mutation: {mutation}")
                Path(path).write_text(json.dumps(changed, sort_keys=True, indent=2) + "\n")
                mutated.append(mutation)
            if writer_mutation:
                writer_mutation(Path(path))
            return result

        transcript = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(patch.object(d, "_load_product_sources", return_value=sources))
            stack.enter_context(patch.object(d, "now", return_value=CLOCK))
            stack.enter_context(patch.object(d, "write", side_effect=write_then_mutate))
            stack.enter_context(redirect_stdout(transcript))
            exit_code = d.finalize(DAY, inputs, output)
        (root / "stdout.txt").write_text(transcript.getvalue())
        if mutation:
            self.assertEqual(mutated, [mutation], "Mutation must touch actual persisted manifest exactly once")
        return output, exit_code

    def inspect(self, output, exit_code):
        failure = output.with_name(output.name + ".failure.json")
        observed = {"manifest_published": (output / "product_manifest.json").is_file(),
                    "exit_code_nonzero": exit_code != 0}
        if failure.exists():
            audit = json.loads(failure.read_text())
            observed.update(audit)
            self.assertNotEqual(exit_code, 0)
            self.assertFalse(output.exists(), "Failed edition must have no publishable directory")
            self.assertTrue(output.with_name(output.name + ".failed").is_dir())
            return observed
        self.assertTrue(output.is_dir(), "Admission needs actual persisted files")
        required = ["products.json", "products.csv", "products.html", "decisions.json",
                    "product_manifest.json", "board.json", "board.csv", "board.html", "manifest.json"]
        for name in required:
            self.assertTrue((output / name).is_file(), name)
        d.verify_manifest(output)
        products = json.loads((output / "products.json").read_text())
        decisions = json.loads((output / "decisions.json").read_text())
        manifest = json.loads((output / "product_manifest.json").read_text())
        if isinstance(decisions, dict):
            decisions = decisions["decisions"]
        self.assertIsInstance(decisions, list)
        observed.update(manifest)
        observed.update(products["metrics"])
        if len(decisions) == 1:
            decision = decisions[0]
            observed.update({k: decision[k] for k in ("disposition", "route", "failing_step", "aggregate_published") if k in decision})
        admitted = products["records"] + products["coverage"] + products["external_diagnostics"]
        with (output / "products.csv").open(newline="") as f:
            csv_rows = list(csv.DictReader(f))
        html = TableParser()
        html.feed((output / "products.html").read_text())
        self.assertTrue(html.rows, "HTML renderer must produce a real table")
        headers = html.rows[0]
        html_rows = [dict(zip(headers, values)) for values in html.rows[1:]]
        csv_by_id = {row["record_id"]: row for row in csv_rows}
        html_by_id = {row["record_id"]: row for row in html_rows}
        for record in admitted:
            rid = record["record_id"]
            self.assertIn(rid, csv_by_id)
            self.assertIn(rid, html_by_id)
            self.assertEqual(csv_by_id[rid], html_by_id[rid], "CSV and HTML must render the same admitted typed record")
            for key in ("winner_probability", "projected_winner_margin", "reported_ev"):
                value = record.get(key)
                if value is not None:
                    self.assertIn(key, csv_by_id[rid])
                    self.assertAlmostEqual(float(csv_by_id[rid][key]), value, delta=1e-12)
            for key in ("product_identity", "admission_status", "margin_product_status", "clv_status", "settlement", "action_authority"):
                if key in record:
                    self.assertIn(key, csv_by_id[rid], f"Missing rendered status {key}")
                    self.assertEqual(csv_by_id[rid][key], str(record[key]))
            if record.get("probabilities") is not None:
                self.assertIn("probabilities", csv_by_id[rid])
                self.assertEqual(json.loads(csv_by_id[rid]["probabilities"]), record["probabilities"])
            if record.get("clv_points") is not None:
                self.assertIn("clv_points", csv_by_id[rid])
                self.assertAlmostEqual(float(csv_by_id[rid]["clv_points"]), record["clv_points"], delta=1e-12)
            self.assertEqual(record["action_authority"], "OFF")
        for rejected in products["rejected"]:
            rid = rejected.get("record_id")
            if rid in csv_by_id:
                for key in ("winner_probability", "projected_winner_margin", "reported_ev", "probabilities"):
                    self.assertIn(csv_by_id[rid].get(key, ""), ("", "null"), f"Rejected {rid} leaked {key}")
        if len(admitted) == 1:
            record = admitted[0]
            observed.update({k: record[k] for k in ("settlement", "clv_status", "probabilities", "clv_points", "action_authority") if k in record})
            for key in ("winner_probability", "projected_winner_margin", "reported_ev", "margin_product_status"):
                if key in record:
                    observed["rendered_" + key] = record[key]
            observed["board"] = record["product_identity"]
        # Legacy forecast renderers must not borrow external diagnostics or
        # authenticated comparison populations, nor contain rejected values.
        legacy = json.loads((output / "board.json").read_text())
        self.assertIsInstance(legacy, list)
        legal_values = {}
        for record in admitted:
            if record["product_identity"] != "FORECASTING" or record["record_kind"] != "NUMERICAL":
                continue
            identity = (record["event_id"], record["model_id"])
            permitted = legal_values.setdefault(identity, {})
            for key in ("winner_probability", "simulated_winner_probability", "projected_winner_margin", "projected_total"):
                if record.get(key) is not None:
                    permitted[key] = record[key]
        for row in legacy:
            self.assertNotIn("reported_ev", row)
            self.assertNotIn("probabilities", row)
            identity = (row["event_id"], row["model_id"])
            for key in ("winner_probability", "simulated_winner_probability", "projected_winner_margin", "projected_total"):
                if row.get(key) is not None:
                    self.assertIn(identity, legal_values, "Legacy renderer leaked a non-admitted forecast")
                    self.assertIn(key, legal_values[identity], "Legacy renderer borrowed another product's value")
                    self.assertEqual(row[key], legal_values[identity][key])
        with (output / "board.csv").open(newline="") as f:
            legacy_csv = list(csv.DictReader(f))
        legacy_html = TableParser()
        legacy_html.feed((output / "board.html").read_text())
        self.assertTrue(legacy_html.rows)
        legacy_html_rows = [dict(zip(legacy_html.rows[0], values)) for values in legacy_html.rows[1:]]
        self.assertEqual(legacy_csv, legacy_html_rows, "Legacy CSV/HTML must retain the same safe forecast projection")
        self.assertEqual(len(legacy_csv), len(legacy))
        for rendered, record in zip(legacy_csv, legacy):
            for key in ("winner_probability", "simulated_winner_probability", "projected_winner_margin", "projected_total"):
                if record.get(key) is None:
                    self.assertIn(rendered.get(key, ""), ("", "null"), "Null was fabricated as a numeric value")
                else:
                    self.assertAlmostEqual(float(rendered[key]), record[key], delta=1e-12)
        return observed

    def run_case(self, case):
        with tempfile.TemporaryDirectory() as name:
            self._temp = type("TemporaryRoot", (), {"name": name})()
            if case["scope"] == "historical_replay":
                observed = self.historical_replay(Path(name), case)
            else:
                output, exit_code = self.invoke(case)
                observed = self.inspect(output, exit_code)
                if case["scope"] == "manifest" and case["id"] == "A9":
                    # This case asserts aggregate publication, rather than the
                    # decision on the one admitted row inside that publication.
                    published = json.loads((output / "product_manifest.json").read_text())
                    observed["disposition"] = published["disposition"]
            self.retain(case["id"], Path(name), observed, case)
            self.assert_expected(observed, case["expected"])

    def historical_replay(self, root, case):
        reference = case["input"]["historical_artifact"]
        archive_path = FIXTURES / "p0a-nov29-original.zip"
        before = archive_path.read_bytes()
        self.assertEqual(hashlib.sha256(before).hexdigest(), reference["archive"]["sha256"])
        with ZipFile(io.BytesIO(before)) as archive:
            archived_manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(archived_manifest, reference["archive"]["file_digests"])
            for path, digest in archived_manifest.items():
                self.assertEqual(hashlib.sha256(archive.read(path)).hexdigest(), digest, path)
            raw_csv = archive.read("board.csv")
            self.assertEqual(hashlib.sha256(raw_csv).hexdigest(), reference["csv"]["sha256"])
            rows = list(csv.DictReader(io.StringIO(raw_csv.decode())))
            native = json.loads(archive.read("report.json"))
        forecasts = [r for r in rows if r["verified_pregame"] == "True" and r["winner_probability"]]
        nfl = [r for r in rows if r["league"].lower() == "nfl"]
        margins = [r for r in nfl if r["projected_winner_margin"]]
        totals = [r for r in nfl if r["projected_total"]]
        observed = {"disposition": "HISTORICAL_REPLAY_VERIFIED",
                    "manifest_files_verified": len(archived_manifest),
                    "forecast_fixture_numerator": len(forecasts),
                    "forecast_fixture_denominator": len(rows),
                    "nfl_winner_count": sum(bool(r["winner_probability"]) for r in nfl),
                    "nfl_expected_spread": len(nfl),
                    "nfl_native_spread_count": len(margins), "nfl_native_total_count": len(totals),
                    "authenticated_comparison_count": sum(r["market_status"] == "AUTHENTIC_EXACT" for r in rows),
                    "card_status": "PARTIAL" if len(forecasts) < len(rows) or len(margins) < len(nfl) or len(totals) < len(nfl) else "COMPLETE",
                    "new_canonical_registrations": 0}
        self.assertEqual(native["action_authority"], False)
        self.assertEqual(native["official_units"], 0)
        self.assertEqual(archive_path.read_bytes(), before)
        (root / "historical-replay.json").write_text(json.dumps(observed, sort_keys=True, indent=2) + "\n")
        return observed

    def test_packet_is_exact_and_contains_all_positive_and_negative_controls(self):
        self.assertEqual(hashlib.sha256(PACKET_PATH.read_bytes()).hexdigest(), PACKET_SHA256)
        self.assertEqual(set(CASES), {f"A{i}" for i in range(1, 11)} | {f"R{i}" for i in range(1, 25)})
        self.assertEqual(len(PACKET["cases"]), len(CASES))
        for reference, value in PACKET["evidence_catalog"].items():
            self.assertEqual(reference, sha_object(value))

    def test_fixture_trust_is_not_enabled_in_production(self):
        case = CASES["A1"]
        with tempfile.TemporaryDirectory() as name:
            self._temp = type("TemporaryRoot", (), {"name": name})()
            source = fixture_sources(case, allow_fixture=False)
            output, code = self.invoke(case, source_override=source)
            observed = self.inspect(output, code)
            self.assertNotEqual(observed.get("disposition"), "ADMITTED")
            self.retain("production-refuses-fixture-evidence", Path(name), observed)

    def test_production_registry_does_not_inherit_synthetic_settlement_law(self):
        case = CASES["A4"]
        with tempfile.TemporaryDirectory() as name:
            self._temp = type("TemporaryRoot", (), {"name": name})()
            output, code = self.invoke(case, source_override=fixture_sources(case, registry=False))
            observed = self.inspect(output, code)
            self.assertEqual(observed["disposition"], "UNSUPPORTED_MARKET")
            self.retain("unapproved-settlement-law", Path(name), observed)

    def test_changed_forecast_number_cannot_reuse_old_h1_receipt(self):
        case = deepcopy(CASES["A1"])
        case["input"]["winner_probability"] = 0.99
        with tempfile.TemporaryDirectory() as name:
            self._temp = type("TemporaryRoot", (), {"name": name})()
            output, code = self.invoke(case)
            observed = self.inspect(output, code)
            self.assertTrue(observed["disposition"].startswith("REJECT_"))
            self.assertEqual(observed.get("numeric_winner_count"), 0)
            self.retain("changed-forecast-old-receipt", Path(name), observed)

    def test_nonfinite_and_boolean_probabilities_are_rejected(self):
        for value in (True, float("nan"), float("inf")):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as name:
                self._temp = type("TemporaryRoot", (), {"name": name})()
                source = fixture_sources(CASES["A1"])
                source["records"][0]["winner_probability"] = value
                output, code = self.invoke(CASES["A1"], source_override=source)
                observed = self.inspect(output, code)
                self.assertTrue(observed["disposition"].startswith("REJECT_"))
                self.assertEqual(observed.get("numeric_winner_count"), 0)

    def test_manifest_rechecks_renderers_before_publish(self):
        # Mutation at the file I/O boundary leaves JSON valid and removes one
        # alternate renderer before final readback. No production gate is mocked.
        with tempfile.TemporaryDirectory() as name:
            self._temp = type("TemporaryRoot", (), {"name": name})()
            def remove_renderer(path):
                if path.name == "product_manifest.json":
                    (path.parent / "products.html").unlink()
            output, code = self.invoke(CASES["A1"], writer_mutation=remove_renderer)
            observed = self.inspect(output, code)
            self.assertFalse(observed["manifest_published"])
            self.assertNotEqual(code, 0)
            self.retain("missing-renderer", Path(name), observed)

    def test_interrupted_write_retains_audit_and_no_published_edition(self):
        with tempfile.TemporaryDirectory() as name:
            self._temp = type("TemporaryRoot", (), {"name": name})()
            def disk_failure(path):
                if path.name == "products.json":
                    raise OSError("SYNTHETIC_INTERRUPTED_WRITE")
            output, code = self.invoke(CASES["A1"], writer_mutation=disk_failure)
            observed = self.inspect(output, code)
            self.assertFalse(observed["manifest_published"])
            self.assertNotEqual(code, 0)
            self.retain("interrupted-write", Path(name), observed)

    def test_h1_identity_and_freeze_are_verified_against_evidence(self):
        for field, value in (("model_id", "fixture.unrelated.winner.v1"),
                             ("forecast_frozen_at_utc", "2026-11-29T12:00:00Z"),
                             ("event_start_utc", "2026-11-29T19:00:00Z")):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as name:
                self._temp = type("TemporaryRoot", (), {"name": name})()
                case = deepcopy(CASES["A1"])
                case["input"][field] = value
                output, code = self.invoke(case)
                observed = self.inspect(output, code)
                self.assertTrue(observed["disposition"].startswith("REJECT_"))
                self.assertEqual(observed.get("numeric_winner_count"), 0)

    def test_report_and_census_cannot_be_rehashed_into_false_publication(self):
        for filename in ("report.json", "expected_census.json"):
            with self.subTest(filename=filename), tempfile.TemporaryDirectory() as name:
                self._temp = type("TemporaryRoot", (), {"name": name})()
                def change_semantics(path):
                    if path.name != filename:
                        return
                    value = json.loads(path.read_text())
                    if filename == "report.json":
                        value["product_metrics"]["native_spread_count"] = 999
                        value["action_authority"] = True
                    else:
                        value.append({"event_id": "forged-extra-fixture", "denominator_key": value[0]["denominator_key"]
                                      if "denominator_key" in value[0] else ["FORECASTING", "MONEYLINE", "forged", "forged", "forged"]})
                    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")
                output, code = self.invoke(CASES["A1"], writer_mutation=change_semantics)
                observed = self.inspect(output, code)
                self.assertFalse(observed["manifest_published"])
                self.assertNotEqual(code, 0)
                self.retain("semantic-tamper-" + filename, Path(name), observed)

    def test_malformed_row_cannot_suppress_an_independent_valid_forecast(self):
        for malformed in (["not", "a", "record"], "bad row", 14):
            with self.subTest(malformed=malformed), tempfile.TemporaryDirectory() as name:
                self._temp = type("TemporaryRoot", (), {"name": name})()
                case = {"scope": "manifest", "input": {"records": [malformed, deepcopy(CASES["A1"]["input"])]},
                        "test_context": {"operation": "mixed_batch", **CASES["A1"]["test_context"]}}
                output, code = self.invoke(case)
                observed = self.inspect(output, code)
                self.assertTrue(observed["manifest_published"])
                self.assertEqual(observed["admitted_count"], 1)
                self.assertEqual(observed["rejected_count"], 1)
                self.assertEqual(observed["numeric_winner_count"], 1)

    def test_retry_cannot_overwrite_published_edition(self):
        with tempfile.TemporaryDirectory() as name:
            self._temp = type("TemporaryRoot", (), {"name": name})()
            output, code = self.invoke(CASES["A1"])
            before = {str(p.relative_to(output)): p.read_bytes() for p in output.rglob("*") if p.is_file()}
            sources = fixture_sources(CASES["A1"])
            with patch.object(d, "_load_product_sources", return_value=sources):
                with self.assertRaises((FileExistsError, ValueError)):
                    d.finalize(DAY, output.parent / "inputs", output)
            after = {str(p.relative_to(output)): p.read_bytes() for p in output.rglob("*") if p.is_file()}
            self.assertEqual(before, after)

    def test_ci_invokes_this_actual_finalize_regression_suite(self):
        workflow = (d.ROOT / ".github/workflows/daily-card.yml").read_text()
        self.assertIn("python -m unittest discover -s tests -p 'test_card_product_enforcement.py' -v", workflow)
        self.assertIn("harness/card_product_gate.py", workflow)
        self.assertIn("tests/fixtures/product-gate-fixtures-v2.json", workflow)
        self.assertIn("P0A_EVIDENCE_DIR", workflow)


def fixture_method(case):
    def test(self):
        self.run_case(case)
    test.__doc__ = f"{case['id']}: {case['description']}"
    return test


for _case in PACKET["cases"]:
    setattr(ProductGateWriterContracts, "test_fixture_" + _case["id"], fixture_method(_case))


if __name__ == "__main__":
    unittest.main()
