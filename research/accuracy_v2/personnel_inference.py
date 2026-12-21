"""Independent, market-free NFL final-roster challenger.

Caller supplies the result of bind_weekly_report, verified weekly store and
source-verified roster. Pins are external to these payloads. Only a player
already on the injury report can move to the fitted OUT proxy. Healthy
scratches and absence from a report never establish an injury or starter.
"""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import re

from models.nfl.contextual.features import AVAIL_FEATURES, QB_FEATURES, kickoff, name_key
from models.nfl.contextual.joint_distribution import kernel, summary
from models.nfl.contextual.recovered_inference import digest, predict, utc
from models.nfl.contextual.runtime import live_features

MODEL = "nfl.combined.confirmed_personnel.v1.shadow"
PARENT = "nfl.integrated_context.combined.v1.research"


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _apply(context, event, cutoff, roster):
    at, start = utc(cutoff), utc(event["start_time_utc"])
    _check(roster["status"] == "VERIFIED" and roster["event_id"] == event["event_id"]
           and utc(roster["start_time_utc"]) == start == kickoff(event)
           and utc(roster["retrieved_at_utc"]) <= at < start, "ROSTER_EVENT_OR_CLOCK")
    applied = deepcopy(context)
    state = applied["personnel"]["state"]
    capture = state["official_game_status_capture"]
    _check(state["report_status"] == "OFFICIAL_GAME_STATUS"
           and re.fullmatch("[a-f0-9]{64}", capture["receipt_sha256"])
           and utc(capture["captured_utc"]) <= at, "WEEKLY_REPORT_BINDING")
    _check(not state.get("final_inactive_report") and not state.get("reserve_absences"),
           "COMPOSITE_ROSTER_INPUT")
    teams = roster["teams"]
    obs = state["injury_observations"]
    qbs = state["quarterbacks"]
    _check(len(teams) == 2 and teams.keys() == qbs.keys() ==
           {event["away_team"], event["home_team"]} == {o["team"] for o in obs}, "ROSTER_TEAMS")
    seen, inactive_rows, changes = set(), {}, {}
    for team, r in teams.items():
        active, inactive = r["active_names"], r["inactive_names"]
        names = {}
        for ids, players in ((r["active_ids"], active), (r["inactive_ids"], inactive)):
            _check(len(ids) == len(players) and set(ids) == players.keys(), "ROSTER_MEMBERSHIP")
            for pid, player in players.items():
                name = name_key(player)
                _check(re.fullmatch(r"00-\d{7}", pid) and pid not in seen
                       and name and name not in names, "AMBIGUOUS_ROSTER")
                names[name] = pid
                seen.add(pid)
        qb = r["qb_id"]
        _check(r["qb_confirmed"] is True and qb in active and names.get(name_key(r["qb_name"])) == qb
               and re.fullmatch("[a-f0-9]{64}", r["source_sha256"]), "STARTER_UNVERIFIED")
        before = qbs[team]["id"]
        qbs[team] = dict(id=qb, name=r["qb_name"], confirmation="CONFIRMED_ACTIVE_STARTER")
        inactive_rows[team] = dict(source=r["source_sha256"], complete=True,
                                   players=[dict(player=n, player_id=k) for k, n in inactive.items()])
        updates, observed = [], set()
        for row in (o for o in obs if o["team"] == team):
            name = name_key(row["player"])
            pid = names.get(name)
            status = row["game_status"]
            _check(name and name not in observed and status in {"OUT", "DOUBTFUL", "QUESTIONABLE"},
                   "DESIGNATION_AMBIGUOUS")
            observed.add(name)
            _check(not row.get("player_id") or not pid or row["player_id"] == pid, "PLAYER_ID_CONFLICT")
            _check(not (pid in active and status == "OUT"), "ACTIVE_OUT_CONFLICT")
            if pid in inactive and status != "OUT":
                updates.append(dict(player_id=pid, position=row["position"], prior=status, proxy="OUT"))
                row["game_status"] = "OUT"
        changes[team] = dict(schedule_id=before, confirmed_id=qb, replacement=None if not before else qb != before,
                             injured_inactives=updates, source_sha256=r["source_sha256"])
    state["final_inactive_report"] = dict(event_id=event["event_id"], teams=inactive_rows,
                                         rows_sha256=digest(inactive_rows),
                                         retrieved_at_utc=roster["retrieved_at_utc"])
    state["final_inactives"] = "VERIFIED"
    return applied, changes


def _measure(artifact, features):
    fit = artifact["arms"]["combined"]
    x = {k: features[k] for k in fit["feature_names"]}
    out = predict(fit, x)
    p = out["prediction"]
    scores, w = kernel(p["home_margin"], p["total_points"], p["home_win"],
                       artifact["final_score_residuals"], artifact["simulation_v2"]["tie_rate"])
    law = summary(scores, w)
    home, away = scores.astype(float).T
    for key, values in (("margin", home-away), ("total", home+away)):
        law["sigma_"+key] = float((w @ ((values - law["mean_"+key])**2))**.5)
    return dict(features=x, joint=law, **out)


def infer(artifact, recovered, base, context, event, cutoff, roster, *, roster_sha256, artifact_sha256):
    """Return a new shadow only. Invalid or incomplete evidence raises and must be held."""
    _check(digest(artifact) == artifact_sha256 and digest(roster) == roster_sha256, "PERSONNEL_PIN")
    fit = artifact["arms"]["combined"]
    _check(fit["model_id"] == PARENT and fit["market_input"] is False and
           set(QB_FEATURES + AVAIL_FEATURES) <= set(fit["feature_names"]) and
           max(fit["training_seasons"]) < int(base["season"]), "PERSONNEL_FIT")
    _check(context.get("weekly_state") and event["event_id"] ==
           f"{base['season']}_{int(base['week']):02d}_{event['away_team']}_{event['home_team']}",
           "PERSONNEL_WEEKLY_SOURCE")
    applied, changes = _apply(context, event, cutoff, roster)
    # Both passes use the same verified weekly chain, fitted arm and residual law.
    x0, _ = live_features(artifact, recovered, base, context, event, cutoff)
    x1, audit = live_features(artifact, recovered, base, applied, event, cutoff)
    _check(audit["final_inactives"] == "VERIFIED" and x1["report_missing_count"] == 0
           and x1["qb_unknown_count"] == 0, "PERSONNEL_INPUT_MISSING")
    old, new = _measure(artifact, x0), _measure(artifact, x1)
    delta = {key: new["joint"][key]-old["joint"][key] for key in
             ("mean_margin", "mean_total", "sigma_margin", "sigma_total", "p_home_win_conditional_non_tie")}
    trace = dict(artifact_sha256=artifact_sha256, roster_sha256=roster_sha256,
                 recovered_sha256=digest(recovered), parent_context_sha256=digest(context),
                 applied_context_sha256=digest(applied), base_sha256=digest(base),
                 weekly_state_id=context["weekly_state"]["state_id"], feature_sha256=digest(new["features"]),
                 code_sha256=sha256(Path(__file__).read_bytes()).hexdigest())
    result = dict(model_id=MODEL, parent_model_id=PARENT, event=event, cutoff_utc=cutoff,
                  status="RESEARCH_ONLY", release="RED/HOLD", action_authority=False, official_units=0,
                  pick="NO_PICK", market_input=False, publication_eligible=False, trace=trace,
                  starter_changes=changes, baseline=old, joint_delta=delta, **new,
                  prior_roles=audit["personnel_absence_roles"],
                  limitations=["OUT proxy on designated inactives only", "Prior snaps are a workload proxy",
                               "Sigma follows joint reweighting with fixed combined residuals",
                               "No injury-specific variance fit or prospective qualification"])
    result["identity"] = digest(result)
    return result
