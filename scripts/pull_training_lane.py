"""Download one publisher Parquet asset into the retrospective lane only.

NBA seasons use their ending year. NFL seasons use their starting year.
Run with python -m scripts.pull_training_lane --help.
"""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import tempfile

if __package__:
    from .training_boundary import make_training_receipt
else:
    from training_boundary import make_training_receipt

ROOT = Path(__file__).resolve().parents[1]
SDV = "sportsdataverse/sportsdataverse-data"
NFL = "nflverse/nflverse-data"


def release(repo, provider, template, required):
    return dict(provider=provider, license="CC-BY-4.0",
                attribution=f"{repo} via {provider}. Added provenance and research labels. "
                            "Publisher rights only. https://creativecommons.org/licenses/by/4.0/",
                url=f"https://github.com/{repo}/releases/download/{template}_{{season}}.parquet",
                required=required.split())


SOURCE_REGISTRY = {
    "hoopr_nba_team_box": release(SDV, "ESPN", "espn_nba_team_boxscores/team_box",
                                  "game_id team_id team_home_away team_score"),
    "hoopr_nba_pbp": release(SDV, "ESPN", "espn_nba_pbp/play_by_play",
                             "game_id game_play_number home_team_id away_team_id"),
    "espn_nba_schedules": release(SDV, "ESPN", "espn_nba_schedules/nba_schedule",
                                  "id date status_type_name"),
    "nba_stats_possessions": release(SDV, "NBA_STATS", "nba_stats_possessions/nba_possessions",
                                     "game_id possession_number count_as_possession lineup_source points"),
    "nflverse_pbp": release(NFL, "nflverse", "pbp/play_by_play", "game_id play_id"),
    "nflverse_rosters": release(NFL, "nflverse", "rosters/roster", "team gsis_id jersey_number"),
    "nflverse_injuries": release(NFL, "nflverse", "injuries/injuries", "team gsis_id week report_status"),
}


def request(url, output=None):
    args = ["curl", "-q", "-fsSL", "--proto", "=https", "--max-redirs", "4",
            "--connect-timeout", "6", "--max-time", "60", "--max-filesize", "160000000",
            "-w", "%{http_code}", "-o", str(output or "/dev/null")]
    if output is None:
        args.append("--head")
    result = subprocess.run([*args, url], timeout=65, check=True, capture_output=True, text=True)
    if result.stdout != "200":
        raise ValueError("EXPECTED_HTTP_200")


def check_urls(nba, nfl):
    failed = []
    for name, source in SOURCE_REGISTRY.items():
        url = source["url"].format(season=nfl if source["provider"] == "nflverse" else nba)
        try:
            request(url)
            print("HEAD 200", url, flush=True)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            print("HEAD ERROR", url, type(exc).__name__, flush=True)
            failed.append(name)
    if failed:
        raise ValueError(f"HEAD_FAILED {failed}")


def lineup(row, seen):
    # Modern NBA canonical team keys retain the NBA's stable numeric identifiers.
    key = row["game_id"], row["possession_number"]
    if (not isinstance(key[0], str) or not re.fullmatch("[0-9]{10}", key[0])
            or type(key[1]) is not int or key[1] < 1 or key in seen
            or type(row["count_as_possession"]) is not bool or not row["lineup_source"]):
        raise ValueError("INVALID_OR_DUPLICATE_POSSESSION")
    seen.add(key)
    teams = [row[f"{side}_team_id"] for side in ("offense", "defense")]
    players = [row[f"{side}_player_{i}"] for side in ("off", "def") for i in range(1, 6)]
    if (len(set(teams)) != 2 or len(set(players)) != 10
            or any(type(t) is not int or not 1610612737 <= t <= 1610612766 for t in teams)
            or any(type(p) is not int or p <= 0 for p in players)):
        raise ValueError("INVALID_NBA_LINEUP")
    sides = [f"{team}:" + ",".join(map(str, sorted(players[i:i+5])))
             for team, i in zip(teams, (0, 5))]
    return "NBA_STATS:derived:v1:" + "|".join(sides)


def normalize(table, name, season):
    import pyarrow as pa
    source = SOURCE_REGISTRY[name]
    cols = set(table.column_names)
    reserved = {"provider", "provider_lineup_id", "lane", "certified_forward_eligible",
                "canonical_offense_team_id", "canonical_defense_team_id"}
    if (not table.num_rows or len(cols) != table.num_columns or reserved & cols
            or not {"season", *source["required"]} <= cols
            or set(table["season"].unique().to_pylist()) != {season}):
        raise ValueError("SOURCE_SCHEMA_OR_SEASON")
    if name == "nba_stats_possessions":
        seen = set()
        keys = [lineup(r, seen) for batch in table.to_batches(max_chunksize=4096)
                for r in batch.to_pylist()]
        table = table.append_column("provider_lineup_id", pa.array(keys))
        for side in ("offense", "defense"):
            col = side + "_team_id"
            table = table.append_column("canonical_" + col, table[col])
    elif "off_player_1" in cols or "count_as_possession" in cols:
        raise ValueError("PROVIDER_MISMATCH")
    for col, val in (("provider", source["provider"]), ("lane", "TRAINING_ONLY"),
                     ("certified_forward_eligible", False)):
        table = table.append_column(col, pa.repeat(val, table.num_rows))
    return table


def pull(name, season):
    import pyarrow.parquet as pq
    source = SOURCE_REGISTRY[name]
    url = source["url"].format(season=season)
    folder = ROOT
    for part in ("data", "training", "native", name, str(season)):
        folder = folder / part
        if folder.is_symlink():
            raise ValueError("TRAINING_REDIRECT")
        folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        raw = Path(tmp) / "asset.parquet"
        request(url, raw)
        now = datetime.now(timezone.utc)
        table = normalize(pq.read_table(raw), name, season)
        out = Path(tmp) / "snapshot"
        out.mkdir()
        body = out / "rows.parquet"
        pq.write_table(table, body)
        payload = dict(source=name, season=season, provider=source["provider"], url=url,
                       license=source["license"], attribution=source["attribution"],
                       retrieved_utc=now.isoformat(), source_sha256=sha256(raw.read_bytes()).hexdigest(),
                       rows_sha256=sha256(body.read_bytes()).hexdigest(), row_count=table.num_rows,
                       certified_forward_eligible=False, action_authority=False)
        if name == "nba_stats_possessions":
            payload.update(lineup_method="derived:v1 offense then defense, sorted within team",
                           games=len(table["game_id"].unique()),
                           counted=sum(table["count_as_possession"].to_pylist()))
        receipt = make_training_receipt(payload)
        (out / "manifest.json").write_text(json.dumps(receipt, indent=2) + "\n")
        dest = folder / now.strftime("%Y%m%dT%H%M%S%fZ")
        out.rename(dest)
        return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-urls", action="store_true")
    mode.add_argument("--source", choices=SOURCE_REGISTRY)
    parser.add_argument("--season", type=int)
    parser.add_argument("--nba-year", type=int, default=2027)
    parser.add_argument("--nfl-year", type=int, default=2026)
    args = parser.parse_args()
    if args.check_urls:
        check_urls(args.nba_year, args.nfl_year)
    elif args.season:
        print(pull(args.source, args.season))
    else:
        parser.error("--season required for download")


if __name__ == "__main__":
    main()
