"""Prospective-only NFL diagnostics. No archived executable, registration or action."""
import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
from models.nfl.contextual import base_features as bf, recovered_inference as ri
from scripts import nfl_shadow_registry as registry, replay_nfl_source as replay
from scripts.rj006_recovery import require

ROOT = Path(__file__).resolve().parents[1]
POLICY = "nfl.rj006.paper.weekly.2026.v1"
SEED = "docs/releases/2026-12-20-rj006-recovery/paper-seed-2026.json"
SEED_PIN = "630d57006d749b40a0b99283ac1e1ee26872ffde8533744955d59552f5b151d1"


def read_state():
    entry = registry.lookup(ROOT)
    require(entry["prospective_paper_armed"] is False and entry["forecast_authority"] == "NONE",
            "PARENT_SCOPE")
    raw = (ROOT / SEED).read_bytes()
    require(sha256(raw).hexdigest() == SEED_PIN, "OPENING_STATE")
    seed = json.loads(raw)
    require(seed["raw_replay"] == replay.checked_metadata(ROOT)
            and seed["source_receipt_sha256"] == registry.recovery.PIN
            and bf.sha256_file(ri.__file__) == "ac70b26355c8a9fe0850caf6e69ec268f363363dffb3b1289cbee13d4d729abd",
            "PAPER_LINEAGE")
    return {k:bf.TeamState(**v) for k,v in seed["states"].items()}, json.loads((ROOT/replay.PARAMS).read_bytes())


def window(schedule, cutoff, states):
    table = pd.read_csv(schedule, usecols=bf.GAMES_REQUIRED | {"gametime"})
    rows = table[(table.season == 2026) & (table.game_type == "REG")].copy()
    require(len(rows) == 272 and rows.game_id.is_unique and set(rows.week) == set(range(1,19)), "SCHEDULE_CENSUS")
    for g in rows.itertuples():
        require(g.home_team in states and g.away_team in states and g.home_team != g.away_team and
                g.game_id == f"2026_{g.week:02d}_{g.away_team}_{g.home_team}", "EVENT_BINDING")
    rows["start"] = pd.to_datetime(rows.gameday + " " + rows.gametime, format="%Y-%m-%d %H:%M").dt.tz_localize(
        "America/New_York").dt.tz_convert("UTC")
    require(rows.start.notna().all(), "KICKOFF_REQUIRED")
    future = rows[rows.start > cutoff]
    if future.empty:
        return rows, future
    require(future[["home_score", "away_score"]].isna().all().all(), "FUTURE_SCORE")
    week = future.week.min()
    history = rows[rows.week < week]
    require(history[["home_score","away_score"]].notna().all().all(), "INCOMPLETE_PREVIOUS_WEEK")
    return history, future[future.week == week].sort_values(["start","game_id"])


def advance(states, history, pbp, folder):
    # Discard all same-week games before the PBP coverage check and aggregation.
    schedule = folder / "history.csv"
    history.to_csv(schedule,index=False)
    games, data, audit = bf.load_local_inputs(schedule, [pbp])
    plays, stats = bf._qualifying_plays(data)
    require(stats["qualifying_rows_excluded_for_null_metric"] == 0, "PLAY_METRIC")
    for game in games.itertuples():
        group = plays[plays.game_id == game.game_id]
        teams = {game.home_team, game.away_team}
        require(set(group.posteam) == set(group.defteam) == teams and
                (group.posteam != group.defteam).all(), "PLAY_TEAM:" + game.game_id)
    for _, week in games.sort_values(["week","gameday","game_id"]).groupby("week"):
        scoped = plays[plays.game_id.isin(week.game_id)]
        for team, (obs, n) in bf._weekly_observations(week, scoped, states).items():
            states[team].update(obs, n)
    return {**audit, **stats}


def generate(current):
    states, params = read_state()
    schedule = current/"nfl_games.csv"
    pbp = current/"play_by_play_2026.csv.gz"
    manifest = current/"SOURCE_MANIFEST.json"
    source = bf.validate_source_manifest(manifest,schedule,[pbp])
    cutoff = datetime.now(timezone.utc)
    for row in source["files"]:
        require(row["evidence"] and timedelta(0) <= cutoff-ri.utc(row["retrieved_utc"]) <= timedelta(hours=24),
                "SOURCE_TIME_OR_EVIDENCE")
    history, target = window(schedule,cutoff,states)
    audit, events = {}, []
    if not target.empty and not history.empty:
        with TemporaryDirectory() as tmp:
            audit = advance(states,history,pbp,Path(tmp))
    if not target.empty:
        played = pd.read_csv(pbp, usecols=["game_id"])
        require(not set(played.game_id).intersection(target.game_id), "FUTURE_PLAYS")
    for _,game in target.iterrows():
        row = bf._feature_row(game, states[game.home_team], states[game.away_team])
        features = {k:None if pd.isna(row[k]) else float(row[k]) for k in bf.MODEL_FEATURES}
        result = ri.predict(params, features)
        events.append(dict(game_id=game.game_id, week=int(game.week), start_utc=game.start.isoformat(),
                           home=game.home_team, away=game.away_team, features=features, **result))
    require(source == bf.validate_source_manifest(manifest,schedule,[pbp]), "INPUT_CHANGED")
    now = datetime.now(timezone.utc)
    require(all(now < ri.utc(event["start_utc"]) for event in events), "KICKOFF_PASSED")
    return dict(status="PAPER_ONLY" if events else "NO_UPCOMING_REGULAR_SEASON",
                policy_id=POLICY, model_id=registry.MODEL_ID, parent_registry_sha256=registry.PIN,
                seed_sha256=SEED_PIN, policy_sha256=bf.sha256_file(__file__), source=source,
                cutoff_utc=cutoff.isoformat(), generated_utc=now.isoformat(), events=events,
                history_audit=audit, scope="first upcoming REG week, home win conditional on non-tie",
                personnel_adjustment=False, score_simulation=False, action_authority=False,
                official_units=0, market_overlay=False, forecast_registration=False,
                qualified_evidence=False, disposition="RED/HOLD", selection="NO_PICK")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--current", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    result = generate(args.current)
    payload = json.dumps(result, allow_nan=False, sort_keys=True, indent=2)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as f:
        f.write(payload + "\n")
    print(result["status"], len(result["events"]), "RED/HOLD")


if __name__ == "__main__":
    main()
