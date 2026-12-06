import json

from scripts.audit_mlb_provisional_scores import reconcile
from scripts.verify_mlb_archive_window import SCHEDULE, completed


def test_final_flags_do_not_admit_postponements():
    assert completed(
        {
            "gameType": "R",
            "status": {
                "abstractGameState": "Final",
                "detailedState": "Completed Early",
            },
        }
    )
    assert not completed(
        {
            "gameType": "R",
            "status": {"abstractGameState": "Final", "detailedState": "Postponed"},
        }
    )


def test_provisional_inventory_keeps_conflicts_and_doubleheaders_visible():
    report = reconcile()
    assert report == json.loads(
        SCHEDULE.with_name("provisional-scores.json").read_bytes()
    )
    assert report["counts"] == {
        "SCORE_CONFIRMED": 123,
        "AMBIGUOUS_IDENTITY": 2,
        "SCORE_CONFLICT": 1,
    }
    ambiguous = [r for r in report["rows"] if r["status"] == "AMBIGUOUS_IDENTITY"]
    assert all(
        len(r["official_candidates"]) == 2 and "game_pk" not in r for r in ambiguous
    )
    mismatch = next(r for r in report["rows"] if r["status"] == "SCORE_CONFLICT")
    assert mismatch["game_pk"] == 823836 and mismatch["official_away_home_score"] == [
        4,
        3,
    ]
