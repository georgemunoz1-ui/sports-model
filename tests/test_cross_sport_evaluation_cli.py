"""CLI boundaries: one table, explicitly separate comparison cohorts, no fake census."""
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import cross_sport_evaluation as cli


def test_cli_unreviewed_archive_stays_in_denominator(tmp_path):
    source = tmp_path/"unreviewed.json"
    source.write_text(json.dumps({"rows": [
        {"league": "nfl", "event": "r1", "model": "m", "market": "moneyline", "side": "HOME", "grade": "P"},
        {"league": "nfl", "event": "r1", "model": "m", "market": "moneyline", "side": "AWAY", "grade": "P"},
        {"league": "nba", "event": "r2", "model": "m2", "market": "total", "grade": "W"},
    ]}))
    cmd = [sys.executable, str(Path(cli.__file__).resolve()), str(source), "--output", str(tmp_path/"report")]
    result = subprocess.run(cmd, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path/"report"/"summary.json").read_bytes())
    csvfile = tmp_path/"report"/"evaluation.csv"
    assert hashlib.sha256(csvfile.read_bytes()).hexdigest() == report["table"]["sha256"]
    assert report["inputs"][0]["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    with csvfile.open(newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 3 and all(r["status"] != "ADMITTED" for r in rows)
    assert all(r["diagnostic_status"] != "ADMITTED" for r in rows)
    assert report["counts"]["identified_source_events"] == 2
    assert report["counts"]["reported_push_source_rows_unvalidated"] == 2
    assert report["pool"]["pooled_delta"] is None and report["cohort"] == "same-cutoff"
    assert report["per_sport"]["MLS"]["scope"] == "UNVERIFIED_SCOPE"
    assert report["per_sport"]["NFL"]["scope"] == "SOURCE_ROWS_NONE_ADMITTED"
    assert len(report["per_sport"]) == 8
    rerun = subprocess.run(cmd, capture_output=True)
    assert rerun.returncode != 0 and hashlib.sha256(csvfile.read_bytes()).hexdigest() == report["table"]["sha256"]


def test_one_csv_explicit_estimate_no_fallback(tmp_path, monkeypatch):
    # This isolates cohort selection, not authentication; no test input is enrolled.
    source = tmp_path/"archive.json"
    source.write_text('{"rows":[]}')
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    records = [dict(sport=s, event_id="event", model="m", slate="2026-11-17",
                    status="EXCLUDED", reasons=["H2_NOT_VERIFIED"], p_model=None, p_market=None, outcome=None,
                    source=str(source), source_sha256=digest, source_index=i)
               for i, s in enumerate(("NBA", "NFL"))]

    def observed(data, paths, *, book):
        assert book == "Fixture test book"
        return [dict(r, diagnostic_status="ADMITTED", diagnostic_reasons=[], diagnostic_p_model=.75,
                     diagnostic_p_market=.5, diagnostic_outcome=1, diagnostic_delta_brier=-.1875,
                     diagnostic_cohort="historical-snapshot") for r in data]

    monkeypatch.setattr(cli, "build_table", lambda paths, *, book: records)
    monkeypatch.setattr(cli, "annotate_diagnostics", observed)
    strict = cli.evaluate([source], tmp_path/"strict", book="Fixture test book")
    snap = cli.evaluate([source], tmp_path/"snap", cohort="historical-snapshot", book="Fixture test book")
    assert strict["pool"]["pooled_delta"] is None and strict["counts"]["admitted_events"] == 0
    assert snap["pool"]["pooled_delta"] == pytest.approx(-.1875)
    assert snap["counts"]["admitted_events"] == 2 and snap["pool"]["pooled_interval95"] is None
    assert "same-cutoff" not in snap["pool"]["metric"] and "DIAGNOSTIC" in snap["qualification"]
    assert strict["table"] == snap["table"]
    assert (tmp_path/"strict"/"evaluation.csv").read_bytes() == (tmp_path/"snap"/"evaluation.csv").read_bytes()


def test_input_ids_and_report_hash_survive_relocation(tmp_path):
    data = {"rows": [{"league": "nhl", "event": "NHL:103", "model": "m"},
                     {"league": "NHL", "event": "103", "model": "m"}]}
    paths = [tmp_path / "first.json", tmp_path / "renamed.json"]
    for p in paths:
        p.write_text(json.dumps(data))
    a, b = [cli.evaluate([p], tmp_path/f"report{i}") for i, p in enumerate(paths)]
    assert a["counts"]["source_rows"] == 2
    assert a["counts"]["identified_source_events"] == 1
    assert a["table"]["sha256"] == b["table"]["sha256"]


def test_unpinned_archive_fails_without_emitting_results(tmp_path):
    from zipfile import ZipFile

    path = tmp_path/"lookalike.zip"
    with ZipFile(path, "w") as z:
        z.writestr("rows.json", "[]")
    with pytest.raises(ValueError, match="UNREVIEWED_SNAPSHOT_ARCHIVE"):
        cli.evaluate([path], tmp_path/"out", cohort="historical-snapshot")
    assert not (tmp_path/"out").exists()


def test_frozen_table_replays_with_corrected_scope_and_no_duplicate_rows(tmp_path):
    repo = Path(cli.__file__).resolve().parents[1]
    table = cli.REVIEWED_TABLE
    diag = cli.evaluate([], tmp_path/"hist", cohort="historical-snapshot", from_table=table)
    strict = cli.evaluate([repo/"data/research/external_review/2026-11-30.json"], tmp_path/"strict",
                          from_table=table)
    assert diag["counts"]["admitted_events"] == 0
    assert diag["pool"]["pooled_delta"] is None
    assert diag["counts"]["sporting_winner_with_display_only_quote_n"] == 111
    from collections import Counter
    with (tmp_path/"hist"/"evaluation.csv").open() as f:
        rows = list(csv.DictReader(f))
    displayed = [r for r in rows if r.get("snapshot_comparison_status")]
    assert Counter(r["slate"] for r in displayed) == {"2026-11-27":67, "2026-11-30":22,"2026-12-04":22}
    assert Counter(r["sport"] for r in displayed) == {"CBB":54,"NHL":25,"NBA":20,"CFB":12}
    assert all(not any(r[k] for k in ("diagnostic_delta_brier","diagnostic_settlement","diagnostic_p_market")) for r in displayed)
    assert all(r["displayed_price_pair_home_fraction"] and r["sporting_winner_p_home"] for r in displayed)
    assert len(diag["original_input_sha256_from_table"]) == 5
    assert diag["input_mode"] == "REVIEWED_DERIVED_TABLE" and diag["pool"]["pooled_interval95"] is None
    assert strict["baseline_rows_replaced_by_raw_export"] == 68 and strict["counts"]["source_rows"] == 226
    assert strict["counts"]["admitted_events"] == 0 and strict["pool"]["pooled_delta"] is None
    assert strict["table"]["sha256"] == diag["table"]["sha256"] != cli.REVIEWED_TABLE_SHA256
    assert diag["reviewed_parent_table_sha256"] == hashlib.sha256(table.read_bytes()).hexdigest() == cli.REVIEWED_TABLE_SHA256
    with pytest.raises(ValueError, match="FROM_TABLE_REQUIRES"):
        cli.evaluate([], tmp_path/"unqualified", from_table=table)


def test_tampered_or_relocated_derived_table_cannot_self_enroll(tmp_path, monkeypatch):
    replacement = tmp_path/"lookalike.csv"
    replacement.write_bytes(cli.REVIEWED_TABLE.read_bytes())
    with pytest.raises(ValueError, match="REVIEWED_REPOSITORY_PATH"):
        cli.evaluate([], tmp_path/"badpath", from_table=replacement, cohort="historical-snapshot")
    monkeypatch.setattr(cli, "REVIEWED_TABLE", replacement)
    replacement.write_bytes(replacement.read_bytes().replace(b",EXCLUDED,", b",ADMITTED,", 1))
    with pytest.raises(ValueError, match="DIGEST_MISMATCH"):
        cli.evaluate([], tmp_path/"badhash", from_table=replacement, cohort="historical-snapshot")
    assert not (tmp_path/"badhash").exists()
