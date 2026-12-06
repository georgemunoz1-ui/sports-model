#!/usr/bin/env python3
"""Audit one canonical observation table and estimate one explicitly selected cohort."""
import argparse
from collections import Counter
import csv
import hashlib
import io
import math
import json
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipelines.cards.cross_sport_dataset import build_table
from pipelines.cards.cross_sport_pool import fit_pool
from pipelines.cards.cross_sport_snapshot import DISPLAY_COHORT, annotate_diagnostics, rescope_reviewed_parent


SPORTS = ("NFL", "CFB", "NBA", "WNBA", "MLB", "NHL", "MLS", "CBB")
COHORTS = ("same-cutoff", "historical-snapshot")
REVIEWED_TABLE = Path(__file__).resolve().parents[1] / "data/research/cross_sport/v1/evaluation.csv"
REVIEWED_TABLE_SHA256 = "87b6a4219d3a24ad9736705b45349688a91f5d6e16adf2d6522c0bbfb774da21"
BASE_COLUMNS = ("sport", "event_id", "model", "slate", "market", "side", "source_grade",
                "status", "reasons", "p_model", "p_market", "outcome", "delta_brier",
                "diagnostic_cohort", "diagnostic_status", "diagnostic_reasons",
                "diagnostic_p_model", "diagnostic_p_market", "diagnostic_outcome",
                "diagnostic_delta_brier", "source", "source_sha256", "source_index")


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sport(row):
    s = row.get("sport")
    return s.upper() if isinstance(s, str) and s else None


def _ids(rows, fields):
    keys = set()
    for row in rows:
        k = tuple(_sport(row) if f == "sport" else row.get(f) for f in fields)
        if all(isinstance(x, str) and x.strip() for x in k):
            keys.add(k)
    return len(keys)


def _counts(rows, prefix):
    admitted = [r for r in rows if r[prefix+"status"] == "ADMITTED"]
    reasons = Counter(reason for r in rows for reason in r[prefix+"reasons"])
    return {
        "source_rows": len(rows),
        "sporting_winner_with_display_only_quote_n": sum(r.get("snapshot_comparison_status")==DISPLAY_COHORT for r in rows),
        "identified_source_events": _ids(rows, ("sport", "event_id")),
        "identified_source_sport_model_arms": _ids(rows, ("sport", "model")),
        "admitted_rows": len(admitted),
        "admitted_events": _ids(admitted, ("sport", "event_id")),
        "admitted_sport_model_arms": _ids(admitted, ("sport", "model")),
        "source_status_counts": dict(sorted(Counter(r[prefix+"status"] for r in rows).items())),
        "reason_counts_nonexclusive": dict(sorted(reasons.items())),
        "reported_push_source_rows_unvalidated": sum(r.get("source_grade") == "P" for r in rows),
        "strict_verified_push_or_tied_event_model_rows": sum(
            "PUSH_OR_TIED_FINAL_EXCLUDED_FROM_BINARY_LOSSES" in r["reasons"] for r in rows
        ),
    }


def _csv_value(x):
    if isinstance(x, (list, dict, tuple)):
        return json.dumps(x, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return x


def _read_reviewed_table(path):
    if Path(path).resolve(strict=True) != REVIEWED_TABLE:
        raise ValueError("FROM_TABLE_REQUIRES_REVIEWED_REPOSITORY_PATH")
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != REVIEWED_TABLE_SHA256:
        raise ValueError("REVIEWED_TABLE_DIGEST_MISMATCH")
    reader = csv.DictReader(io.StringIO(raw.decode("utf8"), newline=""), strict=True)
    fields = reader.fieldnames or []
    if len(set(fields)) != len(fields) or not set(BASE_COLUMNS).issubset(fields):
        raise ValueError("INVALID_CANONICAL_TABLE_SCHEMA")
    rows = list(reader)
    for r in rows:
        if None in r or None in r.values() or r["status"] == "ADMITTED":
            raise ValueError("DERIVED_TABLE_CANNOT_ADMIT_STRICT_OBSERVATIONS")
        r["source_index"] = int(r["source_index"])
        for key in ("reasons", "diagnostic_reasons"):
            r[key] = json.loads(r[key])
            if not isinstance(r[key], list) or not all(isinstance(s, str) for s in r[key]):
                raise ValueError("INVALID_CANONICAL_REASONS")
        if r["diagnostic_status"] == "ADMITTED":
            if r["diagnostic_cohort"] != "historical-snapshot" or r["diagnostic_outcome"] not in ("0", "1"):
                raise ValueError("INVALID_DIAGNOSTIC_COHORT_OR_OUTCOME")
            r["diagnostic_outcome"] = int(r["diagnostic_outcome"])
            for key in ("diagnostic_p_model", "diagnostic_p_market"):
                x = float(r[key])
                if not math.isfinite(x) or not 0 <= x <= 1:
                    raise ValueError("INVALID_REVIEWED_TABLE_PROBABILITY")
                r[key] = x
    return [rescope_reviewed_parent(r) for r in rows], raw


def evaluate(paths, output, *, cohort="same-cutoff", book=None, from_table=None):
    if cohort not in COHORTS:
        raise ValueError("unknown cohort")
    if book is not None and (not isinstance(book, str) or not book.strip()):
        raise ValueError("book must be a nonempty provider identity")
    paths = sorted(Path(p).resolve(strict=True) for p in paths)
    if len(set(paths)) != len(paths) or (not paths and from_table is None):
        raise ValueError("supply distinct input paths")
    if from_table is not None and (book is not None or (not paths and cohort != "historical-snapshot") or
                                   any(p.suffix.lower() != ".json" for p in paths)):
        raise ValueError("FROM_TABLE_REQUIRES_HISTORICAL_ONLY_OR_RAW_JSON_EXPORTS_WITH_NO_BOOK_OVERRIDE")
    identities = {str(p): _sha(p) for p in paths}
    exports = [p for p in paths if p.suffix.lower() != ".zip"]
    archives = {identities[str(p)] for p in paths if p.suffix.lower() == ".zip"}
    rows = annotate_diagnostics(build_table(exports, book=book), paths, book=book)
    if any(identities[str(p)] != _sha(p) for p in paths):
        raise ValueError("input bytes changed during evaluation")
    for r in rows:
        digest = r["source_sha256"]
        archive_row = r.get("source") in (None, "RETAINED_HISTORICAL_SNAPSHOT")
        if (digest not in archives if archive_row else identities.get(r["source"]) != digest):
            raise ValueError("row is not bound to a supplied export or archive")
        r["source"] = "sha256:" + digest  # portable across independent filesystem layouts
        sport, eid = _sport(r), r.get("event_id")
        r["source_event_id"] = eid
        if sport and isinstance(eid, str) and eid and eid == eid.strip():
            # The same feed's event ID occurs both with and without the league prefix.
            tail = eid.split(":", 1)[1] if eid.upper().startswith(sport + ":") else eid
            if tail:
                r["event_id"] = sport + ":" + tail
    retained_csv = None
    baseline_hashes = []
    overlap = 0
    if from_table is not None:
        baseline_rows, retained_csv = _read_reviewed_table(from_table)
        identities[str(from_table)] = REVIEWED_TABLE_SHA256
        baseline_hashes = sorted({r[k] for r in baseline_rows for k in
                                  ("source_sha256", "diagnostic_final_source_sha256") if r.get(k)})
        # Replace a baseline row only with the exact original source record.
        # New exports with other hashes are preserved independently for admission.
        fresh = {(r["source_sha256"], r["source_index"]) for r in rows}
        for r in baseline_rows:
            if (r["source_sha256"], r["source_index"]) in fresh:
                overlap += 1
            else:
                rows.append(r)
    rows.sort(key=lambda r: (r["source_sha256"], r["source_index"]))
    prefix = "diagnostic_" if cohort == "historical-snapshot" else ""
    observations = [
        dict(sport=_sport(r), model=r["model"], event_id=r["event_id"], slate=r["slate"],
             **{k: r[prefix+k] for k in ("p_model", "p_market", "outcome")})
        for r in rows if r[prefix+"status"] == "ADMITTED"
    ]
    pool = fit_pool(observations)
    if prefix:
        # fit_pool works on paired losses; do not mislabel the supplied comparator.
        pool["metric"] = "binary Brier(model) minus Brier(retained historical-snapshot no-vig)"
        pool["qualification"] = "RETROSPECTIVE_DIAGNOSTIC_ONLY"
    totals = _counts(rows, prefix)
    per_sport = {}
    for sport in SPORTS:
        counts = _counts([r for r in rows if _sport(r) == sport], prefix)
        counts["scope"] = ("MATCHED_OBSERVATIONS" if counts["admitted_rows"] else
                           "SOURCE_ROWS_NONE_ADMITTED" if counts["source_rows"] else "UNVERIFIED_SCOPE")
        counts["schedule_census"] = None
        per_sport[sport] = counts
    summary = {
        "schema": "sports.cross_sport_evaluation.v2",
        "cohort": cohort,
        "cohort_status": pool["status"],
        "qualification": pool["qualification"],
        "book_filter": book,
        "input_mode": "DERIVED_TABLE_AND_RAW_EXPORTS" if from_table is not None and paths else "REVIEWED_DERIVED_TABLE" if from_table is not None else "SOURCE_EXPORTS_AND_ARCHIVES",
        "source_verification": ("Replayed previously reviewed canonical table bytes. Original source envelopes, "
                                "clocks and finals are not reverified by the table alone. Any separately supplied "
                                "JSON exports were inspected under the ordinary admission rules." if from_table is not None
                                else "Inspected supplied exports and archives using cohort-specific admission rules."),
        "inputs": sorted(({"name": Path(p).name, "sha256": s} for p, s in identities.items()),
                         key=lambda src: (src["sha256"], src["name"])),
        "counts": totals,
        "per_sport": per_sport,
        "unrecognized_sport_rows": sum(_sport(r) not in SPORTS for r in rows),
        "forecast_unit": "One admitted event-model decisive binary full-game winner, oriented home. One unit of event weight is shared across its admitted models.",
        "scope_limit": "Census covers the supplied exports only; absent sports and dates are unverified, not verified empty.",
        "cohort_boundary": ("Frozen model against authenticated same-cutoff no-vig only." if not prefix else
                            "Diagnostic archived snapshot comparator only; not authenticated as same-cutoff or closing, and not prospective."),
        "settlement": "Only decisive outcomes enter binary losses. Refusal reasons and source grades retain pushes/ties and unsupported products.",
        "pool": pool,
    }
    if retained_csv is not None:
        summary["original_input_sha256_from_table"] = baseline_hashes
        summary["baseline_rows_replaced_by_raw_export"] = overlap
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)  # Never overwrite a retained report.
    table_path = output/"evaluation.csv"
    if retained_csv is not None:
        # Preserve the frozen input hash and original source rows. The emitted
        # table is always a successor with current admission decisions.
        summary["reviewed_parent_table_sha256"] = hashlib.sha256(retained_csv).hexdigest()
    fields = [*BASE_COLUMNS, *sorted({k for r in rows for k in r} - set(BASE_COLUMNS))]
    with table_path.open("x", newline="", encoding="utf8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for r in rows:
            writer.writerow({k: _csv_value(v) for k, v in r.items()})
    summary["table"] = {"file": table_path.name, "rows": len(rows), "sha256": _sha(table_path)}
    with (output/"summary.json").open("x", encoding="utf8") as f:
        json.dump(summary, f, sort_keys=True, indent=2, allow_nan=False)
        f.write("\n")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path, metavar="EXPORT")
    parser.add_argument("--output", required=True, type=Path, help="New report directory (must not already exist)")
    parser.add_argument("--cohort", choices=COHORTS, default="same-cutoff")
    parser.add_argument("--from-table", type=Path, help="Replay hash-pinned historical observations; strict scoring additionally requires raw JSON exports")
    parser.add_argument("--book", help="Predeclared bookmaker filter")
    parser.add_argument("--weekly-baseline", action="store_true", help="Build one cross-sport price movement and forecasting scorecard, without altering immutable v1 outputs")
    parser.add_argument("--clv-evidence", type=Path, action="append", default=[], help="Optional independently reviewed exact entry/closing evidence file; never self-enrolled")
    args = parser.parse_args(argv)
    try:
        if args.weekly_baseline:
            if args.cohort != "same-cutoff":
                raise ValueError("weekly mode keeps named cohorts separate in a single report")
            from pipelines.cards.cross_sport_scorecard import weekly_baseline
            report = weekly_baseline(args.paths,args.output,from_table=args.from_table,book=args.book,clv_evidence=args.clv_evidence)
            print(json.dumps({"table_rows":report["artifacts"]["evaluation.csv"]["rows"],
                              "pooled_clv_pp":report["primary"]["pooled_clv_pp"],"report":str(args.output/"summary.json")}))
            return
        if args.clv_evidence:
            raise ValueError("--clv-evidence requires --weekly-baseline")
        summary = evaluate(args.paths, args.output, cohort=args.cohort, book=args.book, from_table=args.from_table)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.exit(2, f"cross_sport_evaluation: {exc}\n")
    print(json.dumps({"cohort": summary["cohort"], "status": summary["cohort_status"],
                      "admitted_events": summary["counts"]["admitted_events"],
                      "pooled_delta": summary["pool"]["pooled_delta"],
                      "summary": str(args.output/"summary.json")}, allow_nan=False))


if __name__ == "__main__":
    main()
