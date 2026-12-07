"""NBA/NHL research candidate fitted to pregame team reports and native margin estimates.

Each league fits its own full-game final-margin classes. Winner and spread use the
same distribution. An unobserved margin has zero fitted mass. This limitation, source
coverage and calibration need independent evaluation before any model selection.
"""
from __future__ import annotations

from datetime import timedelta
import hashlib
import io
import json
from pathlib import Path
from zoneinfo import ZoneInfo
import re

import numpy as np

from models.common import discrete_research as D
from models.nfl.contextual.recovered_inference import bernoulli_simulation
from scripts.prepare_rosters import write_once
from sports.rosters import ROUTES

IDS = {s: f"{s}.availability.final_margin.research.v1" for s in ("nba", "nhl")}
TERMS = {"nba": "FULL_GAME_OT", "nhl": "FULL_GAME_OT_SO_PLUS_ONE"}
FEATURES = ("native_home_margin", "home_out", "away_out", "home_uncertain", "away_uncertain")
STATUS = {"Out": "out", "Injured Reserve": "out", "Suspension": "out", "Questionable": "uncertain", "Day-To-Day": "uncertain",
          "Doubtful": "uncertain", "Probable": "uncertain", "Available": "available", "Active": "available"}
# An immutable, separately reviewed fit enrollment is required for ordinary card admission.
# The fitting CLI can create a research artifact without changing this registry.
ENROLLED_FITS = json.loads((Path(__file__).resolve().parents[2] /
                           "data/model_selection/availability_research_fits.json").read_bytes())
IDENTITY = "availability.market_blind_margin.v1"
COVERAGE = {"provider": "ESPN_EVENT_INJURY_LIST", "unlisted_player_status": "UNKNOWN",
            "official_full_team_clearance_verified": False, "predictive_validation": False}
REPORT_TTL = timedelta(hours=24)
CAPTURE_TTL = timedelta(hours=6)


def need(ok, message):
    if not ok:
        raise ValueError(message)


def raw(root, ref):
    from scripts.card_admission import bound_file
    return bound_file(Path(root), ref)


def load(root, ref):
    return json.loads(raw(root, ref))


def put(root, value):
    data = value if isinstance(value, bytes) else json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    digest = hashlib.sha256(data).hexdigest()
    path = f"availability/evidence/{digest}"
    write_once(Path(root) / path, data)
    return {"path": path, "sha256": digest}


def parent_margin(root, packet, event, league, cutoff):
    from models.current import baseline, common
    parent_id = baseline.IDS[league]
    from models.current.linear import predict
    start, at = D.stamp(event["start_time_utc"]), D.stamp(cutoff)
    if packet.get("parent_package") is not None:
        need("parent_card" not in packet, "AVAILABILITY_AMBIGUOUS_PARENT")
        pkg = load(root, packet["parent_package"])
        common.current(pkg, cutoff)
        material = {"model":pkg["fitted_model"], "state":pkg["team_state"], "prior":pkg["prior"]}
        need(pkg["league"] == league and pkg["model_id"] == parent_id and
             pkg["schema"] == "sports.current_research_package.v1" and pkg["model_sha256"] == D.digest(material)
             and pkg["action_authority"] is False, "AVAILABILITY_NATIVE_PARENT_PACKAGE")
        matches = [e for e in pkg["events"] if e["event_id"] == event["event_id"]]
        need(len(matches)==1 and all(matches[0][k]==event[k] for k in ("home_id","away_id","home_team","away_team"))
             and D.stamp(matches[0]["start_time_utc"])==start, "AVAILABILITY_PARENT_IDENTITY")
        for name in ("models/current/baseline.py", "models/current/linear.py", "models/current/common.py"):
            need(hashlib.sha256((common.ROOT/name).read_bytes()).hexdigest()==pkg["code_pins"][name],
                 "AVAILABILITY_PARENT_PROCEDURE_DRIFT")
        features=baseline.feature(pkg["team_state"],matches[0],pkg["prior"])
        return predict(pkg["fitted_model"]["margin"],[features[k] for k in baseline.FEATURES])
    parent_card = load(root, packet["parent_card"])
    need(parent_card["league"].lower() == league and D.stamp(parent_card["as_of_utc"]) <=
         D.stamp(parent_card["generated_at_utc"]) <= at, "AVAILABILITY_PARENT_CUTOFF")
    parents = [r for r in parent_card["forecasts"] if r["event_id"] == event["event_id"]]
    need(len(parents) == 1, "AVAILABILITY_PARENT_REQUIRED")
    parent = parents[0]
    need(parent_card.get("actionable") is False and parent.get("action_authority") is False
         and parent["model_id"] == parent_id and parent["forecast_status"] == "FORECAST_GENERATED"
         and (parent["home_team"], parent["away_team"], D.stamp(parent["start_time_utc"])) ==
         (event["home_team"], event["away_team"], start), "AVAILABILITY_PARENT_IDENTITY")
    return D.finite(parent["diagnostics"]["home_margin"])


def report_features(root, packet, cutoff):
    league, event = packet["league"], packet["event"]
    start, at = D.stamp(event["start_time_utc"]), D.stamp(cutoff)
    need(league in IDS and at < start and re.fullmatch(league.upper()+r":[1-9][0-9]*",event["event_id"]), "AVAILABILITY_EVENT_CUTOFF")
    need(event["home_team"] != event["away_team"] and str(event["home_id"]) != str(event["away_id"]), "AVAILABILITY_TEAM_IDENTITY")
    values = {}
    need(packet.get("team_report"), "AVAILABILITY_MISSING")
    capture = load(root, packet["team_report"])
    body = load(root, capture["response"])
    url = f"https://site.api.espn.com/apis/site/v2/sports/{ROUTES[league]}/summary?event={event['event_id'].split(':')[1]}"
    retrieved = D.stamp(capture["retrieved_at_utc"])
    need(capture["http_status"] == 200 and capture["url"] == capture["final_url"] == url, "AVAILABILITY_SOURCE")
    need(timedelta(0) <= at - retrieved <= CAPTURE_TTL, "AVAILABILITY_STALE")
    header = body["header"]
    need(header["league"]["abbreviation"].lower() == league and str(header["id"]) == event["event_id"].split(":")[1]
         and len(header["competitions"]) == 1, "AVAILABILITY_EVENT_IDENTITY")
    competition = header["competitions"][0]
    need(D.stamp(competition["date"]) == start and competition["status"]["type"]["state"] == "pre",
         "AVAILABILITY_PREGAME_REQUIRED")
    teams = {s["homeAway"]: s["team"] for s in competition["competitors"]}
    groups = body.get("injuries") or []
    groups_by_team = {str(g["team"]["id"]): g for g in groups}
    need(len(competition["competitors"]) == 2 and set(teams) == {"home","away"} and len(groups) == 2
         and len(groups_by_team) == 2 and set(groups_by_team) == {str(t["id"]) for t in teams.values()}, "AVAILABILITY_MISSING")
    observations = []
    seen = set()
    for side, team in sorted(teams.items()):
        tid = str(team["id"])
        need(team["displayName"] == event[side+"_team"] and tid == str(event[side+"_id"]), "AVAILABILITY_TEAM_IDENTITY")
        group = groups_by_team[tid]
        rows = group.get("injuries")
        # An empty provider array has no dated affirmative team report in this wire format.
        need(isinstance(rows, list) and bool(rows), "AVAILABILITY_MISSING")
        counts = {"out": 0, "uncertain": 0, "available": 0}
        for injury in rows:
            player = str(injury["athlete"].get("id") or "")
            need(re.fullmatch(r"[1-9][0-9]*",player) and player not in seen and injury.get("status") in STATUS, "AVAILABILITY_PLAYER_OR_STATUS")
            seen.add(player)
            issued = D.stamp(injury["date"])
            # A pregame capture can still carry a report that expires before tip or puck drop.
            need(issued <= retrieved and start - issued <= REPORT_TTL, "AVAILABILITY_STALE")
            counts[STATUS[injury["status"]]] += 1
            observations.append({"team_id": tid, "player_id": player, "designation": injury["status"],
                                 "observed": injury["date"], "retrieved": capture["retrieved_at_utc"],
                                 "source_sha256": capture["response"]["sha256"]})
        for key in ("out","uncertain"):
            values[side+"_"+key] = counts[key]
    return values, sorted(observations, key=lambda r:(r["team_id"],r["player_id"]))


def inputs(root, packet, cutoff):
    statuses, observations = report_features(root, packet, cutoff)
    value = parent_margin(root,packet,packet["event"],packet["league"],cutoff)
    fields = {"native_home_margin":value, **statuses}
    return [fields[k] for k in FEATURES], observations


def fit(root, history, league, fitted_at):
    """Fit only resolved, earlier event identities with verifiable pregame inputs and original final bytes."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    from scripts import canonical_results
    need(league in IDS, "AVAILABILITY_LEAGUE")
    issued = D.stamp(fitted_at)
    rows, labels, ids, manifest = [], [], [], []
    for case in history:
        packet, cutoff = case["packet"], case["cutoff"]
        event = packet["event"]
        eid = event["event_id"]
        start = D.stamp(event["start_time_utc"])
        need(packet["league"] == league and eid not in ids, "AVAILABILITY_DUPLICATE_OR_CROSS_LEAGUE")
        need(start.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat() != "2026-12-06",
             "DEC06_EXCLUDED_FROM_AVAILABILITY_FIT")
        x, observations = inputs(root, packet, cutoff)
        record = load(root, case["final_observation"])
        final_source = case["final_source"]
        final_body = load(root, final_source)
        final_events = [e for e in final_body["events"] if str(e["id"]) == eid.split(":")[1]]
        need(len(final_events) == 1 and len(final_events[0]["competitions"]) == 1,
             "AVAILABILITY_TRAINING_FINAL_EVENT")
        final_teams = {side["homeAway"]:str(side["team"]["id"])
                       for side in final_events[0]["competitions"][0]["competitors"]}
        need(final_teams == {s:str(event[s+"_id"]) for s in ("home","away")}, "AVAILABILITY_TRAINING_FINAL_TEAM")
        need(record["source_sha256"] == final_source["sha256"] and record["status"] == "FINAL" and
             record["score_period"] == "FULL_GAME" and record["event_id"] == eid and record["league"].lower() == league
             and (record["home_team"], record["away_team"], D.stamp(record["start_time_utc"])) ==
             (event["home_team"], event["away_team"], start) and start < D.stamp(record["fetched_at_utc"]) < issued,
             "AVAILABILITY_TRAINING_FINAL_BINDING")
        canonical_results.verify_result_source({**record, "raw_path": str(Path(root) / final_source["path"])})
        margin = record["home_score"] - record["away_score"]
        need(type(margin) is int and margin != 0, "AVAILABILITY_FULL_GAME_FINAL")
        rows.append(x)
        labels.append(margin)
        ids.append(eid)
        capture = load(root, packet["team_report"])
        parent_kind = "parent_package" if "parent_package" in packet else "parent_card"
        manifest.append({"event_id": eid, "start": event["start_time_utc"], "cutoff": cutoff,
                         "home_id": event["home_id"], "away_id": event["away_id"],
                         "parent_kind": parent_kind, "parent_sha256": packet[parent_kind]["sha256"],
                         "capture_sha256": packet["team_report"]["sha256"], "body_sha256": capture["response"]["sha256"],
                         "observations_sha256": D.digest(observations), "retrieved": capture["retrieved_at_utc"],
                         "feature_vector_sha256": D.digest(dict(zip(FEATURES,x,strict=True))),
                         "final_observation_sha256": case["final_observation"]["sha256"],
                         "final_source_sha256": final_source["sha256"], "final_retrieved": record["fetched_at_utc"],
                         "final_home_margin": margin})
    data = np.asarray(rows, dtype=float)
    need(len(set(labels)) >= 3 and min(labels) < 0 < max(labels) and
         np.linalg.matrix_rank(np.column_stack((np.ones(len(rows)),data))) == len(FEATURES)+1,
         "AVAILABILITY_TRAINING_UNIDENTIFIABLE")
    scaler = StandardScaler().fit(data)
    model = LogisticRegression(C=1, max_iter=2000).fit(scaler.transform(data), labels)
    need(model.n_iter_.max() < model.max_iter, "AVAILABILITY_FIT_DID_NOT_CONVERGE")
    return {"model_id": IDS[league], "league": league, "features": list(FEATURES),
            "procedure_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "history_sha256": D.digest(history), "training_events": ids, "fitted_at": fitted_at,
            "training_manifest": manifest, "training_manifest_sha256": D.digest(manifest),
            "last_final_retrieved": max((r["final_retrieved"] for r in manifest),key=D.stamp),
            "availability_coverage": COVERAGE,
            "means": scaler.mean_.tolist(), "scales": scaler.scale_.tolist(),
            "support": model.classes_.tolist(), "weights": model.coef_.tolist(), "intercepts": model.intercept_.tolist(),
            "settlement": TERMS[league], "action_authority": False}


def retain_training_history(root, output, history):
    """Copy the exact source bytes consumed during fitting, including original final responses."""
    root, output = Path(root).resolve(), Path(output).resolve()
    for case in history:
        packet = case["packet"]
        refs = [case["final_observation"],case["final_source"],packet["team_report"],
                load(root,packet["team_report"])["response"],
                packet.get("parent_package") or packet["parent_card"]]
        for ref in refs:
            data = raw(root,ref)
            destination = (output/ref["path"]).resolve()
            need(destination.is_relative_to(output), "AVAILABILITY_TRAINING_SOURCE_PATH")
            write_once(destination,data)
    write_once(output/"training-history.json",history)


def resolve(root, packet, fit_ref, cutoff):
    league, event = packet["league"], packet["event"]
    model = load(root, fit_ref)
    need(model["model_id"] == IDS[league] and model["features"] == list(FEATURES)
         and model["settlement"] == TERMS[league] and model["league"] == league
         and model["procedure_sha256"] == hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
         and model.get("action_authority") is False, "AVAILABILITY_FIT_IDENTITY")
    need(fit_ref["sha256"] in ENROLLED_FITS[league], "AVAILABILITY_FIT_UNENROLLED")
    manifest = model["training_manifest"]
    need(D.digest(manifest) == model["training_manifest_sha256"] and model["training_events"] ==
         [item["event_id"] for item in manifest] and model["availability_coverage"] == COVERAGE,
         "AVAILABILITY_TRAINING_BINDING")
    need(event["event_id"] not in model["training_events"] and D.stamp(model["last_final_retrieved"]) <
         D.stamp(model["fitted_at"]) <= D.stamp(cutoff),
         "AVAILABILITY_TRAINING_OVERLAP_OR_FUTURE")
    x, observations = inputs(root, packet, cutoff)
    z = (np.asarray(x)-model["means"])/model["scales"]
    logits = np.asarray(model["weights"]) @ z + model["intercepts"]
    exp = np.exp(logits - np.max(logits))
    mass = exp/exp.sum()
    features = dict(zip(FEATURES,x,strict=True))
    numerical = {"model_id": IDS[league], "fit_sha256": fit_ref["sha256"], "feature_vector_sha256": D.digest(features),
                 "event_id": event["event_id"], "cutoff": cutoff, "settlement": TERMS[league]}
    law = D.make_distribution(model["support"], mass, league=league, product="margin", settlement=TERMS[league],
                              model_id=IDS[league], provenance=numerical)
    home = sum(p for v,p in zip(law["support"], law["masses"], strict=True) if v>0)
    mean = sum(v*p for v,p in zip(law["support"],law["masses"], strict=True))
    return features, observations, law, home, mean


def retained_forecast(root, packet, fit_ref, cutoff, draw_count):
    """Produce one versioned candidate from immutable evidence already in its output root."""
    features, obs, law, home, margin = resolve(root,packet,fit_ref,cutoff)
    event, league = packet["event"], packet["league"]
    numerical = {**law["provenance"], "draw_count": draw_count, "distribution_sha256": law["distribution_sha256"]}
    run = D.digest(numerical)
    need(type(draw_count) is int and 1 <= draw_count <= 1_000_000, "AVAILABILITY_SIMULATION_SCOPE")
    draws, sim = bernoulli_simulation(home,run,draw_count)
    directory = Path(root)/"draws"/event["event_id"].replace(":","_")
    array = io.BytesIO(); np.save(array, draws, allow_pickle=False)
    write_once(directory/"winner_draws.npy",array.getvalue())
    write_once(directory/"manifest.json",{"winner_draws.npy":hashlib.sha256(array.getvalue()).hexdigest()})
    winner = event["home_team"] if home>=.5 else event["away_team"]
    return {"model_id": IDS[league], "model_winner":winner, "dose":0.0, "identity_semantics":IDENTITY, "model_p":max(home,1-home),
            "sim_p":sim["home_win_probability"] if home>=.5 else 1-sim["home_win_probability"],
            "model_input_snapshot": features, "input_snapshot_hash":D.digest(features),
            "model_state_config_hash":fit_ref["sha256"], "projected_margin":margin if home>=.5 else -margin,
            "projected_total":None,"diagnostics":{"home_win":home,"home_margin":margin},
            "simulation":{"binary":sim,"draw_directory":str(directory),"joint_scores":None},
            "forecast_tier":"REDUCED","data_quality":"RETAINED_BOTH_TEAM_REPORTED_DESIGNATIONS",
            "availability_execution":{"packet":packet, "fit":fit_ref,"numerical_run_id":run, "draw_count":draw_count,
                                      "observations":obs,"coverage":COVERAGE,"distribution_sha256":law["distribution_sha256"]},
            "coverage_label":"WINNER_AND_SPREAD_RESEARCH","action_authority":False}


def verify(row, review, root, cutoff):
    trace = row["availability_execution"]
    packet = trace["packet"]
    event = packet["event"]
    need((row["event_id"],row["home_team"],row["away_team"],D.stamp(row["start_time_utc"])) ==
         (event["event_id"],event["home_team"],event["away_team"],D.stamp(event["start_time_utc"])),
         "AVAILABILITY_EVENT_BINDING")
    features,obs,law,home,margin = resolve(root,packet,trace["fit"],cutoff)
    numerical = {**law["provenance"], "draw_count":trace["draw_count"],"distribution_sha256":law["distribution_sha256"]}
    winner = event["home_team"] if home>=.5 else event["away_team"]
    need(row.get("model_id")==law["model_id"] and row["diagnostics"]["home_win"]==home
         and row["model_state_config_hash"]==trace["fit"]["sha256"] and row["model_input_snapshot"]==features
         and row["input_snapshot_hash"]==D.digest(features) and row["model_winner"]==winner
         and row["model_p"]==row["analytic_p"]==max(home,1-home) and row.get("dose")==0
         and row.get("identity_semantics")==IDENTITY and trace.get("coverage")==COVERAGE
         and row["diagnostics"]["home_margin"]==margin
         and row["projected_margin"]==(margin if home>=.5 else -margin)
         and row.get("projected_total") is None and row.get("projected_home_points") is None
         and row.get("projected_away_points") is None
         and trace["observations"]==obs and trace["distribution_sha256"]==law["distribution_sha256"]
         and trace["numerical_run_id"]==D.digest(numerical), "AVAILABILITY_CONSUMPTION_MISMATCH")
    sim = row["simulation"]["binary"]
    need(type(trace["draw_count"]) is int and 1 <= trace["draw_count"] <= 1_000_000
         and sim["count"] == trace["draw_count"], "AVAILABILITY_SIMULATION_SCOPE")
    _, replay = bernoulli_simulation(home,trace["numerical_run_id"],trace["draw_count"])
    sample = sim["home_win_probability"] if home>=.5 else 1-sim["home_win_probability"]
    need(replay == sim and row["sim_p"] == row["stochastic_sim_p"] == sample, "AVAILABILITY_SIMULATION_BINDING")
    grading = row.get("grading") or {}
    for name, expected in (("analytic_p_home",home),("stochastic_sim_p_home",sim["home_win_probability"])):
        if name in grading:
            need(abs(grading[name]-expected) < 1e-12, "AVAILABILITY_GRADER_PROBABILITY")
    if review:
        issue = review.get("parent_issued_utc")
        need(issue is not None and D.stamp(cutoff) <= D.stamp(issue) < D.stamp(event["start_time_utc"]),
             "AVAILABILITY_ISSUE_CLOCK")
        need(review.get("availability_receipts") == product_receipts(row, review, issue), "AVAILABILITY_RECEIPT")
        need(review.get("products")=={"margin":law}, "AVAILABILITY_MARGIN_RECEIPT")
        for contract in review.get("contracts",[]):
            q=contract["snapshot"]
            if q["product"] == "moneyline":
                need(q["side"] in ("HOME","AWAY") and q["line"] is None and q["settlement"] == TERMS[packet["league"]],
                     "AVAILABILITY_WINNER_TERMS")
                p = home if q["side"]=="HOME" else 1-home
                expected = {"win":p,"loss":1-p,"push":0.0}
                need(contract["probabilities"].keys() == expected.keys() and
                     all(abs(contract["probabilities"][k]-v)<1e-12 for k,v in expected.items()),
                     "AVAILABILITY_WINNER_BINDING")
            if q["product"] in ("moneyline","margin"):
                observed = q.get("observed")
                need((observed is None and q.get("clock_basis")=="RETRIEVAL_ONLY") or
                     (observed is not None and D.stamp(observed)<=D.stamp(q["retrieved"])), "AVAILABILITY_QUOTE_CLOCK")
                need(q["home"]==row["home_team"] and q["away"]==row["away_team"] and
                     D.stamp(q["event_start"])==D.stamp(row["start_time_utc"]) and D.stamp(q["retrieved"])<=D.stamp(cutoff),
                     "AVAILABILITY_QUOTE_BINDING")
            if q["product"]=="margin":
                need(q["home"]==row["home_team"] and q["away"]==row["away_team"] and
                     D.stamp(q["event_start"])==D.stamp(row["start_time_utc"]) and q["settlement"]==TERMS[packet["league"]]
                     and D.stamp(q["retrieved"])<=D.stamp(cutoff), "AVAILABILITY_QUOTE_BINDING")
                from pipelines.cards.forecast_review import score_contract
                need(contract["probabilities"]==score_contract(law,q),"AVAILABILITY_SPREAD_BINDING")
    return law


def product_receipts(row, review, issue):
    trace = row["availability_execution"]
    stem = {"event_id":row["event_id"],"model_id":row["model_id"],"fit_sha256":row["model_state_config_hash"],
            "feature_vector_sha256":row["input_snapshot_hash"],"run_id":trace["numerical_run_id"],
            "distribution_sha256":trace["distribution_sha256"],"settlement":TERMS[trace["packet"]["league"]],
            "observations_sha256":D.digest(trace["observations"]), "issued_utc":issue,
            "cutoff_utc":review["products"]["margin"]["provenance"]["cutoff"]}
    records = [{**stem,"product":"winner","side":row["model_winner"],"probability":row["model_p"]}]
    for contract in review.get("contracts", []):
        q=contract["snapshot"]
        if q["product"] in ("moneyline","margin") and contract.get("probabilities"):
            records.append({**stem,"product":q["product"],"side":q["side"],"line":q["line"],
                            "quote_sha256":D.digest(q),"probabilities":contract["probabilities"]})
    return records


def stage_event(bundle_path, root, league, event, cutoff, draws, native_package=None):
    """Import pregame input bytes into the same artifact the renderer and registry read."""
    path = Path(bundle_path)
    bundle = json.loads(path.read_bytes())
    need(bundle["league"] == league, "AVAILABILITY_BUNDLE_LEAGUE")
    original = bundle["events"].get(event["event_id"])
    need(original is not None, "AVAILABILITY_MISSING")
    for key in ("event_id","home_id","away_id","home_team","away_team"):
        need(original["event"][key] == event[key], "AVAILABILITY_SCHEDULE_BINDING")
    need(D.stamp(original["event"]["start_time_utc"]) == D.stamp(event["start_time_utc"]), "AVAILABILITY_SCHEDULE_BINDING")
    if original.get("hold"):
        raise ValueError(original["hold"].get("reason") or "AVAILABILITY_SOURCE_HELD")
    need(original.get("team_report"), "AVAILABILITY_MISSING")
    fit_ref = put(root,raw(path.parent,bundle["fit"]))
    capture = load(path.parent,original["team_report"])
    source_ref = put(root,raw(path.parent,capture["response"]))
    capture_ref = put(root,{**capture,"response":source_ref})
    packet = {"event":original["event"],"league":league,"team_report":capture_ref}
    if native_package is not None:
        packet["parent_package"] = put(root, native_package)
    else:
        name = "parent_package" if "parent_package" in original else "parent_card"
        packet[name] = put(root, raw(path.parent,original[name]))
    return retained_forecast(root, packet, fit_ref, cutoff, draws)


def verify_stage_reviews(stage, card):
    from scripts.card_summary_evidence import event_reviews
    stage = Path(stage)
    document = json.loads((stage/"forecast_review.json").read_bytes())
    items = event_reviews(card,document)
    receipts = {}
    for row in card["forecasts"]:
        if row.get("model_id") not in IDS.values() or row.get("forecast_status") != "FORECAST_GENERATED":
            continue
        eid = row["event_id"]
        item=items[eid]
        verify(row,item,stage,card["as_of_utc"])
        need(D.stamp(card["generated_at_utc"]) <= D.stamp(document["created_at_utc"]) < D.stamp(row["start_time_utc"]),
             "AVAILABILITY_REVIEW_CLOCK")
        receipts[eid] = {"parent_row_sha256":D.digest(row), "model_id":row["model_id"],
                         "registration_scope":"RESEARCH_PRODUCT_EVIDENCE", "action_authority":False,
                         "published_products":item["availability_receipts"],"margin_law":item["products"]["margin"],
                         "quoted_contracts":[c["snapshot"] for c in item["contracts"] if c.get("probabilities")
                                             and c["snapshot"]["product"] in ("moneyline","margin")]}
    return receipts


def retain_issuance_sources(stage, root, row):
    trace = row["availability_execution"]
    packet = trace["packet"]
    refs = [trace["fit"], packet.get("parent_package") or packet["parent_card"],
            packet["team_report"],load(stage,packet["team_report"])["response"]]
    for ref in refs:
        need(put(root,raw(stage,ref)) == ref, "AVAILABILITY_REGISTERED_SOURCE_PATH")


def verify_saved_products(root, receipt, card):
    document = load(root,receipt["availability_product_evidence"])
    row = next(r for r in card["forecasts"] if r["event_id"] == receipt["event_id"])
    need(document["model_id"] == row["model_id"] and document["parent_row_sha256"] == D.digest(row)
         and document.get("action_authority") is False, "AVAILABILITY_REGISTERED_PARENT")
    law = document["margin_law"]
    need(verify(row,None,root,card["as_of_utc"]) == law, "AVAILABILITY_REGISTERED_SOURCE_REPLAY")
    D.validate(law)
    need(law["distribution_sha256"] == row["availability_execution"]["distribution_sha256"], "AVAILABILITY_REGISTERED_LAW")
    products = document["published_products"]
    quotes = document["quoted_contracts"]
    need(len(quotes)+1 == len(products),"AVAILABILITY_REGISTERED_CONTRACT_COUNT")
    from pipelines.cards.forecast_review import score_contract
    for q, product in zip(quotes, products[1:], strict=True):
        need((D.digest(q),q["side"],q["line"],q["product"],q["settlement"]) ==
             (product["quote_sha256"],product["side"],product["line"],product["product"],product["settlement"]),
             "AVAILABILITY_REGISTERED_QUOTE")
        if q["product"] == "margin":
            need(score_contract(law,q) == product["probabilities"], "AVAILABILITY_REGISTERED_SPREAD")
        else:
            home = row["diagnostics"]["home_win"]
            p = home if q["side"] == "HOME" else 1-home
            expected = {"win":p,"push":0.0,"loss":1-p}
            need(product["probabilities"].keys()==expected.keys() and
                 all(abs(product["probabilities"][k]-v)<1e-12 for k,v in expected.items()),
                 "AVAILABILITY_REGISTERED_MONEYLINE")
    need(bool(products) and products[0]["product"]=="winner" and products[0]["probability"]==row["model_p"]
         and products[0]["side"]==row["model_winner"], "AVAILABILITY_REGISTERED_WINNER")
    for p in products:
        need((p["feature_vector_sha256"],p["event_id"],p["fit_sha256"],p["issued_utc"],p["cutoff_utc"],
              p["run_id"],p["model_id"],p["observations_sha256"],p["distribution_sha256"]) ==
             (row["input_snapshot_hash"],row["event_id"],row["model_state_config_hash"],card["generated_at_utc"],
              card["as_of_utc"],row["availability_execution"]["numerical_run_id"],row["model_id"],
              D.digest(row["availability_execution"]["observations"]),row["availability_execution"]["distribution_sha256"]),
             "AVAILABILITY_REGISTERED_PRODUCT_MISMATCH")
