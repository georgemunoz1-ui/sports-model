"""Run independent public source captures, or check a saved scan, without running a forecast."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).parent
STAGES = {"schedule": "capture_source_schedules", "specialists": "capture_specialist_boards",
          "books": "capture_public_book_board"}


def digest(f):
    return sha256(f.read_bytes()).hexdigest()


def inventory(folder, day, stages=STAGES):
    summary = {"date_et": str(day), "stages": {}, "forecast_input": False, "action_authority": False,
               "schedule_complete": None, "close_verified": False}
    for label in stages:
        name = STAGES[label]
        path = folder/label/"report.json"
        try:
            report = json.loads(path.read_bytes())
            if report["forecast_input"] is not False:
                raise ValueError("unexpected purpose")
            counts = Counter()
            for rec in report["sources" if label == "schedule" else "pages"]:
                if rec.get("date_et", report.get("date_et")) != str(day):
                    raise ValueError("unexpected sample date")
                for receipt in (rec,rec.get("schedule", {})):
                    if receipt.get("file"):
                        raw = path.parent/receipt["file"]
                        if raw.resolve().parent != path.parent.resolve() or digest(raw) != receipt["sha256"]:
                            raise ValueError("source bytes changed")
                counts[rec["status"]] += 1
            if not counts:
                raise ValueError("empty stage")
            matches = digest(HERE/(name+".py")) == report["parser_sha256"]
            if label == "specialists":
                expected = {"scripts."+n:digest(HERE/(n+".py")) for n in
                            ("source_scoresandodds","source_alt_books","source_bettingpros","source_bettingpros_mls")}
                matches = matches and report.get("parsers") == expected
            summary["stages"][label] = dict(pages=dict(counts), report_sha256=digest(path),
                                             parser_matches=matches)
        except (OSError, KeyError, ValueError, TypeError) as exc:
            summary["stages"][label] = {"error": str(exc)[:200]}
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--date", type=date.fromisoformat, required=True, help="US Eastern sample date")
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--verify", action="store_true", help="Read only. Recheck raw files and derivative hashes.")
    ap.add_argument("--stages", nargs="+", choices=list(STAGES), default=list(STAGES))
    args = ap.parse_args()
    root = args.output
    if not args.verify:
        root.mkdir(parents=True, exist_ok=False)
        def collect(label):
            name = STAGES[label]
            cmd = [sys.executable, str(HERE/(name+".py")), "--date", str(args.date), "--output", str(root/label)]
            if label == "books":
                cmd.append("--first-half")
            rc = subprocess.run(cmd, check=False).returncode
            if rc not in (0,2):
                raise RuntimeError("SOURCE_WORKER_FAILURE_" + label)
        # Separate publishers, separate output paths. Requests to each host remain serial.
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(collect, dict.fromkeys(args.stages)))
    report = inventory(root, args.date, args.stages)
    manifest = root/"scan.json"
    if args.verify:
        if json.loads(manifest.read_bytes()) != report or any("error" in s or not s["parser_matches"] for s in report["stages"].values()):
            raise ValueError("Source scan verification failed")
    else:
        with manifest.open("x") as f:
            json.dump(report, f, indent=2, sort_keys=True)
    print(json.dumps(report, indent=2))
    if args.verify:
        return 0
    return 2 if any("error" in s or set(s["pages"]) != {"PARSED"} for s in report["stages"].values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
