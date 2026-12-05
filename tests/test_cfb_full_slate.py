import copy
import datetime as dt
import gzip
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
import yaml

from scripts import cfb_full_slate as run
from scripts import cfb_slate_sources as source
from scripts.cfb_score_simulation import fit_scores


DAY = dt.date(2026, 12, 5)
EARLY = source.clock("2026-12-05T07:00:00Z")
LATE = source.clock("2026-12-05T18:00:00Z")


def game(eid="1", hour=17):
    return dict(
        id=eid,
        kickoff=f"2026-12-05T{hour}:00:00Z",
        neutral=False,
        home="2",
        away="1",
        home_name="Home",
        away_name="Away",
        division="FBS/FCS",
        status="STATUS_SCHEDULED",
        timed=True,
        conflict=False,
        final=False,
    )


def sim(event, n):
    draws = np.tile(np.array([[14, 17], [14, 7]], dtype="<i2"), (n // 2, 1))
    return draws, dict(model="unit-test", home_win=0.5, mean_score=[14, 12], seed=123)


def freeze(events, now, originals=None, issues=()):
    return run.build(
        DAY, events, issues, originals or {}, {}, sim, "source", now=lambda: now
    )


def save(root, snap):
    root.mkdir(exist_ok=True)
    with gzip.open(root / "snapshot.json.gz", "wt") as stream:
        json.dump(snap, stream)
    (root / "coverage.json").write_text(
        json.dumps({k: v for k, v in snap.items() if k != "originals"})
    )


def test_first_issue_refresh_and_first_kickoff_are_independent(tmp_path):
    original = freeze([game(), game("2", 20)], EARLY)
    original.update(run_id="4", attempt="1")
    assert original["complete"] and original["before_first_kickoff"] == 2
    save(tmp_path, original)
    originals = run.prior_records(tmp_path, DAY)
    rows, coverage = run.read_board(tmp_path, DAY.isoformat(), "4", "1")
    assert len(rows) == coverage["simulated"] == 2
    # A later aggregation can only certify an actual early census of this exact slate.
    after = run.build(
        DAY,
        [game(), game("2", 20)],
        [],
        originals,
        {},
        sim,
        "source",
        now=lambda: LATE,
        censuses=original["censuses"],
    )
    assert after["complete"]
    assert not freeze([game(), game("2", 20)], LATE, originals)["complete"]
    fresh = freeze([game(), game("2", 20), game("3", 22)], LATE, originals)
    assert fresh["simulated"] == 3 and fresh["before_first_kickoff"] == 2
    assert not fresh["complete"]
    assert all(originals[k] == fresh["originals"][k] for k in originals)
    assert not freeze([game()], EARLY, issues=["schedule download failed"])["complete"]
    assert (
        freeze([game()], LATE)["rows"][0]["disposition"]
        == "POST_START_NO_PREGAME_RECEIPT"
    )


def test_identity_moves_missing_and_corrupt_archives(tmp_path):
    frozen = freeze([game(), game("2", 20)], EARLY)
    changed = freeze([dict(game(), neutral=True)], LATE, frozen["originals"])
    assert {r["disposition"] for r in changed["rows"]} == {
        "SCHEDULE_CHANGED_OR_CONFLICT",
        "MISSING_FROM_REFRESH_SCHEDULE",
    }
    assert changed["originals"] == frozen["originals"] and not changed["complete"]
    bad = copy.deepcopy(frozen)
    bad["originals"]["1"]["payload"]["issued"] = LATE.isoformat()
    save(tmp_path, bad)
    with pytest.raises(ValueError, match="hash mismatch"):
        run.prior_records(tmp_path, DAY)
    with pytest.raises(ValueError, match="Missing prior"):
        run.prior_records(tmp_path / "absent", DAY)


def test_roster_pages_and_duplicate_cross_subdivision(tmp_path):
    def source_fixture(task):
        label, url, _ = task
        if label.startswith("group"):
            group = label.split("-")[1]
            body = dict(
                id=group,
                season={"year": 2026},
                children=[
                    {
                        "standings": {
                            "entries": [{"team": {"id": "1" if group == "80" else "2"}}]
                        }
                    }
                ],
            )
        else:
            tid, phase = label.split("-")
            sides = [
                dict(homeAway=s, team=dict(id=i, displayName=s, location=s))
                for s, i in [("home", "2"), ("away", "1")]
            ]
            event = dict(
                id="3",
                season={"year": 2026},
                date="2026-12-06T01:00:00Z",
                competitions=[
                    dict(
                        id="3",
                        competitors=sides,
                        status=dict(type={"name": "STATUS_SCHEDULED"}),
                    )
                ],
            )
            body = dict(
                season={"year": 2026},
                team={"id": tid},
                events=[event] if phase == "3" else [],
            )
        return label, body, {"url": url}

    with patch.object(source, "fetch", side_effect=source_fixture):
        rows, issues = source.collect(DAY, tmp_path / "raw")
    assert issues == [] and len(rows) == 1 and rows[0]["division"] == "FBS/FCS"
    assert freeze(rows, EARLY)["scheduled"] == 1


def test_score_draws_reproducible_without_target_day_results():
    hist = []
    for i in range(42):
        start = EARLY - dt.timedelta(days=i + 1)
        hist.append(
            dict(
                game(str(100 + i)),
                kickoff=start.isoformat(),
                final=True,
                home_score=20 + i % 7,
                away_score=10 + i % 5,
            )
        )
    first = fit_scores(hist, DAY, EARLY)(game(), run.COUNT)
    leak = dict(game("99"), final=True, home_score=99, away_score=2)
    again = fit_scores(hist + [leak], DAY, LATE)(game(), run.COUNT)
    assert first[1] == again[1] and np.array_equal(first[0], again[0])
    assert first[0].shape == (run.COUNT, 2)


def test_trusted_daily_and_early_jobs_use_same_preservation_path():
    base = Path(__file__).resolve().parents[1] / ".github/workflows"
    load = lambda name: yaml.load((base / name).read_text(), Loader=yaml.BaseLoader)
    daily = load("daily-card.yml")["jobs"]
    assert daily["cfb_full_slate"]["uses"] == "./.github/workflows/cfb-full-slate.yml"
    assert "cfb_full_slate" in daily["finalize"]["needs"]
    wf = load("cfb-full-slate.yml")
    assert len(wf["on"]["schedule"]) == 2
    assert wf["jobs"]["publish"]["concurrency"]["cancel-in-progress"] == "false"


def test_restore_uses_trusted_workflow_and_matching_dated_attempt(
    tmp_path, monkeypatch
):
    from zipfile import ZipFile
    from scripts import cfb_restore_originals as archive

    repo = "owner/sports"
    monkeypatch.setenv("GITHUB_REPOSITORY", repo)
    monkeypatch.setenv("DEFAULT_BRANCH", "main")
    trusted = dict(
        id=42, head_branch="main", head_repository={"full_name": repo}, event="schedule"
    )
    item = dict(id=91, name=f"evidence-cfb-full-{DAY}-42-1", expired=False)

    def pages(url, key):
        if "daily-card.yml" in url:
            return [dict(trusted, id=92, event="pull_request")]
        if "cfb-full-slate.yml" in url:
            return [trusted]
        assert "/42/artifacts?" in url
        return [item, dict(item, id=93, name=f"evidence-cfb-full-{DAY}-142-1")]

    monkeypatch.setattr(archive, "pages", pages)
    snap = freeze([game()], EARLY)
    snap.update(run_id="42", attempt="1")

    def download(cmd, stdout, check):
        assert "/91/zip" in cmd[-1] and check
        with ZipFile(stdout, "w") as z:
            z.writestr("snapshot.json.gz", gzip.compress(json.dumps(snap).encode()))

    monkeypatch.setattr(archive.subprocess, "run", download)
    archive.restore(DAY, tmp_path / "prior")
    prior = {}
    assert run.prior_records(tmp_path / "prior", DAY, prior) == snap["originals"]
    assert prior == snap["censuses"]
