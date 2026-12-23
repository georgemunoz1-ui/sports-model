"""Synthetic mechanics only. These fake fixtures can never authorize a release."""
import datetime as dt
import hashlib
import io
import json
from pathlib import Path

import pytest

from scripts import source_college_football as cf

DAY = "2026-12-22"
START = "2026-12-23T01:30:00+00:00"
BEFORE = "2026-12-22T22:00:00+00:00"


def dump(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(obj))
    return cf._sha(path)


def scan(root, league, raw, *, age=0):
    src = root / "schedule"
    src.mkdir(exist_ok=True)
    file = league + ".raw"
    (src / file).write_bytes(raw)
    day = dt.date.fromisoformat(DAY)
    url = cf.schedules.routes(day)[league]
    events = cf.schedules.parse(raw, league, day)
    retrieved = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=age)
    record = dict(league=league, date_et=DAY, url=url, final_url=url, http=200, file=file,
                  status="PARSED" if events else "NO_MATCHED_FIXTURES", events=events,
                  sha256=hashlib.sha256(raw).hexdigest(), retrieved_utc=retrieved.isoformat())
    dump(src / "report.json", dict(schema="research.source_schedules.v1", forecast_input=False,
                                 parser_sha256=cf._sha(Path(cf.schedules.__file__)), sources=[record]))


NFL = dict(event_id="G1", start_time_utc=START, home_team="H", away_team="A")
CSV = b"game_id,gameday,gametime,home_team,away_team,home_score,spread_line\nG1,2026-12-22,20:30,H,A,900,50\n"


def test_nfl_scan_does_not_expose_score_or_market(tmp_path):
    scan(tmp_path, "NFL", CSV)
    pre = cf.preflight("nfl", DAY, tmp_path, tmp_path, games=[NFL])
    assert pre["status"] == "MATCHED"
    assert "score" not in json.dumps(pre) and "spread" not in json.dumps(pre)
    assert cf.evidence(pre, tmp_path, {})["status"] == "UNAVAILABLE"
    swapped = dict(NFL, home_team="A", away_team="H")
    mismatch = cf.preflight("nfl", DAY, tmp_path, tmp_path, games=[swapped])
    assert mismatch["status"] == "REVIEW" and mismatch["block_inference"]
    assert cf.evidence(mismatch, tmp_path, {"verified_event_ids": ["G1"]})["reason"] == "SCHEDULE_CONFLICT"


@pytest.mark.parametrize("case", ["stale", "future", "raw", "parsed", "wrong_date", "duplicate", "missing"])
def test_no_admission_from_invalid_source(tmp_path, case):
    if case != "missing":
        scan(tmp_path, "NFL", CSV, age={"stale": 7, "future": -1}.get(case, 0))
        path = tmp_path / "schedule/report.json"
        report = cf._read(path)
        source = report["sources"][0]
        if case == "raw":
            (tmp_path / "schedule/NFL.raw").write_bytes(b"replaced")
        if case == "parsed":
            source["events"][0]["provider_id"] = "different"
        if case == "wrong_date":
            source["date_et"] = "2026-12-23"
        if case == "duplicate":
            report["sources"].append(source)
        dump(path, report)
    assert cf.preflight("nfl", DAY, tmp_path, tmp_path, games=[NFL])["status"] == "UNAVAILABLE"


def test_cbb_tip_and_exact_ncaa_identity(tmp_path):
    event = dict(gameID="77", away={"names": {"seo": "away"}}, home={"names": {"seo": "home"}},
                 startDate="12/22/2026", startTimeEpoch=1797989400)
    raw = json.dumps(dict(games=[dict(game=event)])).encode()
    scan(tmp_path, "CBB", raw)
    recon = tmp_path / "reconciliation"
    box = dict(contestId=77, startTimeEpoch=1797989400, teams=[
        dict(isHome=True, seoname="home"), dict(isHome=False, seoname="away")])
    file = recon / "raw/test.json"
    key = dump(file, dict(data=dict(contests=[box])))
    file.rename(file.with_name(key + ".json"))
    row = dict(event_id="CBB:123", ncaa_contest_id=77, candidate_contest_ids=[77], ncaa_scoreboard_sha256=key,
               ncaa_start_time_utc=START, tip_accepted=True, start_time_utc="2026-12-23T01:30:30Z",
               pregame_cutoff_utc=START)
    for delta, expected in [(0, "MATCHED"), (60, "REVIEW")]:
        event["startTimeEpoch"] = 1797989400 + delta
        scan(tmp_path, "CBB", json.dumps(dict(games=[dict(game=event)])).encode())
        coverage = dump(recon / "coverage.json", dict(events=[row]))
        dump(recon / "manifest.json", dict(coverage_sha256=coverage))
        p = cf.preflight("cbb", DAY, tmp_path, tmp_path)
        assert p["status"] == expected, p
        if not delta:
            assert p["events"][0]["deadline_utc"] == START


def test_cfb_feature_replay_and_reject_bowl(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    from models.current.cfb import feature_row
    fixture = dict(game_id=123, home_team="Eastern", away_team="Western", start_date=START, season=2026,
                   week=8, season_type="regular", conference_game=True, neutral_site=True, start_time_tbd=False,
                   away_id=1, home_id=2, away_division="fbs", home_division="fbs")
    e = dict(event_id="CFB:123", start_time_utc=START, slate_date=DAY,
             **{k: fixture[k] for k in ["week", "season", "neutral_site", "conference_game", "home_team", "away_team"]})
    for phase, status in [("postseason", "REVIEW"), ("regular", "MATCHED")]:
        b = io.BytesIO()
        pq.write_table(pa.Table.from_pylist([dict(fixture, season_type=phase)]), b)
        scan(tmp_path, "CFB", b.getvalue())
        pre = cf.preflight("cfb", DAY, tmp_path, tmp_path, package=dict(events=[e]))
        assert pre["status"] == status
        assert pre["block_inference"] is (phase == "postseason")
    state = {k: {} for k in ("last", "last_season", "elo", "ewpf", "ewpa", "ewm")}
    state["elo"] = {"Eastern": 1580., "Western": 1520.}
    state["last"] = {"Eastern": "2026-12-10T12:00Z", "Western": "2026-12-12T12:00Z"}
    params = dict(hfa=55, regress=.75)
    features = feature_row(state, e, params)
    src = dict(source=pre["source_url"], sha256=pre["source_sha256"], fetched_at_utc=BEFORE)
    pkg = dict(team_state=state, parameters=params, events=[e], source_fetches=[src],
               fitted_model={}, model_sha256=cf._digest(dict(model={}, state=state, parameters=params)),
               model_lineage=dict(current_finals_assimilated=12))
    package_sha = dump(tmp_path / "packages/cfb/package.json", pkg)
    row = dict(e, model_state_config_hash=pkg["model_sha256"], model_input_snapshot=features,
               forecast_status="FORECAST_GENERATED", diagnostics=dict(package_sha256=package_sha),
               input_snapshot_hash=cf._digest(features))
    card = dict(league="cfb", card_date=DAY, as_of_utc=BEFORE, generated_at_utc=BEFORE, forecasts=[row],
                pit_provenance=dict(source_attestation=dict(status="RAW_BYTES_AND_RECEIPTS_VERIFIED")))
    path = tmp_path / "card/diagnostic_card.json"
    result = dict(verified_event_ids=[row["event_id"]], package_sha256=package_sha, card_sha256=dump(path, card))
    proof = cf.evidence(pre, tmp_path, result)
    assert proof["status"] == "NATIVE_VERIFIED", proof
    assert proof["events"][0]["inputs"]["features"]["rest_days_diff"] == 2
    assert proof["scan_as_model_input"] is False
    features["neutral_site"] = 0.
    row["input_snapshot_hash"] = cf._digest(features)
    result["card_sha256"] = dump(path, card)
    assert cf.evidence(pre, tmp_path, result)["events"][0]["reason"] == "CFB_FEATURE_REPLAY"


def test_nfl_requires_native_weekly_trace(tmp_path):
    scan(tmp_path, "NFL", CSV)
    pre = cf.preflight("nfl", DAY, tmp_path, tmp_path, games=[NFL])
    src = dict(source=pre["source_url"], sha256="different-native-schedule", fetched_at_utc=BEFORE)
    root = tmp_path / "card"
    f = {"home_rest": 7, "away_rest": 6}
    trace = dict(event_id="G1", input_snapshot_hash=cf._digest(f), model_state_config_hash="m",
                 model_id="frozen", draw_manifest_sha256="draws")
    pkg = dict(model_digest="m", source_fetches=[src], events=[NFL])
    row = {**NFL, **trace, "forecast_status": "FORECAST_GENERATED", "model_input_snapshot": f,
           "diagnostics": dict(features=f, assimilation={"state_id": "s"})}
    card = dict(league="NFL", card_date=DAY, generated_at_utc=BEFORE, as_of_utc=BEFORE, forecasts=[row],
                pit_provenance=dict(source_attestation=dict(status="RAW_BYTES_AND_RECEIPTS_VERIFIED")))
    result = dict(verified_event_ids=["G1"], state_id="s", card_sha256=dump(root / "diagnostic_card.json", card))
    receipt = dict(forecast_consumption_verified=True, requested_date=DAY, inference_traces=[trace],
                   package_sha256=dump(root / "event_package.json", pkg),
                   card_sha256=result["card_sha256"], state_id="s")
    dump(root / "fresh_run_receipt.json", receipt)
    proof = cf.evidence(pre, tmp_path, result)
    assert proof["status"] == "NATIVE_VERIFIED"
    assert proof["scan_bytes_equal_native_capture"] is False
    assert proof["events"][0]["inputs"]["features"] == f
    receipt["state_id"] = "wrong"
    dump(root / "fresh_run_receipt.json", receipt)
    assert cf.evidence(pre, tmp_path, result)["status"] == "UNAVAILABLE"


def test_cbb_history_binding_is_separate_from_tip_admission(tmp_path):
    pre = cf.preflight("cbb", DAY, None, tmp_path)
    assert pre["status"] == "UNAVAILABLE"
    recon = tmp_path / "reconciliation"
    eid = "CBB:12"
    official = dict(event_id=eid, ncaa_contest_id=111, ncaa_scoreboard_sha256="official")
    coverage = dump(recon / "coverage.json", dict(events=[official]))
    manifest = dump(recon / "manifest.json", dict(coverage_sha256=coverage))
    file = tmp_path / "inputs/history.json"
    src = dict(file=file.name, sha256=dump(file, [10]), kind="history", retrieved_at_utc=BEFORE)
    history = dump(tmp_path / "inputs/manifest.json", dict(entries=[src]))
    proof = dict(coverage_sha256=coverage, capture_manifest_sha256=manifest,
                 ncaa_contest_id=111, reconciliation_record_sha256=cf._digest(official),
                 pregame_cutoff_utc=START)
    features = dict(id="12", home_state=[.1, .3, 10], away_state=[.2, .4, 11], state_sha256="state", neutral=True)
    row = dict(event_id=eid, model_input_snapshot=features, forecast_status="FORECAST_GENERATED",
               start_time_utc=START, model_state_config_hash=cf._digest({}),
               input_snapshot_hash=cf._digest(features), schedule_reconciliation=proof)
    card = dict(league="CBB", date=DAY, generated_at_utc=BEFORE, as_of_utc=BEFORE, forecasts=[row], model={},
                input_manifest_sha256=history, history_games_sha256="used", state_sha256="state",
                reconciliation_manifest_sha256=manifest, reconciliation_coverage_sha256=coverage)
    result = dict(verified_event_ids=[eid], card_sha256=dump(tmp_path / "native/card.json", card))
    dump(tmp_path / "verification.json", dict(status="PASS", card_sha256=result["card_sha256"], forecasts_replayed=1))
    data = cf.evidence(pre, tmp_path, result)
    assert data["status"] == "NATIVE_VERIFIED", data
    assert not data["scan_as_model_input"]
    assert data["events"][0]["inputs"]["home_state"] == features["home_state"]
    dump(file, [11])
    assert cf.evidence(pre, tmp_path, result)["reason"] == "CBB_HISTORY_BINDING"
