"""Compare retained Dec 6 local rows with the original GitHub Actions archive. Read only."""
import argparse
from collections import Counter
import csv
import gzip
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.compare_archived_forecasts import compare, require

FIXTURES = ROOT / "tests" / "fixtures"
CENSUS_HASH = "ea96e97bb2220a5da47d4f82b240080d7856e24931efe428eb85346f73586056"
HOSTED_HASH = "c4b3f9c0bc5c4ec4c88a1a99259693187facdcfb48e8d1d8b33acfb65c71ca7a"
BOARD_PINS = {
    "board/games.csv": "831900dd1598e7774395242955d18a67f53f79f5ce8055e100e9481f13023272",
    "board/contracts.csv": "87e979d2fe4a2a79dcd9bc8aabab208f5b9337451b6344c207f4b84040f405d8",
}


def board_bytes(archive):
    records = {}
    with ZipFile(archive) as z:
        for name, pin in BOARD_PINS.items():
            require(z.namelist().count(name) == 1, "MISSING_OR_DUPLICATE_BOARD_MEMBER")
            data = z.read(name)
            require(sha256(data).hexdigest() == pin, f"LOCAL_BOARD_DIGEST:{name}")
            records[name] = data
    return records


def contract_counts(data):
    declared = missing = 0
    example = []
    for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig"))):
        counts = [row[key] for key in ("wins", "pushes", "losses")]
        if not row["n"]:
            require(not any(counts), "SETTLEMENT_COUNTS_WITHOUT_DENOMINATOR")
            missing += 1
            continue
        w, p, l = map(int, counts)
        n = int(row["n"])
        require(min(w, p, l) >= 0 and w + p + l == n == 100_000, "FROZEN_DRAW_SETTLEMENT_COUNT")
        declared += 1
        if (row["event"], row["market"], row["side"]) == ("CBB:401912217", "TOTAL", "over"):
            require(float(row["line"]) == 151.5 and p == 0 and w == 49_951
                    and math.isclose(float(row["law_win"]), .5008896797153024, abs_tol=1e-12, rel_tol=0),
                    "AMERICAN_UCF_FROZEN_TOTAL")
            example.append({"event": row["event"], "side": "OVER", "line": 151.5,
                            "exact_win": float(row["law_win"]), "sample_win": w / n,
                            "wins": w, "pushes": p, "losses": l, "draws": n})
    require((declared, missing, len(example)) == (375, 42, 1), "ARCHIVED_CONTRACT_CENSUS")
    return {"rows_with_declared_draws": declared, "rows_without_declared_draws": missing,
            "american_ucf": example[0]}


def replay(hosted_archive):
    census_bytes = gzip.decompress((FIXTURES / "dec06_source_census.csv.gz").read_bytes())
    require(sha256(census_bytes).hexdigest() == CENSUS_HASH, "CENSUS_DIGEST")
    members = board_bytes(FIXTURES / "dec06_nfl_total_sources.zip")
    with TemporaryDirectory() as tmp:
        census = Path(tmp) / "census.csv"
        census.write_bytes(census_bytes)
        local = Path(tmp) / "games.csv"
        local.write_bytes(members["board/games.csv"])
        result = compare(census, local, hosted_archive, HOSTED_HASH)
    require(result["date"] == "2026-12-06" and result["fixtures"] == 69 and not result["source_ids_outside_census"]
            and result["coverage"] == {"BOTH": 23, "LOCAL_ONLY": 39, "OUTSIDE_SCOPE": 7}, "ARCHIVED_COVERAGE")
    paired = [r for r in result["events"] if r["coverage"] == "BOTH"]
    parity = Counter(r["winner_probability_parity"] for r in paired)
    require(parity == {"LINEAGE_INCOMPLETE": 23} and
            all(r["home_probability_delta_hosted_minus_local"] == 0 for r in paired), "ARCHIVED_WINNER_PARITY")
    murray = [entry for r in paired if r["event_id"] == "CBB:401920311" for entry in r["contract_comparisons"]
              if entry["product"] == "margin"]
    require(len(murray) == 1 and murray[0]["status"] == "SIDE_AND_THRESHOLD_SPLIT"
            and (murray[0]["local_side"], murray[0]["local_line_home_or_total"]) == ("AWAY", 9.5)
            and (murray[0]["hosted_side"], murray[0]["hosted_line_home_or_total"]) == ("HOME", 10.5),
            "ARCHIVED_MURRAY_STATE_SPLIT")
    result["frozen_assertions"] = {"passed": True, "local_member_sha256": BOARD_PINS,
                                   "matching_home_probabilities": len(paired), "fully_bound_winner_pairs": 0,
                                   "murray_state_spread": murray[0],
                                   **contract_counts(members["board/contracts.csv"])}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hosted-archive", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="New JSON file")
    args = parser.parse_args()
    result = replay(args.hosted_archive)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(result, out, indent=2, sort_keys=True, allow_nan=False)
        out.write("\n")
    print(json.dumps({"coverage": result["coverage"], **result["frozen_assertions"]}, sort_keys=True))
