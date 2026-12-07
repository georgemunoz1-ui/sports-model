"""Rebuild a diagnostic forecast review from a native card and optional as-of input packet."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipelines.cards.forecast_review import write_review

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("card", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--context", type=Path)
    parser.add_argument("--phase", choices=("pregame", "live"), default="pregame")
    args = parser.parse_args()
    write_review(
        json.loads(args.card.read_bytes()),
        args.output,
        context_path=args.context,
        phase=args.phase,
        source_root=args.card.parent,
    )
