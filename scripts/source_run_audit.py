"""Read-only, per-league evidence for a single dashboard run and attempt."""
from collections import Counter, defaultdict
import json
import os
from pathlib import Path

import numpy as np

from scripts import slate_draws as draws, slate_native as native, source_workflow as sw
from scripts.slate_native import check, clock
from scripts.source_native_laws import quote_id

LEAGUES = ("MLB", "WNBA", "NBA", "NHL", "NFL", "CFB", "CBB", "MLS")
ERRORS = (KeyError, ValueError, TypeError, OSError, AttributeError, IndexError, ImportError)


def _clean(*records):
    return all(r.get(k, False) is False for r in records
               for k in ("market_input", "market_overlay", "forecast_input", "action_authority"))


def _source_trace(folder, receipt, card, load):
    """An attested predictor is different from event identity or an inherited margin."""
    if not receipt.get("source_use_sha256"):
        return "MISSING", {}
    pre = json.loads(load("source-model-enrichment.json", receipt["source_preflight_sha256"]))
    trace = json.loads(load("source-model-use.json", receipt["source_use_sha256"]))
    check(trace["verified_count"] == receipt["source_verified_count"]
          and trace["status"] == receipt["source_use_status"] and trace["action_authority"] is False,
          "TRACE_RECEIPT")
    college_or_nfl = receipt["stage"] in ("cfb", "cbb", "nfl")
    if pre["status"] == "NO_SOURCE_SCAN":
        check(not trace["verified_count"], "TRACE_WITHOUT_SOURCE")
        return trace["status"], {}
    if college_or_nfl:
        from scripts.source_college_football import evidence
        check(evidence(pre, folder, receipt) == trace and trace["scan_as_model_input"] is False,
              "NATIVE_SOURCE_REPLAY")
    else:
        from scripts.source_model_enrichment import verify_inference
        check(verify_inference(pre, card) == trace, "SCHEDULE_REPLAY")
    result = {}
    for row in trace["events"]:
        if college_or_nfl:
            if row["status"] == "NATIVE_VERIFIED":
                result[row["event_id"]] = dict(use="EXISTING_NATIVE_INPUTS",
                                               input_snapshot_hash=row["input_snapshot_hash"])
            continue
        fields = []
        if row["model_id"] == pre["model_id"]:
            bound = row["bound_fields"]
            if "start_time_utc" in bound:
                fields.extend(k for k in ("home_rest", "away_rest") if k in row["matched_features"])
            if "neutral_site" in bound and "neutral" in row["matched_features"]:
                fields.append("neutral")
            if receipt["stage"] == "mlb":
                fields.extend(k for k in ("home_pitcher_id", "away_pitcher_id") if k in bound)
        result[row["event_id"]] = dict(use="DIRECT_NUMERIC" if fields else "IDENTITY_OR_INHERITED",
            fields=fields, input_snapshot_hash=row["input_snapshot_hash"], source_sha256=trace["source_sha256"])
    return trace["status"], result


def _stage(stages, day, code, run):
    if stages is None:
        return dict(status="NOT_REQUESTED"), {}, None
    league = code.lower()
    attempt = run["run_attempt"] or "*"
    matches = list(stages.glob(f"evidence-{league}-{day}-{run['run_id']}-{attempt}"))
    if not matches:
        return dict(status="MISSING"), {}, None
    check(len(matches) == 1, "AMBIGUOUS_ATTEMPT")
    folder, = matches
    manifest = sw.read(folder/"stage_manifest.json")
    raw = (folder/"stage_receipt.json").read_bytes()
    check(native.sha(raw) == manifest["stage_receipt.json"], "RECEIPT_DIGEST")
    r = json.loads(raw)
    producer = r["producer"]
    check(r["schema"] == "sports.daily_card_stage.v1" and r["date"] == day and r["stage"] == league
          and folder.name == f"evidence-{league}-{day}-{r['run_id']}-{r['run_attempt']}"
          and r["run_id"] == producer["run_id"] == run["run_id"]
          and r["run_attempt"] == producer["run_attempt"]
          and r["code_sha"] == producer["commit"] == run["code_sha"]
          and producer["execution"] == "github_actions" and not producer["code_changes_sha256"]
          and (not run["trigger"] or producer["trigger"] == run["trigger"])
          and r["research_only"] is True and r["official_units"] == 0 and _clean(r), "STAGE_IDENTITY")
    info = {k:r[k] for k in ("status", "reason", "scope", "native_scheduled", "native_forecast_count",
            "source_use_sha256", "source_preflight_sha256", "source_use_status") if k in r}
    info.update(stage=folder.name, receipt_sha256=native.sha(raw), trigger=producer["trigger"],
                manifest_sha256=sw.scanner.digest(folder/"stage_manifest.json"), run_attempt=r["run_attempt"])
    if r["status"] not in ("VERIFIED_NATIVE_OUTPUT", "PARTIAL_NATIVE_OUTPUT"):
        return info, {}, None
    verified, card, load, provenance = native.stage(stages, day, league)
    check(verified == r and card.get("card_date", card.get("date")) == day and _clean(card),
          "STAGE_CARD")
    info.update(provenance)
    ids = r["verified_event_ids"]
    rows = [f for f in card["forecasts"] if f["forecast_status"] == "FORECAST_GENERATED"]
    indexed = {f["event_id"]:f for f in rows}
    check(len(set(ids)) == len(ids) and len(rows) == len(indexed) == card["forecast_count"], "NATIVE_CENSUS")
    events = {}
    for eid in ids:
        f = indexed[eid]
        diag = f.get("diagnostics", {})
        if code == "NFL":
            blind = diag.get("market_input") is False and ".qb." in f["model_id"]
        elif code == "CBB":
            blind = (card.get("market_input") is False and
                     f["model_id"] == "cbb.men.d1.opponent_adjusted_score_residual.v1.research")
        else:
            blind = f.get("identity_semantics") == "market_blind_numeric.v2"
        check(blind and _clean(f, diag) and f["action_authority"] is False and f.get("dose", 0) == 0
              and clock(card["generated_at_utc"]) < clock(f["start_time_utc"]), "UNTRUSTED_NATIVE")
        events[eid] = dict(layer="native", event_id=eid, model_id=f["model_id"], start=f["start_time_utc"],
                           cutoff=card["as_of_utc"], forecast_sha256=r["card_sha256"], use="UNVERIFIED")
    try:
        info["trace"], traces = _source_trace(folder, r, card, load)
        for eid, event in events.items():
            event.update(traces.get(eid, {}))
    except ERRORS as exc:
        info.update(trace="REJECTED", trace_error=str(exc)[:150])
    info["verified"] = len(events)
    return info, events, (r, card, load)


def _imported_pair(game, meta, root, stage):
    check(stage is not None and game["league"] in ("CBB", "NFL"), "UNBOUND_NATIVE_PAIRS")
    r, card, load = stage
    f = native.forecast(game, r, card)
    model, cutoff, created = f["model_id"], card["as_of_utc"], card["generated_at_utc"]
    if game["league"] == "CBB":
        h, a, _ = native.cbb(game, f, load)
    else:
        h, a, _, d = native.combined(game, f, load, r, created)
        model, cutoff, created = d["trace"]["model_id"], d["trace"]["cutoff_utc"], d["computed"]
    with np.load(root/meta["draws"], allow_pickle=False) as z:
        check((meta["model"], meta["cutoff"], meta["created"]) == (model, cutoff, created)
              and np.array_equal(h, z["home"]) and np.array_equal(a, z["away"]), "PAIR_REPLAY")
    return f["event_id"]


def _markets(events, reports):
    """Count forecast/price rows. One fixture can have separate dashboard and native laws."""
    excluded, accepted = Counter(), []
    for event in events:
        key = (event["layer"], event["event_id"])
        sample, rows = reports.get(key, (None, []))
        event.update(board_date_et=sample, compared_rows=[])
        for index, r in rows:
            if r["market"] == "DISPLAY" or r["provider"] == "VSiN":
                excluded["DISPLAY_ONLY"] += 1
            elif r["status"] != "DIAGNOSTIC":
                excluded[r.get("reason", "HOLD")] += 1
            elif r["conflict"] is not False:
                excluded["CONFLICT"] += 1
            elif (not event.get("trusted") or not _clean(r) or
                  any(event[k] != r[k] for k in ("model_id", "forecast_sha256", "cutoff"))):
                excluded["UNTRUSTED_FORECAST"] += 1
            elif (r["period"] != "FG" or r["market"] not in ("ML", "TOTAL", "ATS")
                  or r["kind"] not in ("REPORTED_OPEN", "PRESTART_RETRIEVAL_ONLY")
                  or not all(r.get(k) for k in ("operator", "source_sha256", "american", "model",
                                                "no_vig", "gap_pp"))):
                excluded["UNVERIFIED_PRODUCT"] += 1
            elif (r["timing"] != "CAPTURED_BY_CUTOFF" or
                  not clock(r["captured_at"]) <= clock(r["cutoff"]) < clock(event["start"])):
                excluded["AFTER_CUTOFF_OR_START"] += 1
            else:
                event["compared_rows"].append(index)
                accepted.append(r)
    evaluations = len(accepted)
    accepted = list({quote_id(row):row for row in accepted}.values())
    return dict(compared=len(accepted), evaluations=evaluations, excluded=dict(excluded),
                forecasts_by_layer=dict(Counter(e["layer"] for e in events if e["compared_rows"])),
                by_layer={k:sum(len(e["compared_rows"]) for e in events if e["layer"] == k)
                          for k in ("dashboard", "native")},
                **{"by_"+k:dict(Counter(r[k] for r in accepted)) for k in ("market","provider","kind","operator")})


def _capture(pages, page):
    """Count parsed price rows before any event match, regardless of model coverage."""
    provider = page.get("provider", "SBR")
    target = pages[page["league"]].setdefault(provider, dict(pages=Counter(), captured=0,
                                                        display_only=0, by_market=Counter()))
    target["pages"][page["status"]] += 1
    if page["status"] != "PARSED":
        return
    for row in page.get("quotes", page.get("rows", [])):
        if provider == "VSiN" or row["kind"] == "RAW_DISPLAY_ONLY":
            target["display_only"] += 1
        elif row.get("american"):
            market = row["market"]
            product = {"moneyline":"ML", "total":"TOTAL", "spread":"ATS"}.get(market, market)
            target["by_market"][product] += 1
            target["captured"] += 1


def build(day: str, root: Path, stages: Path | None = None) -> dict:
    """Replay retained evidence, never fetch data, score an action or promote a stage."""
    card = sw.read(root/"card.json")
    run = dict(run_id=card["run"], run_attempt=os.getenv("GITHUB_RUN_ATTEMPT", card.get("run_attempt")),
               trigger=os.getenv("GITHUB_EVENT_NAME", card.get("trigger")), code_sha=card["revision"])
    check(os.getenv("GITHUB_RUN_ID", run["run_id"]) == run["run_id"]
          and all(card.get(k, run[k]) == run[k] for k in ("run_attempt", "trigger"))
          and os.getenv("GITHUB_SHA", run["code_sha"]) == run["code_sha"], "RUN_IDENTITY")
    replay = sw.replay_models(day, root)
    check(replay == sw.read(root/"source-model-readback.json"), "SOURCE_READBACK")
    check(sw.audit(day, root) == sw.read(root/"book-readback.json"), "BOOK_READBACK")
    schedule = sw.check_stage(root/"schedule-scan", day, "schedule")
    slate = sw.read(root/"slate.json")
    boards = {d:root/("book-scan-"+d) for d in sw.board_dates(day, slate)}
    files = ["card.json","slate.json","sources.json","source-model-readback.json","source-model-use.json",
             "source-fixtures.json","source-native-pairs.json","fallback.json","book-readback.json",
             "book-comparisons.json","schedule-scan/scan.json","schedule-scan/schedule/report.json"]
    reports = dict(dashboard=sw.read(root/"book-comparisons.json"))
    native_status = "NOT_REQUESTED" if stages is None else "MISSING"
    if stages is not None and (root/"native-book-comparisons.json").is_file():
        files.append("native-book-comparisons.json")
        retained = sw.read(root/files[-1])
        if retained == sw.native_comparisons(day, stages, boards):
            reports["native"] = retained["reports"]
            native_status = "REPLAYED"
        else:
            native_status = "REJECTED"
    pages = defaultdict(dict)
    for directory in boards.values():
        files.append(directory.name+"/scan.json")
        for name in ("books","specialists"):
            files.append(directory.name+"/"+name+"/report.json")
            for page in sw.read(root/files[-1])["pages"]:
                _capture(pages, page)
    prices, forecasts = {}, {}
    for layer, report in reports.items():
        for sample, review in report.items():
            check(_clean(review), "CONTAMINATED_REVIEW")
            for game in review["games"]:
                key = layer, game["event_id"]
                check(key not in forecasts, "DUPLICATE_EVENT")
                forecasts[key] = game
                prices[key] = (sample, [])
            for i, row in enumerate(review["rows"]):
                key = layer, row["event_id"]
                check(row["league"] == forecasts[key]["league"], "MARKET_LEAGUE")
                prices[key][1].append((i,row))
    traces = sw.read(root/"source-model-use.json")
    paired = sw.read(root/"source-native-pairs.json")
    fallback = sw.read(root/"fallback.json")
    leagues = {}
    for code in LEAGUES:
        try:
            info, verified, stage = _stage(stages, day, code, run)
        except ERRORS as exc:
            info, verified, stage = dict(status="REJECTED", reason=str(exc)[:150]), {}, None
        events = list(verified.values())
        for event in events:
            event["trusted"] = True
        dashboard = Counter(games=0, trusted=0)
        for game, view in zip(slate, card["games"]):
            eid = game["id"]
            g = forecasts["dashboard", eid]
            if g["league"] != code:
                continue
            dashboard["games"] += 1
            event = {k:g[k] for k in ("event_id","start","model_id","cutoff","forecast_sha256")}
            event.update(layer="dashboard", trusted=False, use="UNVERIFIED")
            events.append(event)
            meta = paired.get(eid) or fallback.get(eid)
            if not meta:
                event["hold"] = "NO_FROZEN_PAIRS"
                continue
            try:
                check(_clean(card, game, view, meta, view["meta"]) and not game.get("quote")
                      and meta["prior_to_start"] is True, "CONTAMINATED_MODEL")
                if eid in paired:
                    event["native_event_id"] = _imported_pair(game, meta, root, stage)
                    event["use"] = "NATIVE_PAIRS"
                else:
                    check(meta["model"] == draws.VERSION and code != "CFB", "UNKNOWN_MODEL")
                    event["use"] = "HISTORY"
                    if eid in replay["verified_events"]:
                        trace = traces[eid]
                        event.update(use="DIRECT_NUMERIC", fields=["neutral"], source_sha256=trace["source_sha256"],
                                     provider_id=trace["provider_id"])
                event["trusted"] = True
                dashboard["trusted"] += 1
            except ERRORS as exc:
                event["hold"] = str(exc)[:150]
        sources = [x for x in schedule["sources"] if x["league"] == code]
        dashboard["schedule"] = [x["status"] for x in sources] or ["MISSING"]
        markets = _markets(events, prices)
        markets["publishers"] = pages[code]
        markets["captured_by_provider"] = {k:v["captured"] for k,v in pages[code].items()}
        markets["captured"] = sum(markets["captured_by_provider"].values())
        leagues[code] = dict(stage=info, dashboard=dict(dashboard), events=events, markets=markets,
            source_use=dict(dashboard_direct=sum(e["layer"] == "dashboard" and e["use"] == "DIRECT_NUMERIC" for e in events),
                            native_direct=sum(e["use"] == "DIRECT_NUMERIC" for e in verified.values()),
                            existing_native=sum(e["use"] == "EXISTING_NATIVE_INPUTS" for e in verified.values()),
                            identity_or_inherited=sum(e["use"] == "IDENTITY_OR_INHERITED" for e in verified.values())))
    return dict(schema="research.source_run_audit.v1", date_pt=day, **run, leagues=leagues,
                dashboard_feeds_complete=card["feeds"], native_comparisons=native_status,
                evidence_sha256={name:sw.scanner.digest(root/name) for name in files},
                row_index="Zero-based within board_date_et rows in book-comparisons.json or native-book-comparisons.json reports.",
                research_only=True, action_authority=False, market_input=False, publication_eligible=False,
                close_verified=False)
