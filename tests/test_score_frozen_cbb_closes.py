from datetime import datetime, timedelta, timezone
import gzip
import json

import pytest

from scripts import score_frozen_cbb_closes as grade


def inputs():
    def load(name):
        raw = (grade.HERE / name).read_bytes()
        return json.loads(gzip.decompress(raw) if name.endswith("gz") else raw)
    panel = load("cbb_pregame_panel.json.gz")
    games = [g for g in panel["rows"] if g["status"] == "FORECAST_GENERATED"]
    board = {"events": [dict(event_id=g["event_id"], home=g["home_team"], away=g["away_team"],
                            start_time_utc=g["start_time_utc"]) for g in games]}
    return [panel, load("protocol.json"), load("frozen_ats_calibrator.json"), load("cbb_total_location_fit.json"),
            board, dict(consensus=[], coverage=[], status="ACQUIRE_REQUIRED")], games[0]


def test_frozen_slate_empty_and_orientation_check():
    args, _ = inputs()
    r = grade.score(*args, None)
    assert r["status"] == "AWAITING_FINALS" and r["counts"]["eligible"] == 102
    assert r["counts"]["spread_graded"] == 0 and r["totals_summary"]["all_official_finals"]["raw_crps"] is None
    args[4]["events"][0]["home"] = "different home team"
    with pytest.raises(ValueError, match="orientation"):
        grade.score(*args, None)
    args[0]["rows"] = []
    with pytest.raises(ValueError, match="no eligible forecasts"):
        grade.score(*args, None)


def test_postgame_finals_without_close_and_pairwise_push(monkeypatch):
    args, g = inputs()
    class AfterGame(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 9, tzinfo=timezone.utc)
    monkeypatch.setattr(grade, "datetime", AfterGame)
    observed = (grade.D.stamp(g["start_time_utc"]) + timedelta(hours=4)).isoformat()
    final = dict(status="FINAL", event_id=g["event_id"], home_score=81, away_score=78, result_sha256="3"*64,
                 source="https://site.api.espn.com/summary", result_retrieved_at_utc=observed,
                 reconciliation=dict(status="FINAL_RECONCILED", espn_status="STATUS_FINAL", ncaa_status="F",
                                     tip_accepted=True, issues=[], event_id=g["event_id"], start_time_utc=g["start_time_utc"],
                                     home_id=g["home_id"], away_id=g["away_id"], ncaa_contest_id=g["schedule_reconciliation"]["ncaa_contest_id"],
                                     home_score=81, away_score=78, espn_home_score=81, espn_away_score=78,
                                     ncaa_home_score=81, ncaa_away_score=78, ncaa_scoreboard_sha256="2"*64,
                                     espn_scoreboard_sha256="1"*64, espn_scoreboard_url="https://site.api.espn.com/board",
                                     ncaa_scoreboard_url="https://sdataprod.ncaa.com/"))
    panel = args[0]
    finals = dict(schema="sports.cbb.grades.shadow.v2", date=panel["date"], action_authority=False,
                  frozen_parent_sha256=panel["native_card_sha256"], coverage_sha256="4"*64,
                  reconciliation=dict(sha256="4"*64, date="20261205"), postgame_manifest_sha256="5"*64,
                  created_at_utc=observed, rows=[final if r["event_id"]==g["event_id"] else
                                                dict(event_id=r["event_id"],status="PENDING") for r in panel["rows"]])
    r = grade.score(*args, finals)
    other_games = {r["event_id"] for r in panel["rows"] if r["status"] == "FORECAST_GENERATED"} - {g["event_id"]}
    malformed = [r for r in finals["rows"] if r["event_id"] in other_games][:2]
    malformed[0].pop("status")
    malformed[1]["status"] = []
    r = grade.score(*args, finals)
    assert r["missing_finals"]["MALFORMED_FINAL_RECEIPT"] == 2
    assert r["counts"]["verified_finals"] == 1 and r["counts"]["total_graded"] == 0
    assert r["totals"][0]["raw"]["crps"] > 0 and not r["totals"][0]["matched_close"]
    offer = dict(event_id=g["event_id"],market="spread",side="home",line=-3,n_books=2,books=[{"book":"A"},{"book":"B"}],
                 response_sha256="6"*64,p_no_vig_decisive=.51)
    args[-1]["consensus"] = [dict(offer,line=-2.5), offer, dict(offer,market="total",side="over",line=158.5)]
    r = grade.score(*args, finals)
    spread, total = r["contracts"]
    assert spread["line"] == -3 and spread["outcome"] == "push" and spread["raw"]["brier"] is None
    assert total["outcome"] == "win" and total["market_benchmark"]["brier"] == pytest.approx(.49**2)
    assert r["counts"]["spread_decisive"] == 0 and r["totals"][0]["matched_close"]
    assert r["totals_summary"]["all_official_finals"] == r["totals_summary"]["matched_total_close"]
    final["final_status"] = "community_reported"
    assert grade.score(*args, finals)["counts"]["verified_finals"] == 0
    final.pop("final_status")
    final["reconciliation"]["ncaa_home_score"] = 77
    assert grade.score(*args, finals)["counts"]["verified_finals"] == 0
