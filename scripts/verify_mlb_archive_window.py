"""Reconcile a pinned, read-only pitch archive against the July–August 2026 MLB schedule."""

import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
import os
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness import ingest_lancebroz as archive

SCHEDULE = ROOT / "docs/releases/2026-12-05-archive/mlb-schedule.json.gz"
SCHEDULE_SHA = "218799efa255a0a7b430c872cba357fdba859c5beef51b54c4f29c646b98b9a8"
SCHEDULE_URL = "https://statsapi.mlb.com/api/v1/schedule?sportId=1&gameTypes=R&startDate=2026-07-01&endDate=2026-08-31"
COLUMNS = [
    "game_pk",
    "game_date",
    "top_bottom",
    "pitcher_id",
    "at_bat_number",
    "events",
]


def completed(game):
    return (
        game["gameType"] == "R"
        and game["status"]["abstractGameState"] == "Final"
        and game["status"]["detailedState"] in {"Final", "Game Over", "Completed Early"}
    )


def verify():
    raw = gzip.decompress(SCHEDULE.read_bytes())
    if hashlib.sha256(raw).hexdigest() != SCHEDULE_SHA:
        raise ValueError("Official MLB schedule digest mismatch")
    if not os.environ.get("SPORTSMODEL_LANCEBROZ_COMMIT"):
        raise ValueError("A pinned source commit is required")
    source = archive.source_health()
    if not source["ok"]:
        raise ValueError(f"Pitch archive integrity failed: {source['failure']}")
    official = {}
    for day in json.loads(raw)["dates"]:
        for game in day["games"]:
            d = game["officialDate"]
            if completed(game) and archive.INGEST_FROM <= d < archive.CUTOFF:
                key = game["gamePk"]
                if key in official and d != official[key]:
                    raise ValueError(f"Conflicting official game date for {key}")
                official[key] = d
    if not official:
        raise ValueError("Empty official schedule")
    covered = set()
    dates = defaultdict(set)
    row_dates = defaultdict(set)
    reject_counts = Counter()
    objects = []
    for obj in source["objects"]:
        path = Path(archive.SRC) / obj["path"]
        frame = pd.read_parquet(path, columns=COLUMNS)
        if frame.empty or frame.game_pk.isna().any():
            raise ValueError(f"Empty or unidentified game in {path.name}")
        _, rejected = archive.derive_day(frame)
        reject_counts.update(rejected)
        ids = {int(i) for i in frame.game_pk}
        covered |= ids
        for key, recorded in frame.groupby("game_pk")["game_date"]:
            dates[int(key)].add(path.stem)
            row_dates[int(key)].update(str(x)[:10] for x in recorded.unique())
        objects.append(
            dict(
                path=obj["path"],
                sha256=obj["sha256"],
                git_blob=obj["git_blob"],
                game_count=len(ids),
                pitch_rows=len(frame),
            )
        )
    missing = sorted(official.keys() - covered)
    extra = sorted(covered - official.keys())
    # Suspended games can be resumed on a later calendar date. Retain those date differences.
    different = {
        str(k): dict(
            official_date=official[k],
            published_file_dates=sorted(dates[k]),
            row_game_dates=sorted(row_dates[k]),
        )
        for k in sorted(covered & official.keys())
        if dates[k] != {official[k]} or row_dates[k] != {official[k]}
    }
    return dict(
        schema="sports.mlb_published_game_coverage.v1",
        source_commit=source["source_commit"],
        schedule_url=SCHEDULE_URL,
        schedule_sha256=SCHEDULE_SHA,
        official_games=len(official),
        published_games=len(covered),
        matched_games=len(covered & official.keys()),
        missing_ids=[dict(game_id=k, official_date=official[k]) for k in missing],
        extra_ids=extra,
        date_differences=different,
        game_id_coverage_complete=not missing and not extra,
        per_pitch_completeness_verified=False,
        original_historical_retrieval_verified=False,
        parser_rejections=dict(reject_counts),
        objects=objects,
        action_authority=False,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = verify()
    with args.output.open("x") as handle:
        json.dump(result, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(
        json.dumps(
            {
                k: result[k]
                for k in (
                    "source_commit",
                    "official_games",
                    "matched_games",
                    "game_id_coverage_complete",
                )
            }
        )
    )
    sys.exit(0 if result["game_id_coverage_complete"] else 1)
