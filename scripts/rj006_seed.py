"""Build the paper-only 2026 opening state offline from the original 2015-25 bytes."""
import argparse
import json
from hashlib import sha256
from pathlib import Path

import pandas as pd
from models.nfl.contextual import base_features as bf
from models.nfl.contextual.assimilation import serialize_states
from scripts import rj006_recovery as parent, replay_nfl_source as replay


def build(original):
    proof = replay.replay(original)
    src = original / parent.SOURCE
    games, pbp, _ = bf.load_local_inputs(src/"nfl_games.csv", sorted(src.glob("play_by_play*.csv.gz")))
    plays, _ = bf._qualifying_plays(pbp)
    states, rows = {}, []
    season = None
    opening = None
    for (year, _), week in games.sort_values(["season","week","gameday","game_id"]).groupby(["season","week"]):
        if year != season:
            for state in states.values():
                state.shrink_offseason()
            season = year
            if year == 2026:
                opening = serialize_states(states)
        for _, game in week.iterrows():
            home = states.setdefault(game.home_team, bf.TeamState())
            away = states.setdefault(game.away_team, bf.TeamState())
            rows.append(bf._feature_row(game, home, away))
        scoped = plays[plays.game_id.isin(week.game_id)]
        for team, (obs, n) in bf._weekly_observations(week, scoped, states).items():
            states[team].update(obs, n)
    frame = pd.DataFrame(rows, columns=bf.IDENTITY_COLUMNS + bf.MODEL_FEATURES + bf.TARGET_COLUMNS)
    parent.require(sha256(frame.to_csv(index=False).encode()).hexdigest() == proof["feature_sha256"],
                   "SEED_FEATURE_PARITY")
    parent.require(opening and len(opening)==32, "SEED_CENSUS")
    return {"season":2026, "through":2025, "offseason_shrink_applied":True, "states":opening,
            "source_receipt_sha256":parent.PIN, "raw_replay":proof, "action_authority":False}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--original-checkout",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    payload=json.dumps(build(args.original_checkout),allow_nan=False,sort_keys=True,indent=2)+"\n"
    with args.output.open("x", encoding="utf-8") as f:
        f.write(payload)
    print(sha256(payload.encode()).hexdigest())
