"""Replay the archived CBB probability laws and exact-line ATS comparison."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys


HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2] / "scripts"


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=HERE / "cbb_replay_inputs.json.gz")
    parser.add_argument("--output-dir", required=True, type=Path, help="New directory for this replay")
    args = parser.parse_args()
    source = json.loads((HERE / "cbb_evidence.json").read_text())
    packed = args.input.read_bytes()
    if hashlib.sha256(packed).hexdigest() != source["derived_input_sha256"]:
        raise ValueError("Input bytes differ from the reviewed CBB replay")
    payload = json.loads(gzip.decompress(packed))
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=False)
    for name, value in payload.items():
        write_json(out / f"{name}.json", value)
    ats_cli = [sys.executable, str(SCRIPTS / "cross_sport_distribution_research.py")]
    evaluation_path = out / "ats_result.json"
    subprocess.run([*ats_cli, "evaluate-ats", "--input", out / "ats_input.json",
                    "--output", evaluation_path], check=True)
    group, = json.loads(evaluation_path.read_text())["reports"]
    expected = {row["event_id"]: row for row in group["holdout_quotes"]}
    result_fields = {"actual_home_margin", "final_status", "result_available_at", "result_available_at_utc",
                     "result_source_sha256"}
    pregame = [{k: v for k, v in row.items() if k not in result_fields}
               for row in payload["ats_input"]["rows"] if row["event_id"] in expected]
    write_json(out / "ats_apply_input.json", {"model": group["calibrator"], "rows": pregame})
    subprocess.run([*ats_cli, "apply-ats", "--input", out / "ats_apply_input.json",
                    "--output", out / "ats_apply_result.json"], check=True)
    quotes = json.loads((out / "ats_apply_result.json").read_text())["quotes"]
    keys = ("p_home_win", "p_push", "p_home_loss")
    by_event = {row["event_id"]: row for row in quotes}
    if len(quotes) != len(expected) or set(by_event) != set(expected):
        raise ValueError("Apply and evaluation covered different games")
    for event, quote in by_event.items():
        if any(quote[key] != expected[event][key] for key in keys):
            raise ValueError(f"Different probability triple for {event}")
        if (quote["calibrator_existed_at_forecast_cutoff"] or quote["calibrator_existed_at_quote_decision"]
                or expected[event]["calibrator_existed_at_forecast_cutoff"]):
            raise ValueError(f"Unexpected prospective status for the retrospective replay of {event}")
    check = {"matched_probability_triples": len(by_event), "values_compared": len(by_event) * len(keys),
             "calibrator_existed_at_forecast_count": 0, "calibrator_existed_at_quote_decision_count": 0,
             "created_at_utc": group["calibrator"]["created_at_utc"],
             "procedure_sha256": group["calibrator"]["procedure_sha256"]}
    write_json(out / "ats_apply_comparison.json", check)
    for product in ("margin", "total"):
        subprocess.run([sys.executable, SCRIPTS / "run_total_recalibration.py",
                        "--training", out / f"{product}_training.json",
                        "--evaluation", out / f"{product}_evaluation.json",
                        "--output", out / f"{product}_result.json"], check=True)


if __name__ == "__main__":
    main()
