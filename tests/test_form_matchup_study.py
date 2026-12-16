"""Synthetic isolation tests. No real sporting forecast is generated here."""
from copy import deepcopy
from datetime import date, timedelta

from research.form_matchup_study import as_of_profiles, evaluate


def _fixture():
    rows = []
    for days in range(78):
        a = (days * 7 % 19) + 12
        b = (days * 3 % 17) + 13
        rows.append(dict(event_id=str(days), date=(date(2020, 1, 1)+timedelta(days=days)).isoformat(),
                         season="late" if days >=60 else "early", home="Alpha", away="Beta",
                         home_score=a, away_score=b, home_rate=a, away_rate=b, base_p=.54,
                         base_margin=2., base_total=44., home_ml=-110, away_ml=100,
                         home_spread=-3, total_line=43.5))
    return rows


def test_dates_windows_and_membership():
    fixture = _fixture()
    history = list(as_of_profiles(fixture))
    home, away = history[35][1]
    assert home["event_ids"] == away["event_ids"] == [str(i) for i in range(34, 19, -1)]
    for n in (5, 10, 15):
        assert home["windows"][n]["scored"] == sum(g["home_rate"] for g in fixture[35-n:35])/n
    assert home["bands"][1]["attack"] == sum(
        g["home_rate"] - sum(r["home_rate"] for r in fixture[i-15:i])/15
        for i, g in enumerate(fixture) if 25 <= i <= 29)/5
    assert history[19][1] is None


def test_results_update_after_freeze_and_prices_never_change_any_predictions():
    games = _fixture()
    original, _, meta = evaluate(games, "late")
    revised = deepcopy(games)
    for row in revised:
        row.update(home_ml=-999, away_ml=None, home_spread=99, total_line=999)
    altered, _, other_meta = evaluate(revised, "late")
    assert meta == other_meta and all(a["preds"] == b["preds"] for a, b in zip(original, altered))
    for row in revised[70:]:
        row["home_score"] = row["home_rate"] = 100.
    later, _, final_meta = evaluate(revised, "late")
    assert meta == final_meta
    assert [r["preds"] for r in original[:11]] == [r["preds"] for r in later[:11]]
    assert original[11]["profiles"] != later[11]["profiles"]
    assert meta["training_last_date"] < meta["evaluation_first_date"]


def test_coverage_with_missing_rate_or_missing_control():
    games = _fixture()
    games[62]["base_p"] = None
    games[63]["home_rate"] = None
    out, held, meta = evaluate(games, "late")
    assert meta["paired_events"] + meta["evaluation_held"] == meta["evaluation_events"]
    assert {"61", "63"}.issubset(r["event_id"] for r in out)
    assert [r["reasons"] for r in held if r["event_id"] == "62"] == [["missing_paired_control"]]
    assert [r["reasons"] for r in held if r["event_id"] == "64"] == [["incomplete_adjusted_15_game_history"]]


def test_parent_embargo_applies_to_both_team_history_and_opponent_adjustments():
    fixture = _fixture()
    for g in fixture:
        day = date.fromisoformat(g["date"])
        g["start_utc"] = day.isoformat() + "T00:00:00+00:00"
        g["history_before_utc"] = (day-timedelta(days=2)).isoformat() + "T00:00:00+00:00"
    hp, _ = list(as_of_profiles(fixture))[45][1]
    assert hp["event_ids"] == [str(i) for i in range(42, 27, -1)]
    target = (sum(fixture[j]["home_rate"] for j in range(25, 40))/15)
    # At game 42 the latest admissible game is 39 (41 and 40 excluded).
    expected = fixture[42]["home_rate"] - target
    for i in (38, 39, 40, 41):
        expected += fixture[i]["home_rate"] - sum(fixture[j]["home_rate"] for j in range(i-17, i-2))/15
    assert abs(hp["bands"][0]["attack"] - expected / 5) < 1e-10


def test_independent_winner_points_and_inseason_holdout_do_not_borrow_missing_heads():
    games = _fixture()
    for g in games:
        g["base_margin"] = g["base_total"] = None
    window=(games[60]["date"],games[70]["date"])
    scored, _, meta = evaluate(games,"july",heads=("p",),window=window)
    assert len(scored) == meta["paired_events"] == 11
    assert meta["training_last_date"] < window[0]
    assert all(set(arm)=={"p"} for r in scored for arm in r["preds"].values())
    scored, holds, meta = evaluate(games,"july",heads=("margin",),window=window)
    assert not scored and meta["status"]=="BLOCKED"
    assert len([r for r in holds if r["phase"]=="evaluation"])==11


def test_three_way_preserves_draw_class_and_identity():
    from research.form_matchup_reporting import summarize

    games = _fixture()
    for i,r in enumerate(games):
        if i%4==0:
            r["away_score"] = r["home_score"]
            r["away_rate"] = r["home_rate"]
        r["base_p"],r["base_draw_p"] = .48,.29
        r.update(home_ml_decimal=2.05,draw_ml_decimal=3.15,away_ml_decimal=3.25)
    out,_,_ = evaluate(games,"late",heads=("p",),three_way=True)
    for row in out:
        for arm in row["preds"].values():
            assert abs(sum(arm.values())-1)<1e-12
    report = summarize(out,"mls",heads=("p",),three_way=True)
    assert report["ties"]>0 and report["winner_scoring_events"]==len(out)
    assert report["decisive_winners"]+report["ties"]==len(out)
    assert report["moneyline_price_bands"]["available"]==len(out)
    assert report["arms"]["baseline"]["margin_mae"] is None


def test_doubleheader_requires_distinguishable_original_starts():
    import pytest
    g=_fixture()[0]
    twin=dict(g,event_id="twin")
    with pytest.raises(ValueError,match="ambiguous"): list(as_of_profiles([g,twin]))
    g.update(start_utc="2020-01-01T13:00:00+00:00", history_before_utc="2020-01-01T00:00:00+00:00")
    twin.update(start_utc="2020-01-01T20:00:00+00:00", history_before_utc="2020-01-01T00:00:00+00:00")
    assert len(list(as_of_profiles([g,twin])))==2
