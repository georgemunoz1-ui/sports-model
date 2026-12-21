"""Offline NFL total shadow. Never supplies native admission or a priced contract.

Pass a normalized combined row, the independently pinned fit and the original
evidence root. A missing or refused report suppresses the entire availability
block at each fitted head's center, not a fictitious roster of healthy players.
Recompute all three heads privately because winner weights also move totals.
"""
from copy import deepcopy

from models.common.discrete_research import make_distribution
from models.nfl.contextual.features import AVAIL_FEATURES
from models.nfl.contextual.joint_distribution import kernel
from models.nfl.contextual.recovered_inference import digest, predict, utc
from scripts import card_admission as gate

MODEL = "nfl.total.report_neutral.v1.shadow"
FLAGS = {"report_missing_count", "out_role_unknown_count"}


def shadow_total(row, artifact, root, *, fit_sha256, issued_utc):
    diag = row["diagnostics"]
    fit = artifact["arms"]["combined"]
    names = fit["feature_names"]
    features = diag["features"]
    event = diag["event"]
    cutoff = diag["cutoff_utc"]
    if not (digest(artifact) == fit_sha256 == diag["model_artifact_sha256"]
            and row["model_id"] == diag["model_id"] == fit["model_id"] == gate.COMBINED
            and diag["selected_arm"] == "combined" and fit["market_input"] is False
            and diag["market_input"] is False and set(AVAIL_FEATURES) <= set(names)
            and digest(features) == row["input_snapshot_hash"]
            and features == row["model_input_snapshot"]):
        raise ValueError("REPORT_GUARD_FIT_OR_INPUT")
    season, week, away, home = row["event_id"].split("_")
    if not (event["event_id"] == row["event_id"] and 1 <= int(week) <= 18
            and max(fit["training_seasons"]) < int(season)
            and away == row["away_team"] == event["away_team"]
            and home == row["home_team"] == event["home_team"]
            and utc(cutoff) <= utc(issued_utc) < utc(row["start_time_utc"]) == utc(event["start_time_utc"])):
        raise ValueError("REPORT_GUARD_SCOPE")
    x = {key: features[key] for key in names}
    native = predict(fit, x)
    if native != diag["arms"]["combined"] or native["prediction"] != diag["prediction"]:
        raise ValueError("REPORT_GUARD_REPLAY")

    verified, reason = None, "UNVERIFIED_REPORT"
    if row.get("availability_execution") and x["report_missing_count"] == 0:
        try:
            # Empty review omits quotes. Original checks reparse reports, check
            # clocks, bind both teams and reproduce fitted inputs and joint law.
            verified = gate.verify_nfl_total(row, {}, root, cutoff=cutoff, issued_utc=issued_utc)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            reason = "REPORT_REPLAY_REFUSED:" + type(exc).__name__
    blocked = set(AVAIL_FEATURES) if verified is None else FLAGS
    masked = deepcopy(fit)
    for head in masked["heads"].values():
        head["coefficient"] = [0. if key in blocked else coef
                               for key, coef in zip(names, head["coefficient"], strict=True)]
    guarded = predict(masked, x)
    p = guarded["prediction"]
    scores, weights = kernel(p["home_margin"], p["total_points"], p["home_win"],
                             artifact["final_score_residuals"], artifact["simulation_v2"]["tie_rate"])
    trace = dict(event_id=row["event_id"], cutoff_utc=cutoff, parent_issue_utc=issued_utc,
                 fit_sha256=fit_sha256, features_sha256=digest(features),
                 masked_features=sorted(blocked), observation_state=reason if verified is None else "VERIFIED_WEEKLY",
                 weekly_parent_sha256=verified["distribution_sha256"] if verified is not None else None,
                 counts={k:x[k] for k in sorted(FLAGS)}, native_total_center=native["prediction"]["total_points"],
                 guarded_total_center=p["total_points"], market_input=False, selection="NO_PICK",
                 official_units=0, publication_eligible=False, release="RED/HOLD")
    return make_distribution(scores.sum(axis=1), weights, league="nfl", product="total",
                             settlement="FULL_GAME_OT_REGULAR", model_id=MODEL, provenance=trace)


def stage_report(stage, identity):
    """Read only the completed same-run evidence. Never synthesize held parents."""
    from scripts import daily_card_workflow as daily
    daily.verify_manifest(stage, "stage_manifest.json")
    meta = daily.read(stage/"stage_receipt.json")
    if (meta["stage"] != "nfl" or meta["action_authority"] is not False or
            any(not identity.get(k) or identity[k] != meta[k]
                for k in ("run_id","run_attempt","date","code_sha"))):
        raise ValueError("NFL_STAGE_IDENTITY")
    result = dict(identity=identity, manifest=daily.digest(stage/"stage_manifest.json"),
                  status="HOLD_NO_INDEX", parents=[], holds=[], selection="NO_PICK",
                  action_authority=False, official_units=0, publication_eligible=False,
                  registration_eligible=False, market_overlay=False)
    if not meta.get("nfl_product_index"):
        return result
    from scripts.nfl_contract_products import readback
    from models.nfl.contextual.model import load_artifact
    source = daily.inside(stage, meta["nfl_product_index"])
    if daily.digest(source) != meta["nfl_product_index_sha256"]:
        raise ValueError("NFL_INDEX_BINDING")
    index = daily.read(source)
    if (index["action_authority"] is not False or
            index["binding"]["native_card_sha256"] != daily.digest(stage/"card/diagnostic_card.json")):
        raise ValueError("NFL_NATIVE_CARD_BINDING")
    result["holds"] = [h for h in index["holds"] if h["product"] == "total"]
    artifact = load_artifact(gate.ROOT/"data/nfl/contextual_v1/model_packed.json")
    seen = set()
    for ref in index["receipts"]:
        if ref["product"] != "total":
            continue
        r = readback(source.parent,ref)
        eid = r["event_id"]
        if eid in seen:
            raise ValueError("DUPLICATE_NFL_PARENT")
        seen.add(eid)
        path = daily.inside(source.parent, f"evidence/{eid}/total/selected_parent.json")
        row = daily.read(path)
        parent = r["model_parent"]
        if (row["event_id"] != eid or row["diagnostics"]["cutoff_utc"] != r["input_cutoff_utc"]
                or parent["provenance"]["feature_vector_sha256"] !=
                row["availability_execution"]["feature_vector_sha256"]):
            raise ValueError("NFL_PARENT_BINDING")
        law = shadow_total(row,artifact,path.parent,fit_sha256=digest(artifact),issued_utc=r["issued_utc"])
        old = law["provenance"]["weekly_parent_sha256"]
        if old is not None and old != parent["distribution_sha256"]:
            raise ValueError("NFL_LAW_BINDING")
        result["parents"].append(dict(event_id=eid,receipt=ref["receipt_sha256"],shadow=law))
    result["status"] = "DIAGNOSTIC_ONLY" if seen else "HOLD_NO_COMBINED_PARENT"
    return result


if __name__ == "__main__":
    import json
    import os
    from pathlib import Path
    identity = dict(run_id=os.environ["GITHUB_RUN_ID"],run_attempt=os.environ["GITHUB_RUN_ATTEMPT"],
                    date=os.environ["DATE"],code_sha=os.environ["GITHUB_SHA"])
    print(json.dumps(stage_report(Path("nfl-stage"), identity), allow_nan=False, sort_keys=True))
