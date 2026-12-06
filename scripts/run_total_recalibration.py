#!/usr/bin/env python3
"""Score league totals or median-preserving signed CBB margin width on later, separate outcomes."""
import argparse
import gzip
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from models.common.total_recalibration import apply_forecast, build_card_calibrator, evaluate, read_game


def load(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt") as handle:
        return json.load(handle)


def archive_sets(directory):
    from scripts.run_distribution_history import distributions

    cohorts = load(directory / "total_cohort.json.gz")
    model = load(directory / "total_empirical.json")
    later = load(directory / "total_frozen_distributions.json.gz")[0]
    earlier = distributions(model, cohorts["calibration"])
    return earlier, later


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--study-dir", type=Path, help="Directory containing a checked-in distribution replay league")
    mode.add_argument("--evaluation", type=Path, help="Later graded rows as a JSON list or gzipped JSON")
    mode.add_argument("--predict", type=Path, help="One pregame law JSON row for opt-in diagnostic prediction")
    parser.add_argument("--calibrator", type=Path, help="Frozen CRPS calibration artifact for --predict")
    parser.add_argument("--training", type=Path, help="Earlier graded rows, omit to score the baseline only")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--calibrator-output", type=Path, help="Optional research-only CDF artifact for the existing card calibration slot")
    args = parser.parse_args()
    if args.predict:
        if not args.calibrator or args.training or args.calibrator_output:
            parser.error("--predict requires --calibrator and a pregame row")
        result = apply_forecast(load(args.predict), load(args.calibrator))
        write(result, args.output)
        return
    if args.calibrator:
        parser.error("--calibrator requires --predict")
    if args.study_dir:
        if args.training:
            parser.error("--study-dir supplies both training and evaluation rows")
        earlier, later = archive_sets(args.study_dir)
        basis = "RECONSTRUCTED_FIXED_PARENT_HISTORY_SIMULATED_TIMESTAMPS"
    else:
        earlier, later = load(args.training) if args.training else [], load(args.evaluation)
        basis = "SUPPLIED_GRADED_FORECAST_ROWS"
    training = [read_game(r) for r in earlier]
    result = evaluate(training, [read_game(r) for r in later])
    if args.calibrator_output:
        model = build_card_calibrator(result, training)
        with args.calibrator_output.open("x") as handle:
            json.dump(model, handle, indent=2, sort_keys=True, allow_nan=False)
            handle.write("\n")
        result["optional_calibrator_artifact_sha256"] = model["artifact_sha256"]
    result["evidence_basis"] = basis
    result["release_decision"] = "RESEARCH_ONLY_NO_DEFAULT_CHANGE"
    write(result, args.output)


def write(result, path):
    output = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if path:
        path.write_text(output)
    else:
        print(output, end="")


if __name__ == "__main__":
    main()
