from copy import deepcopy
import json
import pytest
from scripts import current_recovery as recovery
from scripts import migrate_historical_results as migration
from scripts import validate_cbb_collection_rc as release


def test_stored_successor_covers_all_games_and_repeated_write_is_safe(tmp_path):
    result = migration.migrate()
    expected = migration.RC / "result-successor.json"
    assert result == json.loads(expected.read_bytes())
    assert [(c["sport"], c["bound"]) for c in result["cohorts"]] == [
        ("mlb", 10),
        ("wnba", 2),
        ("mlb", 15),
        ("wnba", 3),
        ("mlb", 15),
        ("wnba", 2),
        ("mlb", 7),
    ]
    rows = {r["game_pk"]: r for r in result["score_ledger"]["rows"]}
    assert (
        rows["MLB_STATSAPI:823836"]["away_score"],
        rows["MLB_STATSAPI:823836"]["home_score"],
    ) == (4, 3)
    assert all(
        rows[f"MLB_STATSAPI:{pk}"]["legacy_id"] is None for pk in [823596, 823598]
    )
    path = tmp_path / "successor.json"
    migration.save_once(path, result)
    timestamp = path.stat().st_mtime_ns
    migration.save_once(path, result)
    assert (
        path.stat().st_mtime_ns == timestamp
        and path.read_bytes() == expected.read_bytes()
    )
    with pytest.raises(ValueError, match="conflicting"):
        migration.save_once(path, {})
    assert path.read_bytes() == expected.read_bytes()


def test_unknown_recovery_or_unquarantined_input_blocks_collection():
    jobs = recovery.current_jobs()
    assert len(release.validate_jobs(jobs)) == 2
    k = "RJ-006-NFL-MODEL-RESTORATION"
    jobs["new-unclassified"] = deepcopy(jobs[k])
    with pytest.raises(ValueError, match="Unassessed recovery"):
        release.validate_jobs(jobs)
    del jobs["new-unclassified"]
    jobs[k]["quarantine"]["eligible_for_features"] = True
    with pytest.raises(ValueError, match="Unassessed recovery"):
        release.validate_jobs(jobs)


def test_candidate_replays_and_wrong_date_is_rejected():
    assert release.candidate()["receipt"]["eligible"] == 102
    cfg = json.loads(release.CANDIDATE.read_bytes())
    with pytest.raises(ValueError, match="date, parent"):
        release.assess(
            "2026-12-19",
            release.ROOT / release.PUBLIC / cfg["date"] / "pregame",
            release.ROOT / cfg["graded_dir"],
            cfg["pregame_sha256"],
            cfg["receipt_sha256"],
        )
