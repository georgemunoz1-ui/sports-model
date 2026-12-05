"""Freeze verified pretip CBB score laws and issue the previously fitted total challenger."""
import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from models.common import discrete_research as D
from research.cbb_totals_followup import predict

SCOPE = "NATIVE_CBB_RESIDUAL"
NATIVE_CODE = "7efcddbba8d7b5fcc410cb6c4120be1fce44c522"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def freeze(run, total_fit):
    card_path = run / "forecast/card.json"
    card = read(card_path)
    check = read(run / "verification.json")
    model = read(total_fit)
    checkout = run / "native"
    if subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"], text=True).strip() != NATIVE_CODE:
        raise ValueError("Native CBB checkout differs from the workflow pin")
    script = "scripts/cbb_shadow.py"
    pinned = subprocess.check_output(["git", "-C", checkout, "show", NATIVE_CODE + ":" + script])
    if sha(checkout / script) != card["model"]["code_sha256"] or pinned != (checkout / script).read_bytes():
        raise ValueError("Native model source bytes differ from the parent and checkout")
    capture = read(run / "reconciliation/coverage.json")
    manifest = run / "model-inputs/manifest.json"
    reconciliation = run / "reconciliation/manifest.json"
    cov = {r["event_id"]: r for r in capture["events"]}
    source_ids = [r["event_id"] for r in card["forecasts"]]
    if (card["schema"] != "sports.cbb.shadow_card.v1" or card["market_input"] is not False
            or card["canonical_registration"] is not False or card["action_authority"] is not False
            or check["status"] != "PASS" or check["card_sha256"] != sha(card_path)
            or card["input_manifest_sha256"] != sha(manifest)
            or card["reconciliation_manifest_sha256"] != sha(reconciliation)
            or card["reconciliation_coverage_sha256"] != sha(run / "reconciliation/coverage.json")
            or set(cov) != set(source_ids) or len(set(source_ids)) != card["scheduled"]):
        raise ValueError("Native evidence, scope or verification mismatch")
    if not (D.stamp(model["created_at_utc"]) <= D.stamp(card["as_of_utc"])
            <= D.stamp(card["generated_at_utc"])):
        raise ValueError("Parent cutoff preceded fit or writer-clock chronology is invalid")

    rows = []
    for row in card["forecasts"]:
        event = row["event_id"]
        checked = cov[event]
        base = {key: row[key] for key in ("event_id", "home_team", "away_team", "start_time_utc")}
        base.update(home_id=checked["home_id"], away_id=checked["away_id"], status=row["forecast_status"],
                    forecast_at_utc=card["generated_at_utc"], forecast_cutoff=card["as_of_utc"],
                    native_row_sha256=D.digest(row))
        if row["forecast_status"] == "UNAVAILABLE":
            rows.append(dict(base, reason=row["reason"]))
            continue
        if row["forecast_status"] != "FORECAST_GENERATED":
            raise ValueError("Unknown native forecast disposition")
        snapshot = row["model_input_snapshot"]
        if (snapshot["h"], snapshot["a"]) != (base["home_id"], base["away_id"]):
            raise ValueError("Cross-source home/away mismatch for " + event)
        if row["pregame_cutoff_utc"] != row["schedule_reconciliation"]["pregame_cutoff_utc"]:
            raise ValueError("Parent reconciliation cutoff mismatch for " + event)
        law = row["distributions"]["total"]
        challenger = predict(model, {**law, "league": "cbb", "product": "total", "cohort": SCOPE,
                                     "timing": "PRE_START", "market_input": False,
                                     "event_id": event, "start_time_utc": base["start_time_utc"],
                                     "forecast_at_utc": base["forecast_at_utc"], "forecast_cutoff": base["forecast_cutoff"],
                                     "model_id": row["model_id"], "settlement": row["settlement"],
                                     "forecast_sha256": D.digest(law)})
        base.update({k: row[k] for k in ("model_id", "settlement", "distributions",
                                          "distribution_input_sha256", "simulation", "pregame_cutoff_utc")})
        base.update(challenger_total=challenger, schedule_reconciliation=row["schedule_reconciliation"])
        rows.append(base)
    eligible = [r for r in rows if r["status"] == "FORECAST_GENERATED"]
    draws = sum(r["simulation"]["n"] for r in eligible)
    created = D.writer_clock()
    if not eligible or len(eligible) != check["forecasts_replayed"] or draws != check["paired_draws_replayed"]:
        raise ValueError("Eligible forecasts or draw count failed verification")
    if any(D.stamp(created) >= min(D.stamp(r[k]) for k in ("start_time_utc", "pregame_cutoff_utc")) for r in eligible):
        raise ValueError("Cannot freeze a post-start panel")
    return dict(schema="sports.cbb.forward_pregame_panel.v1", date=card["date"], created_at_utc=created,
                forecast_at_utc=card["generated_at_utc"], forecast_cutoff=card["as_of_utc"],
                market_input=False, action_authority=False, canonical_registration=False,
                status="UNREGISTERED_RESEARCH", cohort=SCOPE, native_code_commit=NATIVE_CODE,
                model_id=card["model"]["model_id"], settlement=model["scope"]["settlement"],
                model_state_sha256=card["state_sha256"], native_card_sha256=sha(card_path),
                input_manifest_sha256=sha(manifest), reconciliation_manifest_sha256=sha(reconciliation),
                verification_sha256=sha(run / "verification.json"), verification=check,
                total_calibrator_sha256=sha(total_fit), total_calibrator_artifact_sha256=model["artifact_sha256"],
                scheduled=len(rows), eligible=len(eligible), exclusions=dict(Counter(
                    r["reason"] for r in rows if r["status"] == "UNAVAILABLE")), rows=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--total-fit", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    value = freeze(args.run, args.total_fit)
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    with args.output.open("xb") as out:
        out.write(gzip.compress(payload, mtime=0))
    print(json.dumps(dict(eligible=value["eligible"], scheduled=value["scheduled"], sha256=sha(args.output))))
