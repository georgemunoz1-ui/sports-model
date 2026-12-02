"""Run an existing producer with its original arguments and retain the supplemental review."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pipelines.cards.forecast_review import write_review


def main(argv=None):
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("producer", choices=("shared", "nfl"))
    parser.add_argument("--forecast-review-input", type=Path)
    opts, native_args = parser.parse_known_args(argv)
    nfl = opts.producer == "nfl"
    reader = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    reader.add_argument(
        "--output" if nfl else "--output-dir",
        dest="out",
        type=Path,
        default=Path("output"),
    )
    reader.add_argument("--mode")
    flags, _ = reader.parse_known_args(native_args)

    def cards():
        return (
            set(flags.out.glob("*/selection_source_card.json"))
            if nfl
            else {p for p in [flags.out / "diagnostic_card.json"] if p.is_file()}
        )

    before = cards()
    script = "run_nfl_integrated.py" if nfl else "generate_card_force.py"
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / script), *native_args]
    )
    if result.returncode in (0, 2):
        for card in sorted(cards() - before):
            write_review(
                json.loads(card.read_bytes()),
                card.with_name("forecast_review.json"),
                context_path=opts.forecast_review_input,
                phase="live" if flags.mode == "live" else "pregame",
            )
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
