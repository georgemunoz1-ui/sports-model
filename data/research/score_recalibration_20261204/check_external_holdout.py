"""Reproduce the external winner admission count using the original review bundle."""
import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
from zipfile import ZipFile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("repo", type=Path, help="model repository containing the rolling scorer")
parser.add_argument("archive", type=Path, help="December 4 end-of-night review ZIP")
args = parser.parse_args()
sys.path.insert(0, str(args.repo.resolve()))
from scripts.rolling_external_review import external_ml_holdout

prefix = "request_snapshot/"
with ZipFile(args.archive) as z:
    def table(name):
        source = z.read(prefix + name + ".csv").decode("utf-8-sig")
        return list(csv.DictReader(io.StringIO(source)))

    fixtures = {r["event_id"]: r for r in table("full_fixture_review")}
    models = {(r["cohort"], r["event_id"]): r["model_id"] for r in table("all_main_contract_grades")
              if r["market"] == "ML" and r["side"] == "HOME"}
    comparisons = table("external_winner_comparisons")
    input_sha256 = hashlib.sha256(z.read(prefix + "external_winner_comparisons.csv")).hexdigest()

rows = []
for r in comparisons:
    game = fixtures[r["event_id"]]
    rows.append(dict(league=r["league"], scope=r["cohort"], cohort=r["cohort"],
                     event=r["event_id"], slate="2026-12-04", market="moneyline", line=None,
                     side="home", grade="W" if int(r["y"]) else "L", p=float(r["home_p"]),
                     model=models.get((r["cohort"], r["event_id"])),
                     final_status=game["final_status"], start=game["scheduled_start_utc"],
                     external=dict(provider=r["source"], p=float(r["external_p"]))))
candidates = [r for r in rows if r["league"] in ("CBB", "NHL")]
report = dict(source_archive_sha256=hashlib.sha256(args.archive.read_bytes()).hexdigest(),
              source_member=prefix + "external_winner_comparisons.csv",
              source_member_sha256=input_sha256, archive_rows=len(rows),
              candidates_by_league=dict(Counter(r["league"] for r in candidates)),
              distinct_candidate_events=len({r["event"] for r in candidates}),
              missing_in_source=["market-input attestations for both forecasts",
                                 "per-external-forecast receipt, issuance, retrieval and decision clocks",
                                 "per-outcome receipt and observation clock"],
              result=external_ml_holdout(rows))
print(json.dumps(report, indent=2, allow_nan=False))
