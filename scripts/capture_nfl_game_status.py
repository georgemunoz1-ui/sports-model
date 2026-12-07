"""Capture a new official weekly NFL report edition before native package construction."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.nfl_official_status import issued_at, retain


def capture(season, week, output):
    if season < 2000 or not 1 <= week <= 18:
        raise ValueError("NFL_REGULAR_SEASON_WEEK_REQUIRED")
    url = f"https://www.nfl.com/news/nfl-week-{week}-injury-report-{season}-season"
    requested = datetime.now(timezone.utc).isoformat()
    with urlopen(Request(url, headers={"User-Agent": "sports-model/research"}), timeout=30) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("NFL_OFFICIAL_REPORT_RESPONSE")
        raw = response.read()
    fetched = datetime.now(timezone.utc).isoformat()
    output.mkdir(parents=True, exist_ok=False)
    source = retain(output, raw)
    receipt = dict(url=url, start_utc=requested, fetched_utc=fetched, status=200, sha256=source["sha256"])
    evidence = retain(output, json.dumps(receipt, sort_keys=True).encode())
    with (output / "manifest.json").open("x") as fh:
        json.dump({"source": source, "receipt": evidence}, fh, sort_keys=True)
    issued_at(raw)  # Preserve an unrecognized edition for audit, then refuse it.


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", type=int, required=True)
    parser.add_argument("--week", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    capture(args.season, args.week, args.output)
