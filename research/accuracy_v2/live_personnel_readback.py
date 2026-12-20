"""Recompute already-issued NFL shadows. No network, issuance or live authority."""
from copy import deepcopy
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts import daily_card_workflow as daily
from .hosted import ERRORS, require

TARGETS = {
    "2026_15_JAX_HOU": "CONFIRMED_QB_IDENTITY_CONFLICT_NO_CAUSAL_ATTRIBUTION",
    "2026_15_CLE_NYG": "OPEN_HYPOTHESIS",
    "2026_15_DET_MIN": "OPEN_HYPOTHESIS",
    "2026_15_DAL_LA": "OPEN_HYPOTHESIS",
}


def _compare(a, b):
    if isinstance(a, dict):
        require(a.keys() == b.keys(), "TRACE_KEYS")
        for k in a:
            _compare(a[k], b[k])
    elif type(a) is float:
        require(type(b) in (float,int) and isclose(a,b,abs_tol=1e-10,rel_tol=1e-12), "TRACE_FLOAT")
    else:
        require(a == b, "TRACE_MISMATCH")


def _prepare(inputs, root, coverage, out):
    from scripts import nfl_personnel_evidence as p
    from scripts.daily_nfl_recovery import CHECKOUT_SHA, SEED_ID, MODEL_FILE_SHA256, MODEL_SHA256
    from models.nfl.contextual.model import load_artifact
    from models.nfl.contextual.recovered_inference import digest
    from scripts.research_coverage_readback import manifest
    day, run, attempt = (coverage[k] for k in ("date","source_run_id","source_run_attempt"))
    raw = inputs/f"evidence-raw-operational-{day}-{run}-{attempt}"
    folder = root/"starter-capture"
    manifest(folder)
    report = daily.read(folder/"capture_result.json")
    cutoff = out["cutoff_utc"]
    src = out["sources"]
    evidence = {}
    schedule = p._sources(day,raw/day,cutoff,evidence)
    require(daily.digest(folder/"stage_manifest.json") == src["weekly_stage_manifest_sha256"]
            and daily.digest(raw/"stage_manifest.json") == report["operational_stage_manifest_sha256"]
            == coverage["stages"]["raw-operational"]["manifest_sha256"]
            and report["schedule_sha256"] == evidence["schedule_sha256"] == src["schedule_sha256"]
            and report["date"] == day and report["source_code_sha"] == coverage["source_code_sha"]
            and report["run_id"] == run and report["run_attempt"] == attempt, "RAW_STAGE")
    articles = {}
    for kind in ("weekly","inactive"):
        blob, meta = p._article(folder,report,kind,day,cutoff)
        meta.update(week=report["week"],season=report["season"])
        require(meta == src[kind], "EDITION_CHANGED")
        articles[kind] = blob, meta
    session = root/"inference-checkpoints/session"
    daily.verify_manifest(session)
    header = daily.read(session/"session.json")
    data = Path(__file__).resolve().parents[2]/"data/nfl/contextual_v1"
    model, params = data/"model_packed.json", data/"recovered_parameters.json"
    b = header["binding"]
    require(daily.digest(session/"event_package.json") == header["package_sha256"] == src["package_sha256"]
            and daily.instant(header["as_of_utc"]) == daily.instant(cutoff)
            and b["checkout"] == CHECKOUT_SHA and b["state_id"] == src["state_id"]
            and b["seed_id"] == src["seed_id"] == SEED_ID
            and daily.digest(model) == MODEL_FILE_SHA256
            and daily.digest(params) == b["parameters_sha256"] == src["parameters_sha256"], "SESSION")
    fit = load_artifact(model)
    require(digest(fit) == MODEL_SHA256, "MODEL")
    return schedule, folder, report, articles, daily.read(session/"event_package.json"), fit, daily.read(params)


def _replay(bundle, root, row, item, src, cutoff):
    from scripts import nfl_personnel_evidence as p
    from scripts.nfl_starter_capture import load_starters
    from scripts.nfl_official_status import attach_capture, bind_weekly_report
    from scripts.nfl_contract_products import producer_environment
    from scripts.card_admission import COMBINED
    from scripts.daily_nfl_recovery import MODEL_SHA256
    from models.nfl.contextual.recovered_inference import digest
    from .personnel_inference import infer, _apply
    from models.nfl.contextual.features import AVAIL_FEATURES, QB_FEATURES
    schedule, folder, report, articles, package, fit, recovered = bundle
    key = row["event_id"]
    review = p._event(row,schedule,src["schedule_sha256"],articles,cutoff)
    roster = load_starters(schedule[key],review,folder,report,cutoff)
    require(roster == item["roster"] and roster["status"]=="VERIFIED" and review["weekly_verified"],
            "SOURCE_REPLAY")
    result = item["result"]
    event, = [e for e in package["events"] if e["event_id"] == key]
    require(event == result["event"] and row["model_state_config_hash"] == MODEL_SHA256, "EVENT_BINDING")
    local = deepcopy(package)
    packet = local["event_inputs"][key]
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        attach_capture(local,event,folder/"weekly",work)
        ctx, trace = bind_weekly_report(packet["official_game_status"],work,work,event,packet,cutoff,COMBINED)
        applied, _ = _apply(ctx,event,cutoff,roster)
        require(item["weekly_trace"] == trace and ctx["weekly_state"]["state_id"] == src["state_id"]
                and digest(ctx)==result["trace"]["parent_context_sha256"]
                and digest(applied)==result["trace"]["applied_context_sha256"], "CONTEXT_BINDING")
        # Never open a producer-supplied absolute path on this reader.
        ctx["weekly_state"]["store"] = str((root/"state").resolve())
        with producer_environment(work,src["seed_id"]):
            replay = infer(fit,recovered,packet["base"],ctx,event,cutoff,roster,
                           roster_sha256=digest(roster),artifact_sha256=MODEL_SHA256)
    # Store relocation changes context hashes. The original contexts were checked above.
    for k in ("baseline","features","starter_changes","prediction","joint","joint_delta","contribution_trace"):
        _compare(result[k], replay[k])
    for k in ("feature_sha256","code_sha256","base_sha256","recovered_sha256"):
        require(result["trace"][k] == replay["trace"][k], "INFERENCE_HASH")
    def changed(names):
        return [k for k in names if replay["features"][k] != replay["baseline"]["features"][k]]
    return dict(status="VERIFIED_REPLAY", computed_utc=item["computed_utc"],
                roster_sha256=digest(roster), confirmed={t:v["qb_id"] for t,v in roster["teams"].items()},
                qb_features_changed=changed(QB_FEATURES), availability_features_changed=changed(AVAIL_FEATURES),
                before=replay["baseline"]["joint"], after=replay["joint"], delta=replay["joint_delta"])


def verify_next(inputs, root, coverage, card, receipt, out, games):
    events = {g["event_id"]:dict(status="HOLD",reason="NO_NATIVE_STARTER_EVIDENCE") for g in games}
    rows = {r["event_id"]:r for r in card["forecasts"]}
    bundle = None
    for key, item in (out or {}).get("events",{}).items():
        if item["status"] == "HOLD":
            events[key] = item
            continue
        try:
            require(out["trigger"] in ("schedule","workflow_dispatch")
                    and receipt["producer"]["execution"] == "github_actions"
                    and out["source_run"] == coverage["source_run_id"]
                    and out["source_attempt"] == coverage["source_run_attempt"]
                    and out["code"] == coverage["source_code_sha"]
                    and receipt["nfl_starter_computed_utc"][key] == item["computed_utc"]
                    and key in receipt["verified_event_ids"] and key in events, "NOT_LIVE_HOSTED")
            if bundle is None:
                bundle = _prepare(inputs,root,coverage,out)
            events[key] = _replay(bundle,root,rows[key],item,out["sources"],out["cutoff_utc"])
        except ERRORS as exc:
            events[key] = dict(status="HOLD", reason=str(exc))
    verified = [v for v in events.values() if v["status"]=="VERIFIED_REPLAY"]
    return dict(status="VERIFIED_REPLAY" if verified else "HOLD", verified=len(verified),
                injury_feature_changes=sum(bool(v["availability_features_changed"]) for v in verified),
                events=events, action_authority=False, publication_eligible=False, official_units=0)
