"""Rebuild NBA window-reference display ranges from retained support, without sampling."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from models.nba.discrete_quantiles import QUANTILE_METHOD, score_quantiles


def reference_ranges(pairs, support_hash):
    """Use original home/away pairs, preserving multiplicity across history windows."""
    z = np.asarray(pairs)
    # Raw byte hashes do not encode array shape, signedness or endianness.
    if z.ndim != 2 or z.shape[1] != 2 or not len(z) or z.dtype.str != "<i4":
        raise ValueError("Invalid NBA reference score pairs")
    if hashlib.sha256(z.tobytes()).hexdigest() != support_hash:
        raise ValueError("NBA reference support hash mismatch")
    if (z < 0).any() or (z[:, 0] == z[:, 1]).any():
        raise ValueError("Invalid NBA final score")
    home, away = z.astype(np.int64, copy=False).T

    def interval(values):
        q = score_quantiles(values, (5, 95))
        return [q["0.05"], q["0.95"]]

    return {"M90": interval(home - away), "T90": interval(home + away)}


def corrected_board(rows, runs, directory):
    """Rebind each retained NBA row to its exact source. Keep other arms intact."""
    arm = "nba.window.reference.v1"
    pending = {r["id"]: r for r in runs}
    if not pending or len(pending) != len(runs):
        raise ValueError("Missing or duplicate NBA runs")
    result = []
    for row in rows:
        if row["arm"] != arm:
            result.append(row)
            continue
        run = pending.pop(row["id"], None)
        if not run or run["model"] != arm or run["draw_hash"] != row["proof"] or any(
            row[k] != run[k] for k in ("home", "away", "seed", "issued")
        ):
            raise ValueError("NBA reference identity mismatch")
        path = (directory / run["file"]).resolve()
        if path.parent != directory.resolve():
            raise ValueError("Unexpected reference file location")
        with np.load(path, allow_pickle=False) as data:
            draws = data["draws"]
            if draws.dtype.str != "<i4" or draws.shape != (row["n"], 2) or row["n"] != 100000:
                raise ValueError("Invalid NBA reference draw array")
            if hashlib.sha256(draws.tobytes()).hexdigest() != row["proof"]:
                raise ValueError("NBA reference draw hash mismatch")
            intervals = reference_ranges(data["pairs"], run["support_hash"])
        result.append({**row, **intervals})
    if pending:
        raise ValueError("Unmatched NBA reference runs")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument("runs", type=Path, help="NBA run index beside its retained npz files")
    parser.add_argument("output", type=Path, help="New research report path")
    args = parser.parse_args(argv)
    board, runs = args.board.read_bytes(), args.runs.read_bytes()
    rows = corrected_board(json.loads(board), json.loads(runs), args.runs.parent)
    report = dict(schema="nba.reference_ranges.v2", quantile_method=QUANTILE_METHOD,
                  percentiles=[5, 95], source="retained_pair_counts",
                  parent_sha256=hashlib.sha256(board).hexdigest(),
                  runs_sha256=hashlib.sha256(runs).hexdigest(),
                  research_only=True, action_authority=False, rows=rows)
    payload = json.dumps(report, indent=2, allow_nan=False)
    with args.output.open("x", encoding="utf-8") as out:
        out.write(payload + "\n")


if __name__ == "__main__":
    main()
