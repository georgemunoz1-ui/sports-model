"""NBA native history recovery and game-level consumed-result evidence."""
import datetime as dt
import hashlib
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from scripts import daily_card_workflow as daily
from scripts.nba_history_scope import BASE, history_urls, load_scope, verify_current_events
from scripts.nhl_history_applicability import receipt
from scripts.recovery_capture import capture, save_json


def recover_history(root, current, entries, scope, *, clock=daily.now, fetch=capture):
    """Retry a missing/stale team schedule once; retain both source versions before packaging."""
    from scripts.prepare_initial_baselines import parse

    cutoff = clock()
    primary = root / "nba_history_primary_sources.json"
    save_json(primary, {"completed_at_utc": cutoff.isoformat(), "scope_sha256": scope.get("scope_sha256"),
                        "sources": [rec for rec, _ in entries]})
    records = daily.read(current / "events.json")["nba"]
    verify_current_events(current, records, cutoff)
    day = daily.read(current / "report.json")["date"]
    known = [parse(r["event"], "nba") for r in records.values()]
    targets = [daily.instant(g["start_time_utc"]) for g in known if g and g["slate_date"] == day
               and not g["final"] and daily.instant(g["start_time_utc"]) > cutoff]
    expected_by_url = defaultdict(dict)
    for g in known:
        if g and g["final"]:
            for side in ("home", "away"):
                url = f"{BASE}/teams/{g[side + '_id']}/schedule?season={g['season']}&seasontype=2"
                expected_by_url[url][g["event_id"]] = g

    def reason(rec, data, as_of):
        if rec is None or rec["status"] != "CAPTURED" or not isinstance(data, dict):
            return "SCHEDULE_UNAVAILABLE"
        age = as_of - daily.instant(rec["retrieved_at_utc"])
        if age > dt.timedelta(hours=6):
            return "SCHEDULE_SOURCE_STALE"
        if age < dt.timedelta(0):
            raise ValueError("NBA_SOURCE_RETRIEVED_AFTER_CHECK")
        wanted = expected_by_url.get(rec["url"])
        if wanted:
            found = {g["event_id"]: g for e in data.get("events", [])
                     if (g := parse(e, "nba", historical=True)) and g["final"]}
            if any(found.get(eid) != g for eid, g in wanted.items()):
                return "SCOREBOARD_FINAL_MISSING_OR_CONFLICTED"
        return None

    schedules = {rec["url"]: (rec, data) for rec, data in entries if rec["kind"] == "team_season_schedule"}
    urls = sorted(history_urls(scope))
    retry = {}
    for url in urls:
        try:
            problem = reason(*schedules.get(url, (None, None)), cutoff)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            problem = "MALFORMED_TEAM_SCHEDULE"
        if problem:
            retry[url] = problem
    if not retry:
        return entries
    # Freeze the primary receipt prior to network I/O. Source payloads are content-addressed.
    journal = root / "nba_history_recovery"
    save_json(journal / "primary.json", {"observed_at_utc": cutoff.isoformat(), "requested": retry,
              "primary_sources_sha256": daily.digest(primary), "provider": "ESPN_TEAM_SCHEDULE",
              "alternate_provider": None, "target_game_deadline_utc": max(targets).isoformat() if targets else None})

    def retry_one(url):
        stamp = clock()
        if not targets or stamp >= max(targets):
            return url, None, "POST_START_OR_NO_TARGET"
        key = hashlib.sha256(url.encode()).hexdigest()
        save_json(journal / (key + ".start.json"), {"url": url, "requested_at_utc": stamp.isoformat()})
        source = None
        payload = None
        result = {"url": url}
        try:
            rec, _ = fetch(root, ("nba", "team_season_schedule", url, 2))
            if not isinstance(rec, dict) or rec.get("url") != url or rec.get("league") != "nba" or rec.get("kind") != "team_season_schedule":
                raise ValueError("RETRY_SOURCE_IDENTITY_MISMATCH")
            source = rec
            observed = daily.instant(rec["retrieved_at_utc"])
            checked = clock()
            if observed < stamp or observed > checked or checked >= max(targets):
                disposition = "RETRIEVAL_OUTSIDE_PREGAME_WINDOW"
            elif rec.get("status") != "CAPTURED":
                disposition = "RETRY_FAILED"
            else:
                payload = receipt(root, rec, observed)
                disposition = reason(rec, payload, observed) or "RECAPTURED_PENDING_PACKAGE_VERIFICATION"
        except Exception as exc:
            # Isolate this provider response. Journal I/O itself must still fail loudly.
            disposition = "RETRY_SOURCE_FAILED"
            result["reason"] = f"{type(exc).__name__}:{exc}"[:300]
        save_json(journal / (key + ".result.json"), {**result, "source": source, "status": disposition})
        return url, ((source, payload) if source is not None else None), disposition

    dispositions = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for url, result, disposition in pool.map(retry_one, retry):
            dispositions[url] = disposition
            if disposition == "RECAPTURED_PENDING_PACKAGE_VERIFICATION":
                schedules[url] = result
            else:
                last, _ = result or schedules.get(url, ({"league": "nba", "kind": "team_season_schedule", "url": url}, None))
                schedules[url] = ({**last, "status": "FAILED", "freshness_failure": disposition}, None)
    save_json(journal / "result.json", {"parent_receipt_sha256": daily.digest(journal / "primary.json"),
              "attempts": dispositions, "repaired_forecasts": None, "action_authority": False})
    return [(r, d) for r, d in entries if r["kind"] != "team_season_schedule"] + list(schedules.values())


def result_watermarks(package, card, games, history_sha):
    """Compare source-bound ordered history with the package and its numerical per-side trace."""
    from models.current.common import digest

    cutoff = daily.instant(package["training_cutoff_utc"])
    if package.get("model_lineage", {}).get("embargo") != "PREVIOUS_UTC_DAY_EXCLUDED":
        raise ValueError("NBA_RESULT_ELIGIBILITY_POLICY_UNKNOWN")
    boundary = cutoff.replace(hour=0, minute=0, second=0, microsecond=0) - dt.timedelta(days=1)
    by_team = defaultdict(list)
    for game in sorted(games, key=lambda r: (r["start_time_utc"], r["event_id"])):
        for side in ("home", "away"):
            by_team[game[side + "_id"]].append(game)
    consumed = set(package["consumed_game_ids"])
    fixtures = {e["event_id"]: e for e in package["events"]}
    by_event = {}
    for row in card["forecasts"]:
        if row.get("forecast_status") != "FORECAST_GENERATED":
            continue
        event = fixtures[row["event_id"]]
        trace = row.get("diagnostics", {}).get("state_freshness_receipt", {})
        bound = (trace.get("receipt_sha256") == digest({k: v for k, v in trace.items() if k != "receipt_sha256"})
                 and trace.get("state_sha256") == digest(package["team_state"])
                 and trace.get("event_id") == event["event_id"]
                 and trace.get("model_id") == row.get("model_id") == package["model_id"]
                 and trace.get("input_snapshot_hash") == row.get("input_snapshot_hash")
                 and trace.get("model_state_config_hash") == row.get("model_state_config_hash") == package["model_sha256"]
                 and not trace.get("blocking_reasons"))
        sides = {}
        for side in ("home", "away"):
            team = event[side + "_id"]
            finals = by_team[team]
            eligible = [g for g in finals if daily.instant(g["start_time_utc"]) < boundary]
            used = [g for g in finals if g["event_id"] in consumed]
            missing = [g["event_id"] for g in eligible if g["event_id"] not in consumed]
            embargoed = [g["event_id"] for g in finals if daily.instant(g["start_time_utc"]) >= boundary]
            water = trace.get("per_side", {}).get(side, {})
            valid = (bound and used and water.get("team_id") == team and water.get("feature_matches_consumed_state") is True
                     and water.get("consumed_state_last_start_utc") == used[-1]["start_time_utc"]
                     and len(used) == package["team_state"].get(team, {}).get("n")
                     and not consumed.intersection(embargoed))
            status = ("UNVERIFIED_CONSUMPTION" if not valid else "MISSING_ELIGIBLE_FINALS" if missing else
                      "NEWER_FINALS_EXCLUDED_BY_MODEL_POLICY" if embargoed else "CURRENT_IN_CAPTURED_SCOPE")
            sides[side] = {"team_id": team, "status": status, "latest_observed_final": finals[-1]["event_id"] if finals else None,
                           "latest_policy_eligible_final": eligible[-1]["event_id"] if eligible else None,
                           "latest_consumed_final": used[-1]["event_id"] if valid else None,
                           "consumed_last_start_utc": water.get("consumed_state_last_start_utc") if valid else None,
                           "missing_eligible_ids": missing, "policy_embargoed_ids": embargoed}
        by_event[event["event_id"]] = {"sides": sides, "input_snapshot_hash": row.get("input_snapshot_hash")}
    return {"schema": "sports.nba_result_watermarks.v1", "scope": "CAPTURED_REGULAR_SEASON_PROVIDER_HISTORY",
            "history_manifest_sha256": history_sha, "package_cutoff_utc": cutoff.isoformat(),
            "model_exclusive_result_boundary_utc": boundary.isoformat(), "events": by_event,
            "current_event_ids": [eid for eid, record in by_event.items()
                                  if all(s["status"] == "CURRENT_IN_CAPTURED_SCOPE" for s in record["sides"].values())],
            "action_authority": False}


def inspect_native_history(history, package, card):
    from scripts.prepare_initial_baselines import histories, parse

    scope = load_scope(history / "nba_acquisition_scope.json")
    cutoff = daily.instant(package["training_cutoff_utc"])
    sha = daily.digest(history / "manifest.json")
    if package["model_lineage"]["history_manifest_sha256"] != sha:
        raise ValueError("NBA_CONSUMED_HISTORY_MANIFEST_MISMATCH")
    games, sources, _ = histories(history, "nba", cutoff=cutoff, nba_acquisition_scope=scope)
    evidence = result_watermarks(package, card, games, sha)
    # Link the latest observed/eligible/used final to a team-specific source vintage.
    fields = ("latest_observed_final", "latest_policy_eligible_final", "latest_consumed_final")
    requests = defaultdict(list)
    for event in evidence["events"].values():
        for side in event["sides"].values():
            side["watermark_sources"] = {}
            for field in fields:
                if side[field]:
                    requests[side["team_id"], side[field]].append((side, field))
    by_id = {g["event_id"]: g for g in games}
    for source in sources:
        team = urlparse(source["url"]).path.split("/teams/")[1].split("/")[0]
        payload = json.loads((history / source["raw_path"]).read_bytes())
        for event in payload["events"]:
            eid = "NBA:" + str(event["id"])
            references = requests.get((team, eid))
            if not references or parse(event, "nba", historical=True) != by_id[eid]:
                continue
            for side, field in references:
                side["watermark_sources"][field] = {k: source[k] for k in ("url", "retrieved_at_utc", "raw_sha256")}
    for event in evidence["events"].values():
        for side in event["sides"].values():
            if any(side[field] and field not in side["watermark_sources"] for field in fields):
                side["status"] = "UNVERIFIED_TEAM_SOURCE"
    evidence["current_event_ids"] = [eid for eid, rec in evidence["events"].items()
                                     if all(s["status"] == "CURRENT_IN_CAPTURED_SCOPE" for s in rec["sides"].values())]
    return evidence
