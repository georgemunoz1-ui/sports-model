"""Run a separately identified, market-free starter shadow before stage sealing."""
from copy import deepcopy
import hashlib
import os
import shutil
import json
from pathlib import Path

from scripts import daily_card_workflow as daily
from .hosted import RESEARCH, ERRORS, require

SCHEMA = "nfl.confirmed_personnel_stage.v1"
ROOT = Path(__file__).resolve().parents[2]


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def _prepare(day, inputs, stage, card):
    from scripts import nfl_personnel_evidence as personnel
    from scripts.daily_nfl_recovery import CHECKOUT_SHA, SEED_ID, MODEL_SHA256, MODEL_FILE_SHA256
    from scripts.nfl_contract_products import _daily_events
    directory = stage/"inference-checkpoints/session"
    daily.verify_manifest(directory)
    header = daily.read(directory/"session.json")
    path = directory/"event_package.json"
    package = daily.read(path)
    binding = header["binding"]
    cutoff = card["as_of_utc"]
    require(header["package_sha256"] == daily.digest(path) and
            daily.instant(header["as_of_utc"]) == daily.instant(cutoff) and binding["date"] == day and
            binding["checkout"] == CHECKOUT_SHA and binding["seed_id"] == SEED_ID and
            binding["model_file_sha256"] == MODEL_FILE_SHA256 and
            package["model_digest"] == MODEL_SHA256 and binding["action_authority"] is False,
            "STARTER_SESSION_BINDING")
    evidence = dict(package_sha256=header["package_sha256"], state_id=binding["state_id"],
                    seed_id=SEED_ID, parameters_sha256=binding["parameters_sha256"])
    schedule = personnel._sources(day, inputs, cutoff, evidence)
    folder, report = personnel._capture(day, inputs, evidence)
    require(daily.instant(report["finished_at_utc"]) <= daily.instant(package["captured_at_utc"])
            <= daily.instant(cutoff), "PERSONNEL_SOURCE_AFTER_PACKAGE")
    require(report.get("inactive_source", {}).get("status") == "CAPTURED_SOURCE_ONLY",
            "OFFICIAL_INACTIVES_UNAVAILABLE")
    articles = {}
    for kind in ("weekly", "inactive"):
        raw, meta = personnel._article(folder, report, kind, day, cutoff)
        meta.update(season=report["season"], week=report["week"])
        articles[kind] = (raw, meta)
        evidence[kind] = meta
    return package, _daily_events(package, day, card), schedule, folder, report, articles, evidence


def _one(row, prepared, cutoff, stage, cache):
    from scripts import nfl_personnel_evidence as personnel
    from scripts.nfl_starter_capture import load_starters
    from scripts.nfl_official_status import attach_capture, bind_weekly_report
    from scripts.card_admission import COMBINED
    from scripts.daily_nfl_recovery import MODEL_SHA256, MODEL_FILE_SHA256
    from scripts.nfl_contract_products import producer_environment
    from models.nfl.contextual.model import load_artifact
    from .personnel_inference import infer

    package, events, schedule, folder, report, articles, evidence = prepared
    key = row["event_id"]
    event = events[key]
    start = daily.instant(event["start_time_utc"])
    require(daily.now() < start and start == daily.instant(row["start_time_utc"]), "AFTER_START")
    require(row["forecast_status"] == "FORECAST_GENERATED" and
            row["model_state_config_hash"] == MODEL_SHA256, "UNBOUND_NATIVE_PARENT")
    review = personnel._event(row, schedule, evidence["schedule_sha256"], articles, cutoff)
    require(review["weekly_verified"] and all(t["inactive_players"] for t in review["teams"].values()),
            "BOTH_TEAM_REPORTS_REQUIRED")
    roster = load_starters(schedule[key], review, folder, report, cutoff)
    require(roster["status"] == "VERIFIED", "STARTERS_UNCONFIRMED:"+str(roster.get("reasons", [])))
    roster_hash = _digest(roster)
    local = deepcopy(package)
    packet = local["event_inputs"][key]
    require(packet["context"]["weekly_state"]["state_id"] == evidence["state_id"], "STATE_ID")
    work = stage/"starter-evidence"/hashlib.sha256(key.encode()).hexdigest()
    attach_capture(local, event, folder/"weekly", work)
    context, trace = bind_weekly_report(packet["official_game_status"], work, work, event,
                                        packet, cutoff, COMBINED)
    if not cache:
        data = ROOT/"data/nfl/contextual_v1"
        model, params = data/"model_packed.json", data/"recovered_parameters.json"
        require(daily.digest(model) == MODEL_FILE_SHA256 and
                daily.digest(params) == evidence["parameters_sha256"], "PERSONNEL_FIT_FILES")
        cache.update(model=load_artifact(model), params=daily.read(params))
    with producer_environment(work, evidence["seed_id"]):
        result = infer(cache["model"], cache["params"], packet["base"], context,
                       event, cutoff, roster, roster_sha256=roster_hash, artifact_sha256=MODEL_SHA256)
    # The coverage reader downloads evidence-* only. Preserve all the sources
    # on first success, including the exact hashes of both announcements.
    if (folder/"stage_manifest.json").is_file() and not (stage/"starter-capture").exists():
        shutil.copytree(folder, stage/"starter-capture", symlinks=True)
    computed = daily.now()
    require(computed < start, "PERSONNEL_COMPUTE_AFTER_START")
    return dict(status="RESEARCH_ONLY", computed_utc=computed.isoformat(), roster=roster,
                weekly_trace=trace, result=result)


def run_stage(day, inputs, stage, path, card):
    rows, cache = {}, {}
    try:
        prepared = _prepare(day, inputs, stage, card)
        sources = prepared[-1]
        error = None
    except ERRORS as exc:
        sources, error = {}, f"{type(exc).__name__}: {exc}"
    for row in card["forecasts"]:
        key = row["event_id"]
        require(key not in rows, "DUPLICATE_STARTER_EVENT")
        try:
            if error:
                raise ValueError(error)
            rows[key] = _one(row, prepared, card["as_of_utc"], stage, cache)
        except ERRORS as exc:
            rows[key] = dict(status="HOLD", reason=str(exc) or type(exc).__name__)
    out = dict(RESEARCH, schema=SCHEMA, date=day, cutoff_utc=card["as_of_utc"],
               trigger=os.getenv("GITHUB_EVENT_NAME"), source_run=os.getenv("GITHUB_RUN_ID"),
               source_attempt=os.getenv("GITHUB_RUN_ATTEMPT"), code=os.getenv("GITHUB_SHA"),
               native_card_sha256=daily.digest(path), sources=sources, events=rows)
    count = sum(r["status"] == "RESEARCH_ONLY" for r in rows.values())
    dest = stage/"nfl-confirmed-starters.json"
    daily.write(dest, out)
    return dict(nfl_starter_path=dest.name, nfl_starter_sha256=daily.digest(dest),
                nfl_starter_computed_utc={k:v["computed_utc"] for k,v in rows.items() if "computed_utc" in v},
                nfl_starter_count=count, nfl_starter_hold_count=len(rows)-count)


def verify(out, card, receipt):
    rows = {r["event_id"]: r for r in card["forecasts"]}
    require(out["schema"] == SCHEMA and all(out[k] == v for k,v in RESEARCH.items())
            and out["native_card_sha256"] == receipt["card_sha256"]
            and out["cutoff_utc"] == card["as_of_utc"] and rows.keys() == out["events"].keys(),
            "STARTER_STAGE_BINDING")
    count = 0
    for key, item in out["events"].items():
        if item["status"] == "HOLD":
            require(bool(item["reason"]) and set(item) == {"status","reason"}, "STARTER_HOLD")
            continue
        from scripts.daily_nfl_recovery import MODEL_SHA256
        from .personnel_inference import MODEL
        result = item["result"]
        native = rows[key]
        roster = item["roster"]
        require(result["model_id"] == MODEL and result["trace"]["artifact_sha256"] == MODEL_SHA256
                and result["trace"]["weekly_state_id"] == out["sources"]["state_id"]
                and result["trace"]["feature_sha256"] == _digest(result["features"])
                and roster["status"] == "VERIFIED" and roster["event_id"] == key
                and daily.instant(roster["retrieved_at_utc"]) <= daily.instant(out["cutoff_utc"])
                and daily.instant(roster["start_time_utc"]) == daily.instant(native["start_time_utc"])
                and set(roster["teams"]) == {native["home_team"], native["away_team"]}
                and all(t["qb_confirmed"] is True and t["qb_id"] in t["active_ids"]
                        and t["qb_id"] not in t["inactive_ids"] for t in roster["teams"].values()),
                "STARTER_TRACE")
        require(item["status"] == result["status"] == "RESEARCH_ONLY"
                and result["event"]["event_id"] == key and result["action_authority"] is False
                and result["market_input"] is False and result["official_units"] == 0
                and result["publication_eligible"] is False and result["cutoff_utc"] == out["cutoff_utc"]
                and result["trace"]["roster_sha256"] == _digest(item["roster"])
                and result["identity"] == _digest({k:v for k,v in result.items() if k != "identity"})
                and daily.instant(card["generated_at_utc"]) <= daily.instant(item["computed_utc"])
                < daily.instant(rows[key]["start_time_utc"])
                and daily.instant(item["computed_utc"]) <= daily.instant(receipt["finished_at_utc"]),
                "STARTER_RESULT_BINDING")
        count += 1
    require(count == receipt["nfl_starter_count"] and len(rows)-count == receipt["nfl_starter_hold_count"],
            "STARTER_COUNTS")
