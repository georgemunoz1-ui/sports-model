"""Fit an NBA/NHL research candidate to retained pregame observations and verified finals."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from models.common.discrete_research import writer_clock
from models.current.availability import fit, put, retain_training_history


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", required=True, type=Path, help="JSON array of event packets, cutoffs, final observations and raw final references")
    parser.add_argument("--league", required=True, choices=["nba","nhl"])
    parser.add_argument("--output", required=True, type=Path, help="Content-addressed research fit directory")
    args = parser.parse_args()
    history = json.loads(args.history.read_bytes())
    trained = fit(args.history.parent,history,args.league,writer_clock())
    args.output.mkdir(parents=True,exist_ok=False)
    retain_training_history(args.history.parent,args.output,history)
    print(json.dumps(put(args.output,trained),sort_keys=True))


if __name__ == "__main__":
    main()
