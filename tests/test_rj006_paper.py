"""Offline tests. All fabricated play rows are isolated in a temporary directory."""
from datetime import datetime, timezone
import json

import pandas as pd
import pytest

from scripts import rj006_paper as paper


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026,9,16,tzinfo=timezone.utc)
    monkeypatch.setattr(paper, "datetime", Clock)
    data = pd.read_csv(paper.ROOT/paper.registry.recovery.V2/"features.csv")
    reg = data[data.season == 2026].copy()
    reg["gametime"] = "17:00"
    reg["game_type"] = "REG"
    reg["location"] = "Home"
    reg["roof"] = "outdoors"
    for k in ["temp","wind","home_rest","away_rest","home_score","away_score"]:
        reg[k] = None
    reg.loc[reg.week == 1, ["home_score","away_score"]] = [24,17]
    schedule = tmp_path/"nfl_games.csv"
    reg.to_csv(schedule, index=False)
    rows = []
    for game in reg[reg.week == 1].itertuples():
        teams = [game.home_team,game.away_team]
        for i in range(2):
            row = dict.fromkeys(paper.bf.PBP_REQUIRED, 0)
            row.update(game_id=game.game_id, season=2026, week=1, season_type="REG",
                       posteam=teams[i], defteam=teams[1-i], play_id=i+1, wp=.5, down=1, play_type="run")
            rows.append(row)
    pbp = tmp_path/"play_by_play_2026.csv.gz"
    pd.DataFrame(rows).to_csv(pbp, index=False)
    sources = [dict(filename=p.name,role=role,source_method="USER_ATTACHMENT",
                    retrieved_utc="2026-09-15T23:00:00Z", evidence="TEST_ONLY",sha256=paper.bf.sha256_file(p))
               for role,p in [("games",schedule),("pbp",pbp)]]
    (tmp_path/"SOURCE_MANIFEST.json").write_text(json.dumps({"files":sources}))
    return tmp_path


def test_paper(snapshot):
    r = paper.generate(snapshot)
    assert r["model_id"] != r["policy_id"]
    assert r["status"] == "PAPER_ONLY" and len(r["events"]) == 16
    assert not any(r[k] for k in ("action_authority","official_units","market_overlay",
                                   "forecast_registration","qualified_evidence","score_simulation"))
    assert all(e["week"]==2 and 0 < e["prediction"]["home_win"] < 1 for e in r["events"])
    assert r["history_audit"]["completed_games_with_pbp"] == 16
    json.dumps(r, allow_nan=False)


def test_evidence_drift(snapshot):
    with (snapshot/"nfl_games.csv").open("a") as f:
        f.write("\n")
    with pytest.raises(ValueError,match="hash mismatch"):
        paper.generate(snapshot)


@pytest.mark.parametrize("stamp",["2026-09-14T01:00:00Z","2026-09-16T01:00:00Z"])
def test_bad_retrieval(snapshot,stamp):
    path = snapshot/"SOURCE_MANIFEST.json"
    path.write_text(path.read_text().replace("2026-09-15T23:00:00Z",stamp))
    with pytest.raises(ValueError,match="SOURCE_TIME"):
        paper.generate(snapshot)


def test_future_scores_and_pending_prior(snapshot):
    states, _ = paper.read_state()
    path = snapshot/"nfl_games.csv"
    with pytest.raises(ValueError, match="FUTURE_SCORE"):
        paper.window(path,paper.ri.utc("2026-09-01T12:00:00Z"), states)
    with pytest.raises(ValueError, match="INCOMPLETE_PREVIOUS_WEEK"):
        paper.window(path,paper.ri.utc("2026-10-01T12:00:00Z"), states)


def test_seed_drift(snapshot, monkeypatch):
    monkeypatch.setattr(paper,"SEED_PIN","0"*64)
    with pytest.raises(ValueError,match="OPENING_STATE"):
        paper.generate(snapshot)
