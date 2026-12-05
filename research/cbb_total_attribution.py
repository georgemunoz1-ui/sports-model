"""Replay a descriptive pace/efficiency decomposition on 66 already exposed CBB games."""

import argparse
from collections import defaultdict
from datetime import date
import hashlib
import json
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from models.common import discrete_research as D
from research.cbb_totals_followup import archived_inputs, verify_parent

PACIFIC = ZoneInfo("America/Los_Angeles")
DATA = (
    Path(__file__).resolve().parents[1]
    / "data/research/cbb_calibration_extension_20261205"
)
D1 = {
    1,
    2,
    3,
    4,
    5,
    6,
    7,
    8,
    9,
    10,
    11,
    12,
    13,
    14,
    16,
    18,
    19,
    20,
    21,
    22,
    23,
    24,
    25,
    26,
    27,
    29,
    30,
    43,
    44,
    45,
    46,
    49,
    62,
}
PIN = "22d7a88aa146b9e7a0c72d289ef2a8cdbe28d863"
PREFIX = f"https://raw.githubusercontent.com/sportsdataverse/hoopR-mbb-data/{PIN}/mbb"
SOURCES = {
    "schedule": (
        f"{PREFIX}/schedules/parquet/mbb_schedule_2027.parquet",
        "42d26b1e0aaea90595a96a71a2f6d7f690ebf91a9ebd3cf909ece58f0c3c79d2",
    ),
    "boxes": (
        f"{PREFIX}/team_box/parquet/team_box_2027.parquet",
        "bc15f99d4fd4f54c343050ae38995ec9e18ed959d04701c9013545193f5c8a92",
    ),
}


def possessions(fga, orebs, turnovers, fta):
    return fga - orebs + turnovers + 0.475 * fta


def paired_components(expected_pace, expected_eff, actual_pace, actual_eff):
    pace = (expected_pace - actual_pace) * (expected_eff + actual_eff) / 2
    efficiency = (expected_eff - actual_eff) * (expected_pace + actual_pace) / 2
    return pace, efficiency


def team_history(schedule, boxes):
    valid = schedule[
        (schedule.status_type_name == "STATUS_FINAL")
        & schedule.status_type_completed
        & schedule.home_conference_id.isin(D1)
        & schedule.away_conference_id.isin(D1)
    ]
    if not valid.game_id.is_unique:
        raise ValueError("Duplicate historical schedule event")
    index = valid.set_index("game_id")
    history = defaultdict(list)
    for eid, teams in boxes[boxes.game_id.isin(index.index)].groupby("game_id"):
        s = index.loc[eid]
        if len(teams) != 2 or set(teams.team_id) != {s.home_id, s.away_id}:
            raise ValueError(f"Invalid historical team identity {eid}")
        if not all(
            int(t.team_score)
            == (s.home_score if t.team_id == s.home_id else s.away_score)
            for t in teams.itertuples()
        ):
            raise ValueError(f"Historical score mismatch {eid}")
        fields = [
            "field_goals_attempted",
            "offensive_rebounds",
            "total_turnovers",
            "free_throws_attempted",
        ]
        if teams[fields].isna().any().any() or (teams[fields] < 0).any().any():
            continue
        periods = int(s.status_period)
        pace = mean(
            possessions(*v) for v in teams[fields].itertuples(index=False, name=None)
        )
        if periods < 2 or pace <= 0:
            continue
        record = (
            D.stamp(s.date).astimezone(PACIFIC).date(),
            int(eid),
            pace * 40 / (40 + (periods - 2) * 5),
            float(teams.team_score.sum()) / pace,
        )
        for team in teams.team_id:
            history[int(team)].append(record)
    return {k: sorted(v) for k, v in history.items()}


def game_stats(row, final, schedule, history, depth):
    verify_parent(row)
    eid = int(row["event_id"].split(":")[1])
    teams = final["teams"]
    expected = {"home": int(schedule.home_id), "away": int(schedule.away_id)}
    if (
        int(final["event_id"]) != eid
        or {t["side"]: t["team_id"] for t in teams} != expected
        or len(teams) != 2
        or len({len(t["period_points"]) for t in teams}) != 1
        or any(
            len(t["period_points"]) < 2 or sum(t["period_points"]) != t["score"]
            for t in teams
        )
        or sum(t["score"] for t in teams) != row["observed"]
    ):
        raise ValueError(f"Final / parent identity mismatch {eid}")
    D.source_hash(final["source_sha256"])
    day = D.stamp(row["start_time_utc"]).astimezone(PACIFIC).date()
    if day != D.stamp(final["start_time_utc"]).astimezone(PACIFIC).date():
        raise ValueError(f"Final date mismatch {eid}")
    p = np.asarray(row["masses"], float)
    x = np.asarray(row["support"], float)
    mu = float(np.average(x, weights=p))
    ot = sum(sum(t["period_points"][2:]) for t in teams)
    result = dict(
        event_id=row["event_id"],
        date=str(day),
        observed=row["observed"],
        forecast_mean=mu,
        bias=mu - row["observed"],
        periods=len(teams[0]["period_points"]),
        ot_points=ot,
    )
    # The CRPS spread term cancels for a pure translation. Positive is worse than raw.
    for shift in (-1, -6):
        result[f"delta_crps_{shift}"] = float(
            np.average(
                np.abs(x + shift - row["observed"]) - np.abs(x - row["observed"]),
                weights=p,
            )
        )
    samples = [
        [g for g in history.get(team, []) if g[0] < day][-depth:]
        for team in expected.values()
    ]
    if result["periods"] != 2 or any(len(v) != depth for v in samples):
        return result
    pace = mean(
        possessions(t["fga"], t["oreb"], t["turnovers"], t["fta"]) for t in teams
    )
    if pace <= 0:
        raise ValueError(f"Invalid actual pace for {eid}")
    ref_pace = mean(g[2] for team in samples for g in team)
    ref_eff = mean(g[3] for team in samples for g in team)
    a, b = paired_components(ref_pace, ref_eff, pace, row["observed"] / pace)
    c = mu - ref_pace * ref_eff
    if abs(c + a + b - result["bias"]) > 1e-8:
        raise ValueError("Point decomposition failed")
    result.update(
        actual_possessions=pace,
        reference_possessions=ref_pace,
        reference_history_ids=[[g[1] for g in team] for team in samples],
        native_minus_reference=c,
        pace_points=a,
        efficiency_points=b,
    )
    return result


def group(rows):
    matched = [r for r in rows if "pace_points" in r]
    stats = dict(
        n=len(rows),
        forecast_bias=mean(r["bias"] for r in rows),
        overtime_games=sum(r["periods"] > 2 for r in rows),
        overtime_points=sum(r["ot_points"] for r in rows),
        regulation_score_bias=mean(r["bias"] + r["ot_points"] for r in rows),
        mean_crps_change={
            str(s): mean(r[f"delta_crps_{s}"] for r in rows) for s in (-1, -6)
        },
        matched_regulation_games=len(matched),
    )
    stats["matched_mean"] = {
        k: mean(r[k] for r in matched) if matched else None
        for k in (
            "bias",
            "native_minus_reference",
            "pace_points",
            "efficiency_points",
            "actual_possessions",
            "reference_possessions",
        )
    }
    return stats


def analyze(schedule_path, boxes_path):
    for name, path in (("schedule", schedule_path), ("boxes", boxes_path)):
        if hashlib.sha256(path.read_bytes()).hexdigest() != SOURCES[name][1]:
            raise ValueError(f"Historical input hash mismatch for {name}")
    schedule = pd.read_parquet(schedule_path)
    history = team_history(schedule, pd.read_parquet(boxes_path))
    schedule = schedule.set_index("game_id", verify_integrity=True)
    retained = json.loads((DATA / "historical_final_boxes.json").read_bytes())
    finals = {int(f["event_id"]): f for f in retained["events"]}
    archive, archive_hash = archived_inputs()
    parents = archive["total_training"] + archive["total_evaluation"]
    ids = [int(r["event_id"].split(":")[1]) for r in parents]
    if (
        set(ids) != set(finals)
        or len(ids) != len(set(ids))
        or len(finals) != len(retained["events"])
    ):
        raise ValueError("Incomplete or duplicate historical cohort")

    def evaluate(depth):
        return [
            game_stats(row, finals[eid], schedule.loc[eid], history, depth)
            for row, eid in zip(parents, ids)
        ]

    def summaries(events):
        return {
            **{
                d: group([r for r in events if r["date"] == d])
                for d in sorted({r["date"] for r in events})
            },
            "pooled": group(events),
        }

    rows = evaluate(5)
    return dict(
        design="Retrospective descriptive reconstruction",
        source_parquets=SOURCES,
        forecast_archive_sha256=archive_hash,
        settlement="FULL_GAME_INCLUDING_OVERTIME",
        trailing_five=summaries(rows),
        trailing_three_sensitivity=summaries(evaluate(3)),
        events=rows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schedule", type=Path, required=True)
    parser.add_argument("--boxes", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(analyze(args.schedule, args.boxes), indent=2, allow_nan=False))
