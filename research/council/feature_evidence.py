"""Read-only audit of field declarations against independently pinned inference traces."""
import argparse
import csv
import datetime as dt
import io
import json
import re
from pathlib import Path

if __package__:
    from .verification import SHA, canonical, check, clock, finite, parse, rebuild, schema
else:
    from verification import SHA, canonical, check, clock, finite, parse, rebuild, schema

ROOT = Path(__file__).resolve().parents[2]
MAP = ROOT / "docs/feature-map"
NFL = "nfl.integrated_context.qb.v1.research"
# An explicit model and group allowlist prevents same-name, sibling-arm and cross-sport credit.
GROUPS = {
    ("NFL", NFL): {"NFL team, weather and venue", "Quarterback"},
    ("WNBA", "wnba.rs.ff7_logit_ridge.v1_0.shadow"): {"WNBA regular season"},
    ("FBS", "cfb.fbs.elo_form_logit_ridge.v1_0.shadow"): {"Selected FBS vector"},
    ("MLB", "mlb.v13.current_input.research.v1"): {"Starting pitcher state", "Run environment"},
}


def declarations():
    fields = {}
    for group in parse((MAP / "fields.json").read_bytes()):
        for name in group["names"]:
            key = (group["label"], name)
            check(key not in fields, "ambiguous feature declaration")
            fields[key] = group
    return fields


def digest(value):
    check(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "invalid feature digest")
    return value


def native_nfl(doc):
    """Use the selected winner head only. A fitted column can still lack a usable observation."""
    report, event = doc["capability_report"], doc["event"]
    cutoff = clock(doc["cutoff_utc"])
    reporter = SHA((ROOT / "models/nfl/contextual/capabilities.py").read_bytes())
    check(doc["schema"] == "nfl.integrated_context_forecast.v1" and doc["selected_arm"] == "qb"
          and doc["mode"] == "research_pregame" and doc["market_input"] is False
          and doc["action_authority"] is False and doc["research_only"] is True
          and report["schema"] == "nfl.capabilities.v1"
          and report["reporter_sha256"] == doc["code_hashes"]["capabilities.py"] == reporter
          and report["model_id"] == doc["model_id"] == NFL
          and report["event_id"] == event["event_id"] and report["cutoff_utc"] == doc["cutoff_utc"]
          and cutoff <= dt.datetime.now(dt.UTC) and cutoff < clock(event["start_time_utc"]),
          "wrong NFL model, reporter, event or clock")
    model_hash = digest(doc["model_artifact_sha256"])
    fields = declarations()
    keys = {name: (label, name) for label, name in fields if label in GROUPS["NFL", NFL]}
    terms = doc["contribution_trace"]["home_win"]
    rows = {}
    for row in report["rows"]:
        name = row["feature"]
        check(name not in rows, "duplicate capability")
        rows[name] = row
    check(terms.keys() <= doc["features"].keys() and terms.keys() == {n for n, r in rows.items() if r["active_in_run"] is True}
          and terms.keys() <= keys.keys() and len(terms) == report["active_matrix_features"],
          "unmapped or incomplete NFL trace")
    results = {}
    for name, term in terms.items():
        row, value = rows[name], doc["features"][name]
        lineage = row["lineage"]
        check(row["implemented"] is True and row["fitted_artifact_available"] is True
              and row["pregame_eligible"] is True and row["exclusion_reason"] is None
              and row["contribution_method"] == "exact_centered_linear_term"
              and row["contribution_units"]["home_win"] == "log_odds"
              and finite(term) and canonical(row["contribution"]["home_win"]) == canonical(term)
              and lineage["model_artifact_sha256"] == model_hash
              and lineage["feature_value_sha256"] == SHA(canonical(value))
              and canonical(row["raw_value"]) == canonical(value), "invalid NFL feature trace " + name)
        age = row["source_age_seconds"]
        if row["value_status"] == "imputed" or not finite(value):
            status = "IMPUTED_OR_NULL"
        elif name in doc["feature_coverage"]["missingness_indicators"]:
            status = "MISSINGNESS_INDICATOR"
        elif row["value_status"] != "derived" or row["source_available"] is not True:
            status = "UNVERIFIED_SOURCE"
        elif row["source_fresh"] is not True or not finite(age) or not 0 <= age <= (
                21600 if row["feature_group"] == "weather" else 86400):
            status = "CHECK_SOURCE_CLOCK"
        else:
            digest(lineage["source_sha256"])
            status = "VERIFIED" if term != 0 else "ZERO_TERM"
        results[keys[name], "winner_non_tie"] = status
    # The contextual runner also prepares values for sibling arms. Presence is not use.
    for key in fields:
        if key[0] in {"Travel and body clock", "Position availability and missingness"} and key[1] in doc["features"]:
            results[key, "winner_non_tie"] = "PRESENT_ONLY"
    return results


def verify_trace(raw, fixture, arm, revision):
    """Return only citations earned by this forecast. No packet-supplied declaration index."""
    doc = parse(raw)
    eid, model = fixture["event_id"], arm["name"]
    league = eid.split(":")[0]
    groups = GROUPS.get((league, model))
    check(groups and arm["role"] == "control", "unsupported feature contract")
    if model == NFL:
        results = native_nfl(doc)
        event = doc["event"]
        check(eid == "NFL:" + event["event_id"] and event["home_team"] == fixture["home_id"]
              and event["away_team"] == fixture["away_id"]
              and clock(event["start_time_utc"]) == clock(fixture["start_utc"])
              and clock(doc["cutoff_utc"]) == clock(arm["cutoff"])
              and arm["products"] == ["winner_non_tie"]
              and canonical(doc["prediction"]["home_win"]) == canonical(arm["ph"]),
              "NFL trace does not match control")
    else:
        schema(doc, "schema revision map_sha256 event_id model forecast_sha256 state_sha256 cutoff rows", "feature trace")
        check(doc["schema"] == "council.consumption.v1" and doc["revision"] == revision
              and doc["map_sha256"] == SHA((MAP / "fields.json").read_bytes())
              and doc["event_id"] == eid and doc["model"] == model and doc["forecast_sha256"] == arm["proof"]
              and doc["cutoff"] == arm["cutoff"] and type(doc["rows"]) is list and doc["rows"],
              "unbound feature trace")
        digest(doc["state_sha256"])
        fields, results = declarations(), {}
        for row in doc["rows"]:
            schema(row, "group name product observed retrieved source_sha256 value value_sha256 "
                        "status active term", "consumed feature")
            key, product = (row["group"], row["name"]), row["product"]
            check(key in fields and key[0] in groups and fields[key]["role"] in ("predictor", "input")
                  and product in arm["products"] and (key, product) not in results,
                  "unmapped, reused or out-of-scope feature")
            digest(row["source_sha256"])
            check(clock(row["observed"]) <= clock(row["retrieved"]) <= clock(arm["cutoff"])
                  and row["active"] is True and row["status"] in ("observed", "derived")
                  and finite(row["value"]) and finite(row["term"])
                  and SHA(canonical(row["value"])) == row["value_sha256"], "invalid consumption or clock")
            results[key, product] = "VERIFIED" if row["term"] != 0 else "ZERO_TERM"
    return [dict(group=g, name=n, product=p, status=v) for ((g, n), p), v in sorted(results.items())]


def audit(traces):
    """Each trace is (file digest, event, model, rows). Never pool a citation across events."""
    fields = declarations()
    seen, present, traced = set(), set(), []
    for pin, eid, model, rows in traces:
        for row in rows:
            key = row["group"], row["name"]
            check(key in fields, "unknown group or field")
            if row["status"] == "PRESENT_ONLY":
                present.add(key)
                continue
            seen.add(key)
            traced.append([*key, row["status"], eid, model, row["product"], pin])
    backlog = []
    for (label, name), group in fields.items():
        if (label, name) in seen:
            continue
        queue = {"benchmark": "MARKET_FIREWALL", "live": "LIVE_CLOCK", "evidence": "LINEAGE",
                 "fact": "VERIFY_FACT", "observation": "VERIFY_TRANSFORM",
                 "scenario": "SCENARIO_ONLY", "parameter": "FIT_CUTOFF"}.get(group["role"], "TRACE_OR_RETIRE")
        backlog.append([label, name, group["role"], "PRESENT_ONLY" if (label, name) in present else "NO_TRACE", queue, "|".join(group["routes"]), group["source"]])
    return sorted(backlog, key=lambda r: (r[4], r[0], r[1])), sorted(traced)


def render(rows, header):
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(header.split())
    writer.writerows(rows)
    return stream.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ("nfl", "authority"):
        parser.add_argument("--" + opt, action="append", nargs=2, metavar=("PATH", "SHA256"), default=[])
    parser.add_argument("--output", type=Path, required=True, help="new directory")
    args = parser.parse_args()
    if not (args.nfl or args.authority):
        parser.error("supply at least one independent evidence pin")
    traces = []
    for path, pin in args.nfl:
        raw = Path(path).read_bytes()
        check(SHA(raw) == pin, "NFL forecast pin mismatch")
        doc = parse(raw)
        rows = [dict(group=g, name=n, product=p, status=v) for ((g, n), p), v in native_nfl(doc).items()]
        traces.append((pin, "NFL:" + doc["event"]["event_id"], NFL, rows))
    for path, pin in args.authority:
        for event in rebuild(path, pin)["events"]:
            for arm in event["arms"]:
                if "consumption" in arm:
                    traces.append((arm["trace_sha256"], event["event_id"], arm["name"], arm["consumption"]))
    backlog, traced = audit(traces)
    args.output.mkdir(parents=True, exist_ok=False)
    for file, data, header in (
            ("no-runtime-evidence.csv", backlog, "group name role evidence queue routes source"),
            ("traced.csv", traced, "group name status event model product trace_sha256")):
        (args.output / file).write_text(render(data, header), encoding="utf-8")
    meta = dict(map_sha256=SHA((MAP / "fields.json").read_bytes()),
                nfl_pins=[p for _, p in args.nfl], authority_pins=[p for _, p in args.authority],
                declarations=len(declarations()), no_runtime_evidence=len(backlog), trace_rows=len(traced))
    (args.output / "scope.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(len(declarations()), "declared,", len(backlog), "without traces,", len(traced), "trace rows")


if __name__ == "__main__":
    main()
