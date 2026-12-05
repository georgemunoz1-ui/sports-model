from copy import deepcopy
from datetime import datetime, timedelta, timezone, date
import json

import pytest

from research import cbb_calibration_extension as study
from research.cbb_total_attribution import paired_components
from scripts import score_frozen_cbb_closes as grader

OPEN = study.BASE.parent / "cbb_study_receipts/2026-12-05"
AS_OF = datetime(2027, 2, 1, tzinfo=timezone.utc)


def test_pregame_snapshot_preserves_exact_source_and_clock():
    pre = json.loads((OPEN / "pregame/pregame.json").read_bytes())
    panel = grader.pinned(OPEN / "pregame/panel.json.gz", pre["files"]["panel.json.gz"])
    market = grader.pinned(
        OPEN / "pregame/public-market.json", pre["files"]["public-market.json"]
    )
    assert (
        len(study.public_offers(panel, market)) == pre["public_pretip_spreads"] == 102
    )
    bad = deepcopy(market)
    bad["created_at_utc"] = "2026-12-06T10:00:00Z"
    with pytest.raises(ValueError, match="time"):
        study.public_offers(panel, bad)
    offers = next(
        r["contracts"]
        for r in market["rows"]
        if any(q["product"] == "margin" for q in r["contracts"])
    )
    next(q for q in offers if q["product"] == "margin" and q["side"] == "away")[
        "line"
    ] += 1
    with pytest.raises(ValueError, match="lines"):
        study.public_offers(panel, market)


def test_initial_window_is_excluded_and_pace_decomposition_is_additive():
    with pytest.raises(ValueError, match="WINDOW"):
        study.summarize(
            [json.loads((OPEN / "opening/study-day.json").read_bytes())], AS_OF
        )
    pace, eff = paired_components(70, 2.15, 68, 1.97)
    assert pace + eff == pytest.approx(70 * 2.15 - 68 * 1.97)


def fixture_day(d, n):
    actual = json.loads((OPEN / "opening/study-day.json").read_bytes())
    ids = [f"CBB:{d}/{i}" for i in range(n)]
    g = actual["grade"]
    g.update(
        date=str(d),
        status="FINALIZED",
        counts=dict(
            scheduled=n,
            eligible=n,
            verified_finals=n,
            spread_close=0,
            total_close=0,
            spread_graded=0,
            total_graded=0,
            spread_decisive=0,
            total_decisive=0,
        ),
    )
    g["input_sha256"].update(protocol=study.PROTOCOL_SHA, finals="f" * 64)
    g["totals"] = [dict(event_id=e, matched_close=False) for e in ids]
    rows = [
        dict(
            event_id=e,
            books=["DraftKings"],
            n_books=1,
            side="home",
            market="spread",
            response_sha256="e" * 64,
            outcome="loss" if i % 2 else "win",
            **{a: {"p_decisive": 0.5} for a in study.ARMS},
        )
        for i, e in enumerate(ids)
    ]
    actual.update(
        date=str(d),
        eligible_ids=ids,
        public=dict(source=study.PUBLIC, offered=n, contracts=rows),
    )
    actual["written_at_utc"] = str(d) + "T23:59:59Z"
    return actual


def test_499_and_interim_never_fit_and_independent_500th_enables_only_public(
    monkeypatch,
):
    calls = []

    def trace(rows, market):
        calls.append(len(rows))
        return {"n": len(rows)}

    monkeypatch.setattr(study, "closing_contract_summary", trace)
    ds = [date(2026, 12, 19) + timedelta(days=i) for i in range(42)]
    reports = [fixture_day(d, 12 if i < 37 else 11) for i, d in enumerate(ds)]
    assert (
        study.summarize(reports, AS_OF)["cohorts"][study.PUBLIC]["paired_decisive"]
        == 499
    )
    assert not calls
    reports[-1] = fixture_day(ds[-1], 12)
    assert (
        study.summarize(reports[:-1], AS_OF)["cohorts"][study.PUBLIC]["calibration"]
        is None
    )
    assert not calls
    result = study.summarize(reports, AS_OF)
    assert result["cohorts"][study.AUTH]["calibration"] is None and calls == [500]
    reports[-1]["public"]["contracts"][0]["outcome"] = "push"
    assert (
        study.summarize(reports, AS_OF)["cohorts"][study.PUBLIC]["paired_decisive"]
        == 499
    )
    assert calls == [500]
    with pytest.raises(ValueError, match="duplicate date"):
        study.summarize(reports + [reports[0]], AS_OF)
