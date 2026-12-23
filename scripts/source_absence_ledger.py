"""Post-forecast absence readback. Never repair a join or promote a diagnostic here."""
from collections import Counter, defaultdict
import csv
import datetime as dt
import gzip
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts import slate_draws, source_market_review as market, source_workflow as sw
from scripts.slate_native import check, sha
from scripts.source_run_audit import LEAGUES

PT = ZoneInfo("America/Los_Angeles")
PUBLISHERS = ("SportsLine", "VegasInsider", "BettingPros", "SBR", "ScoresAndOdds")
PROVENANCE = "AGGREGATOR_PUBLICATION_TIME"
FAIL = ("PIPELINE_FAILURE", "UNCLASSIFIED")
CLOCK = market._clock


def _empty_scope(day, root, code, schedule, census):
    """An empty filtered slate alone says nothing about the league's schedule."""
    proof = {k:schedule.get(k) for k in ("url","retrieved_utc","sha256","status","historical_only")}
    date = dt.date.fromisoformat(day)
    try:
        # A late packet may have zero *remaining* fixtures despite a full slate.
        codes = {"FBS","FCS"} if code == "CFB" else {code}
        excluded = [x for x in census.get("excluded",[]) if x["league"] in codes]
        if excluded and census.get("complete_sources") is True:
            feeds = [x for x in census["sources"] if x["league"] in codes]
            first = min(CLOCK(x["captured"]) for x in feeds)
            if all(CLOCK(x["start"]) <= first and
                   x["excluded"] in {"STATUS_FINAL","STATUS_IN_PROGRESS","STATUS_HALFTIME","START_PASSED"}
                   for x in excluded):
                return dict(absence_class="TIMING_HOLD",reason_code="NO_REMAINING_PREGAME_EVENTS",
                            excluded_events=excluded, first_capture=first.isoformat(), evidence_ref="sources.json")
        check(code in {"NHL","NFL","MLB","WNBA","MLS"} and schedule["league"] == code
              and schedule["date_et"] == day and schedule["url"] == sw.schedules.routes(date)[code],
              "NO_EMPTY_SCHEDULE")
        asa_failed = code == "MLS" and sw.asa_transport_failure(schedule)
        reason = "NO_SLATE_DAY" if code == "NFL" else "NO_EVENTS_IN_CAPTURED_SCOPE"
        if not asa_failed:
            check(schedule["status"] == "NO_MATCHED_FIXTURES" and schedule["http"] == 200
                  and schedule["url"] == schedule["final_url"] and CLOCK(schedule["retrieved_utc"])
                  and schedule["events"] == [], "NO_EMPTY_SCHEDULE")
            raw = (root/"schedule-scan"/"schedule"/(code+".raw")).read_bytes()
            check(sha(raw) == schedule["sha256"] and not sw.schedules.parse(raw, code, date),
                  "SCHEDULE_DRIFT")
        if code == "NHL":
            from scripts.nhl_empty_scope import zero_game_week
            proof["league_game_counts"] = zero_game_week(json.loads(raw), day)
        if code == "MLB":
            check(json.loads(raw)["totalGames"] == 0, "MLB_CENSUS")
        if code == "MLS":
            # ASA contains historical results only. A transport error remains a
            # publisher failure even when independent dated sources prove absence.
            from scripts import source_mls, source_mls_secondary as secondary
            check(schedule["historical_only"] is True, "ASA_SCOPE")
            proof["asa_error"] = schedule.get("error")
            proof["previous_attempts"] = schedule.get("previous_attempts", [])
            sprint = source_mls.verify(day,root/"schedule-scan")
            proof["sprint_status"] = sprint["status"]
            check(sprint["status"] in ("OUT_OF_SCOPE","NO_MATCHED_FIXTURES"), "MLS_SCOPE")
            if secondary.FINAL < date < secondary.NEXT:
                archive = secondary.verify(day, root)
                check(archive["status"] == "BETWEEN_SEASONS" and not archive["live_eligible"]
                      and not archive["events"], "MLS_SEASON_CENSUS")
                proof.update(season_status=archive["status"], closing_triplets=archive["closing_triplets"],
                             live_eligible=False, secondary_sha256=sw.scanner.digest(root/"mls-secondary/report.json"))
                reason = "BETWEEN_SEASONS"
            elif asa_failed:
                check(sprint["status"] == "NO_MATCHED_FIXTURES", "MLS_NO_INDEPENDENT_CENSUS")
        feeds = [x for x in census["sources"] if x["league"] == code]
        check(census["day"] == day and census["counts"][code] == 0 and
              len(feeds) == 2 and {x["date"] for x in feeds} ==
              {(date+dt.timedelta(days=i)).strftime("%Y%m%d") for i in (0,1)}, "ESPN_DATE_SCOPE")
        proof["scoreboards"] = [x["sha256_raw"] for x in feeds]
        for x in feeds:
            body = gzip.decompress((root/"raw"/f"{code}_{x['date']}.json.gz").read_bytes())
            from scripts.slate_sources import SLUGS
            expected = f"https://site.api.espn.com/apis/site/v2/sports/{SLUGS[code]}/scoreboard?dates={x['date']}&limit=500"
            payload = json.loads(body)
            check(x["status"] == "ok" and sha(body) == x["sha256_raw"] and x["url"] == expected
                  and CLOCK(x["captured"]) and not payload.get("error") and not payload.get("errors")
                  and isinstance(payload["events"],list) and x["n"] == len(payload["events"]) < 500
                  and not any(CLOCK(e["date"]).astimezone(PT).date() == date
                              for e in payload["events"]), "SCOREBOARD_NOT_EMPTY")
        return dict(absence_class="OUT_OF_SCOPE", reason_code=reason, schedule=proof)
    except (KeyError, ValueError, TypeError, AttributeError, OSError, EOFError, ImportError) as exc:
        return dict(absence_class="PIPELINE_FAILURE", reason_code="EMPTY_SCOPE_UNVERIFIED",
                    schedule=proof, detail=str(exc)[:120])


def _support(game, root):
    """Replay the actual input failure before attributing a missing pair to sparse history."""
    history = sw.read(root/"paired"/"CBB.json")
    data = history["accepted"]
    check(data["league"] == "CBB" and slate_draws.sha(slate_draws.packed(data)) == history["sha256"]
          and history["code_sha256"] == sw.scanner.digest(Path(slate_draws.__file__)), "HISTORY_OR_CODE")
    members = set(data["teams"])
    finals = [data["history"][k] for k in sorted(data["history"])]
    try:
        slate_draws.fit("CBB", finals, members)(game)
    except ValueError as exc:
        check(str(exc) == "Insufficient joint support", "DIFFERENT_SUPPORT_ERROR")
    else:
        raise ValueError("SUPPORT_ERROR_NOT_REPRODUCED")
    mask = (game["hid"] in members, game["aid"] in members)
    n = sum((h in members,a in members) == mask for x,y,s,t,*_ in finals if s != t
            for h,a in ((x,y),(y,x)))
    check(n < 20 and CLOCK(history["cutoff"]) < CLOCK(game["start"]), "SUPPORT_OR_WINDOW")
    return dict(support_count=n, minimum_support=20, history_cutoff=history["cutoff"],
                history_sha256=history["sha256"])


def _game(code, event, view, error, root):
    game = {k:event.get(k) for k in ("layer","event_id","start","cutoff","model_id","forecast_sha256","use")}
    game.update(league=code, home=view.get("home"), away=view.get("away"), captured_at=view.get("captured"),
                comparisons=len(event["compared_rows"]), trusted=event["trusted"],
                evidence_ref="source-run-audit.json", draws=view.get("n"))
    if event["trusted"]:
        status, reason = ("SIMULATED" if event["layer"] == "dashboard" else "NATIVE_VERIFIED"), event["use"]
    else:
        status, reason = FAIL
        game.update(detail=error or event.get("hold"))
        if error:
            game["evidence_ref"] = "paired/errors.json"
        if code == "CFB" and error == "CFB_HISTORY_OFFLINE_ONLY" and view.get("disposition") == "CFB_OFFLINE_ONLY":
            status, reason = "MODEL_NOT_APPROVED", "CFB_HISTORY_OFFLINE_ONLY"
        elif code == "CBB" and error == "Insufficient joint support":
            try:
                game.update(_support(view, root))
                status, reason = "INPUTS_MISSING", "INSUFFICIENT_JOINT_SUPPORT"
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                game.update(detail=str(exc))
        elif error in ("Missing distinct team history", "Insufficient regular-season history"):
            status, reason = "INPUTS_MISSING", "INSUFFICIENT_HISTORY"
        elif error == "History cutoff after scheduled start":
            status, reason = "TIMING_HOLD", "HISTORY_AFTER_START"
        elif event.get("hold") == "CONTAMINATED_MODEL":
            status, reason = "PIPELINE_FAILURE", "CONTAMINATED_MODEL"
    return dict(game, disposition=status, absence_class=None if event["trusted"] else status, reason_code=reason)


def _decision(row, reason, game, review, accepted):
    if row["time_vs_start"] == "UNVERIFIED":
        return "CLOCK_UNVERIFIED", "NO_CAPTURE_OR_START_CLOCK"
    if row["start_date_pt"] != row["date_pt"]:
        return "OUT_OF_SCOPE", "WRONG_PACIFIC_SLATE"
    if row["time_vs_start"] == "AT_OR_AFTER_START":
        return "TIMING_HOLD", "CAPTURE_AT_OR_AFTER_START"
    if reason:
        if reason in {"REVERSED_ORIENTATION","START_UNRESOLVED","AMBIGUOUS_GAME","TEAM_PAIR_UNRESOLVED",
                      "PROVIDER_TEAM_ID_UNRESOLVED"}:
            return "SCHEDULE_HOLD", reason
        return FAIL
    if not game:
        return FAIL
    if not game["trusted"]:
        return game["absence_class"], game["reason_code"]
    if review.get("conflict"):
        return "STALE_HOLD", "CONFLICTING_OPENERS"
    cutoff = CLOCK(game["cutoff"])
    if not cutoff or review.get("reason") in {"UNBOUND_PRICE_CLOCK","CAPTURE_CLOCK_MISMATCH"}:
        return "CLOCK_UNVERIFIED", "UNVERIFIED_PRICE_OR_CUTOFF"
    if CLOCK(row["captured_at"]) > cutoff:
        return "TIMING_HOLD", "AFTER_FORECAST_CUTOFF"
    if row["period"] != "FG":
        return "OUT_OF_SCOPE", "NO_PERIOD_LAW"
    if accepted:
        check(review["timing"] == "CAPTURED_BY_CUTOFF" and review["status"] == "DIAGNOSTIC"
              and cutoff < CLOCK(game["start"]) and review["forecast_sha256"] == game["forecast_sha256"],
              "ACCEPTED_ROW_DRIFT")
        return "COMPARED", "VERIFIED_BY_CUTOFF"
    if review.get("reason") in {"NO_RETAINED_MODEL_LAW","MISSING_DRAW_OR_TIE_LAW","NO_DECISIVE_DRAWS"}:
        return "INPUTS_MISSING", review["reason"]
    return "PIPELINE_FAILURE", review.get("reason", "UNCLASSIFIED")


def _prices(day, root, reports, events, games):
    for date, board in reports["dashboard"].items():
        folder = root/("book-scan-"+date)
        positions = Counter()
        for index,(provider,page,names,q) in enumerate(market._pages(folder,Counter())):
            code = page["league"]
            start = q.get("scheduled_start",q.get("start"))
            stamp = page.get("retrieved",page.get("retrieved_utc"))
            issued = q.get("timestamp_source",q.get("quote_time"))
            time, at, published = CLOCK(start), CLOCK(stamp), CLOCK(issued)
            market_id = market._MARKETS.get(q.get("market"),q.get("market"))
            row = dict(league=code, date_pt=day, board_date_et=date, ordinal=index, source=provider,
                       provider_event_id=q.get("provider_event_id",q.get("event_id")),
                       home=q.get("home",q.get("home_id")),away=q.get("away",q.get("away_id")),
                       operator=market._operator(q.get("sportsbook",q.get("book"))), market=market_id,
                       prices=json.dumps(q.get("american"),sort_keys=True),
                       lines=json.dumps(q.get("lines",q.get("home_line_or_total")),sort_keys=True),
                       period=q["period"],kind=q["kind"],start=start, captured_at=stamp, publication_time=issued,
                       publication_time_verified=bool(at and published and published<=at),
                       retrieval_time_verified=bool(at), provenance_class=PROVENANCE,
                       start_date_pt=time.astimezone(PT).date().isoformat() if time else None,
                       time_vs_start="UNVERIFIED" if not time or not at else
                                     "BEFORE_START" if at < time else "AT_OR_AFTER_START",
                       evidence_ref=folder.name+"/"+("books" if provider=="SBR" else "specialists")+"/report.json",
                       source_sha256=page["sha256"],source_url=page["url"])
            for layer, samples in reports.items():
                if date not in samples or (layer=="native" and
                        not any(x["league"]==code for x in samples[date]["games"])):
                    continue
                report = samples[date]
                key, reason = market._match(report["games"],provider,page,names,q)
                review, event, game, i = {}, {}, None, None
                if key is not None:
                    i = positions[layer]
                    positions[layer] += 1
                    review = report["rows"][i]
                    eid = report["games"][key]["event_id"]
                    check((review["event_id"],review["provider"],review["source_sha256"],
                           review["provider_event_id"],review["captured_at"]) ==
                          (eid,provider,page["sha256"],row["provider_event_id"],stamp), "PRICE_BINDING")
                    event, game = events.get((layer,eid), {}), games.get((layer,eid))
                    if layer=="dashboard":
                        check(game is not None, "MISSING_DASHBOARD_EVENT")
                if provider == "VSiN" or q["kind"] == "RAW_DISPLAY_ONLY" or not q.get("american"):
                    continue
                accepted = i in event.get("compared_rows", [])
                status, cause = _decision(row, reason, game, review, accepted)
                check((status=="COMPARED") == accepted, "COMPARISON_DRIFT")
                prefix = "" if layer=="dashboard" else "native_"
                fields = dict(event_id=review.get("event_id"), cutoff=review.get("cutoff"), row_index=i,
                              record_state="MATCHED_COMPLETE" if key is not None else "UNMATCHED_COMPLETE",
                              disposition=status, absence_class=None if accepted else status,
                              reason_code=cause, match_error=reason, review_reason=review.get("reason"))
                if reason == "REVERSED_ORIENTATION" and provider != "SportsLine":
                    flip, _ = market._match(report["games"],provider,page,names,dict(q,home=q["away"],away=q["home"]))
                    if flip is not None:
                        fields["reversed_candidate_id"] = report["games"][flip]["event_id"]
                row.update({prefix+k:v for k,v in fields.items()})
            if "disposition" in row:
                yield row
        for layer, samples in reports.items():
            if date in samples:
                check(positions[layer] == len(samples[date]["rows"]), "LOST_MATCHED_ROWS")


def _times(rows):
    out = dict(records=len(rows))
    for name in ("retrieval_time_verified", "publication_time_verified"):
        n = sum(r[name] for r in rows)
        out[name] = dict(count=n,share=n/len(rows) if rows else None)
    return out


def _breakdown(rows):
    return dict(count=len(rows), by_market=Counter(r["market"] for r in rows),
                by_source=Counter(r["source"] for r in rows),by_reason=Counter(r["reason_code"] for r in rows),
                by_disposition=Counter(r["disposition"] for r in rows))


def _cohorts(rows):
    counts = Counter((r["league"],r["event_id"],r["provider_event_id"],r["source"],r["market"],
                      r["disposition"],r["reason_code"]) for r in rows)
    fields = ("league","event_id","provider_event_id","source","market","disposition","reason_code")
    return [dict(zip(fields,key),count=n) for key,n in counts.items()]


def _retained_hold(stages, audit, code, stage):
    from scripts import research_coverage_readback as reader
    from scripts.daily_card_workflow import EMPTY_PROVIDER
    status = stage["status"]
    if (stages is None or code not in {"NHL","NBA"}
            or status not in reader.HELD | {reader.CENSUS_HOLD, EMPTY_PROVIDER}):
        return None
    folder = "evidence-{}-{}-{}-{}".format(code.lower(),audit["date_pt"],audit["run_id"],audit["run_attempt"])
    check(stage["stage"] == folder, "HOLD_ATTEMPT")
    report = reader.stage_report(stages/folder,code.lower(),audit["date_pt"],audit["run_id"],
                                 audit["run_attempt"],audit["code_sha"])
    check(report["receipt_status"] == status and report["winner_rows_readback"] == 0
          and all(report[k] == stage[k] for k in ("manifest_sha256","receipt_sha256")), "HOLD_BINDING")
    if status == EMPTY_PROVIDER:
        return dict(disposition="OUT_OF_SCOPE", reason_code=status, evidence_sha256=stage["receipt_sha256"])
    if status == reader.CENSUS_HOLD:
        return dict(disposition="SCHEDULE_HOLD", reason_code=status, evidence_sha256=stage["receipt_sha256"])
    holds = report["availability_holds"]
    return dict(disposition="MODEL_NOT_APPROVED" if status=="AVAILABILITY_FIT_UNENROLLED" else "INPUTS_MISSING",
                reason_code=status, evidence_sha256=report["availability_holds_sha256"],
                counts=Counter(h["reason"] for h in holds.values()),
                source_holds=Counter(h["source_reason"] for h in holds.values() if h["source_reason"]),
                fixtures=report["fixture_rows"])


def _fixture_reasons(stages, audit, code, entry):
    """Explain an empty producer with the bound native inventory, independently of price timing."""
    from scripts import slate_native
    stage = entry["stage"]
    retained = _retained_hold(stages, audit, code, stage)
    if retained:
        return retained
    if (stages is None or stage.get("status") not in {"PARTIAL_NATIVE_OUTPUT","VERIFIED_NATIVE_OUTPUT"}
            or stage.get("verified") != 0 or code not in {"CBB","NHL","NBA","MLB","MLS","WNBA"}):
        return None
    rec, card, read, provenance = slate_native.stage(stages,audit["date_pt"],code.lower())
    check(all(stage[k]==v for k,v in provenance.items()) and rec["run_id"] == audit["run_id"]
          and rec["run_attempt"] == audit["run_attempt"] and rec["code_sha"] == audit["code_sha"]
          and rec["producer"]["trigger"] == audit["trigger"] and not rec["verified_event_ids"]
          and rec["native_forecast_count"] == card["forecast_count"] == 0, "ABSENCE_RECEIPT")
    if code=="CBB":
        fixtures = rec["fixture_dispositions"]
        digest = stage["receipt_sha256"]
    else:
        digest = rec["fixture_inventory_sha256"]
        inventory = json.loads(read(rec["fixture_inventory"],digest))
        check(inventory["league"].upper()==code and inventory["date"]==audit["date_pt"],"FIXTURE_SCOPE")
        fixtures = inventory["fixtures"]
    check(len(fixtures) == len({r["event_id"] for r in fixtures}) == rec["native_scheduled"],
          "ABSENCE_FIXTURE_CENSUS")
    rows = []
    for r in fixtures:
        cause = r["disposition"] if code=="CBB" else r["reason"]
        group = "PIPELINE_FAILURE"
        if code=="CBB":
            if cause=="MISSED_PREGAME_WINDOW":
                group = "TIMING_HOLD"
            elif cause=="OUTSIDE_VERIFIED_D1_PAIR":
                group = "OUT_OF_SCOPE"
            elif cause.startswith("RECONCILIATION_HOLD:"):
                group = "SCHEDULE_HOLD"
        elif (cause=="PROVIDER_STATUS_NOT_SCHEDULED" and
              r["provider_status"] in {"STATUS_FINAL","STATUS_IN_PROGRESS","STATUS_HALFTIME"}
              and slate_native.clock(r["start_time_utc"]) <= slate_native.clock(r["evaluated_at_utc"])):
            group = "TIMING_HOLD"
        rows.append(dict(event_id=r["event_id"],start=r["start_time_utc"],absence_class=group,
                         reason_code=cause,provider_status=r.get("provider_status")))
    if not rows:
        return None
    counts = Counter(r["absence_class"] for r in rows)
    verdict = "PIPELINE_FAILURE" if counts["PIPELINE_FAILURE"] else next(iter(counts)) if len(counts)==1 else "MIXED"
    return dict(disposition=verdict,reason_code="NATIVE_FIXTURE_DISPOSITIONS",evidence_sha256=digest,
                counts=counts,fixtures=rows)


def _native_stage(entry):
    """Only a bound, explicit producer status can explain a missing native output."""
    stage = entry["stage"]
    status = stage["status"]
    if status == "NOT_REQUESTED":
        return dict(disposition="NOT_REQUESTED", reason_code="INITIAL_PASS")
    if stage.get("receipt_sha256"):
        if stage.get("verified"):
            return dict(disposition="NATIVE_VERIFIED", reason_code=status)
        if status in {"NO_SCHEDULED_EVENTS_IN_RECONCILED_SCOPE","NO_SCHEDULED_EVENTS_IN_CAPTURED_PROVIDER_SCOPE"}:
            return dict(disposition="OUT_OF_SCOPE", reason_code=status)
        if status == "BLOCKED_OR_FAILED" and stage.get("reason","").startswith("MODEL_NOT_APPROVED:CFB_POSTSEASON"):
            return dict(disposition="MODEL_NOT_APPROVED",reason_code="CFB_POSTSEASON")
    return dict(disposition="PIPELINE_FAILURE",reason_code=status if status in {"MISSING","REJECTED"} else "UNCLASSIFIED")


def rollup(games, rows):
    compared = [r for r in rows if r["disposition"]=="COMPARED"]
    unsimulated = {g["event_id"] for g in games if not g["trusted"]}
    missing = [r for r in rows if r["event_id"] in unsimulated]
    unmatched = [r for r in rows if r["event_id"] is None]
    other = [r for r in rows if r["event_id"] is not None and r["event_id"] not in unsimulated
             and r["disposition"]!="COMPARED"]
    unclassified = sum(r["reason_code"]=="UNCLASSIFIED" for r in rows+games)
    return dict(games=len(games), simulated=len(games)-len(unsimulated),
                games_compared=sum(bool(g["comparisons"]) for g in games),
                draws=sum(g["draws"] or 0 for g in games),
                game_dispositions=Counter(g["disposition"] for g in games), unclassified=unclassified,
                uncompared_by_game_market_source=_cohorts(missing+unmatched+other),
                by_time_vs_start=Counter(r["time_vs_start"] for r in rows),
                complete_records=_breakdown(rows), compared=_breakdown(compared),
                unsimulated_game_records=_breakdown(missing), unmatched_or_partial_records=_breakdown(unmatched),
                matched_forecast_holds=_breakdown(other), by_kind=Counter(r["kind"] for r in compared),
                timestamp_coverage=dict(collected=_times(rows), compared=_times(compared)))


def _pages(root, samples, scheduled):
    sources = {k:dict(source=k,provenance_class=PROVENANCE,provider_type="CONSUMER_AGGREGATOR",
                      authenticated_sportsbook_feed=False,first_scheduled_observation=None,
                      status="PROVISIONAL",pages=Counter(),receipts=[]) for k in PUBLISHERS}
    holds = defaultdict(Counter)
    for date in samples:
        for stage in ("books","specialists"):
            path = root/("book-scan-"+date)/stage/"report.json"
            for page in sw.read(path)["pages"]:
                name = page.get("provider","SBR")
                if name not in sources:
                    continue
                row = sources[name]
                row["pages"][page["status"]] += 1
                holds[page["league"],name].update(page.get("holds",{}))
                at = page.get("retrieved",page.get("retrieved_utc"))
                row["receipts"].append(dict(league=page["league"], captured_at=at, sha256=page.get("sha256"),
                                            status=page["status"], evidence_ref=str(path.relative_to(root))))
                if scheduled and page["status"]=="PARSED" and CLOCK(at) and page.get("sha256"):
                    first = row["first_scheduled_observation"]
                    if not first or CLOCK(at) < CLOCK(first):
                        row.update(status="OBSERVED", first_scheduled_observation=at)
    return sources, holds


def _csv(path, rows):
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("x",newline="",encoding="utf-8") as f:
        writer = csv.DictWriter(f,fieldnames=keys or ["league","event_id","disposition","reason_code"])
        writer.writeheader()
        writer.writerows(rows)


def write_ledger(day: str, root: Path, audit: dict, stages=None) -> dict:
    """Write three append-only sidecars after the run's existing readbacks."""
    check(audit == sw.read(root/"source-run-audit.json") and audit["date_pt"] == day
          and audit["action_authority"] is False and audit["market_input"] is False
          and set(audit["leagues"]) == set(LEAGUES), "AUDIT_BINDING")
    for name,digest in audit["evidence_sha256"].items():
        check((root/name).resolve().is_relative_to(root.resolve()) and sw.scanner.digest(root/name) == digest,
              "AUDIT_EVIDENCE_DRIFT")
    card, census = sw.read(root/"card.json"), sw.read(root/"sources.json")
    check(card["day"] == day and card["authority"] is False and
          all(card.get(key)==audit[field] for key,field in (("run","run_id"),("revision","code_sha"),
              ("run_attempt","run_attempt"),("trigger","trigger"))), "CARD_BINDING")
    scheduled = audit["trigger"]=="schedule" and str(audit["run_id"]).isdigit() and bool(audit["run_attempt"])
    reports = dict(dashboard=sw.read(root/"book-comparisons.json"))
    if audit["native_comparisons"] == "REPLAYED":
        reports["native"] = sw.read(root/"native-book-comparisons.json")["reports"]
    views = {x["id"]:x for x in card["games"]}
    errors = sw.read(root/"paired/errors.json") if (root/"paired/errors.json").exists() else {}
    games, events = {}, {}
    for code, entry in audit["leagues"].items():
        for event in entry["events"]:
            key = event["layer"], event["event_id"]
            check(key not in events, "DUPLICATE_EVENT")
            events[key] = event
            view = views[key[1]] if key[0]=="dashboard" else {}
            games[key] = _game(code,event,view,errors.get(key[1]),root)
    check(set(views)=={eid for layer,eid in games if layer=="dashboard"}, "GAME_CENSUS")
    rows = list(_prices(day,root,reports,events,games))
    dashboard = [g for g in games.values() if g["layer"]=="dashboard"]
    check(all(r["source"] in PUBLISHERS for r in rows), "UNKNOWN_PRICE_PROVENANCE")
    for row in rows:
        row["native_stage_status"] = audit["leagues"][row["league"]]["stage"]["status"]
        row["native_route"] = "DIRECT_NATIVE" if "native_disposition" in row else "NONE"
        if "native_disposition" not in row:
            event = games.get(("dashboard",row["event_id"]))
            if event and event["use"]=="NATIVE_PAIRS" and event["trusted"]:
                row.update(native_route="NATIVE_PAIRS", native_disposition=row["disposition"], native_reason_code=row["reason_code"],
                           native_event_id=events["dashboard",row["event_id"]].get("native_event_id"))
            else:
                row.update(native_disposition="NOT_REVIEWED",native_reason_code="NO_NATIVE_PRICE_REPORT")
    for event in dashboard:
        linked = [r for r in rows if r.get("event_id")==event["event_id"]]
        reversed_count = sum(r.get("reversed_candidate_id")==event["event_id"] for r in rows)
        event.update(matched_prices=len(linked),reversed_candidates=reversed_count,
                     comparison_reason="VERIFIED_BY_CUTOFF" if event["comparisons"] else
                     event["reason_code"] if not event["trusted"] else
                     "REVERSED_ORIENTATION" if reversed_count and not linked else
                     "NO_EXACT_PRICE_MATCH" if not linked else "ALL_MATCHED_PRICES_HELD")
    sources, holds = _pages(root,reports["dashboard"],scheduled)
    for provider,source in sources.items():
        prices = [r for r in rows if r["source"]==provider]
        source.update(collected=_times(prices),compared=_times([r for r in prices if r["disposition"]=="COMPARED"]))
    schedules = sw.read(root/"schedule-scan/schedule/report.json")["sources"]
    leagues = {}
    for code,entry in audit["leagues"].items():
        fixtures = [g for g in dashboard if g["league"]==code]
        prices = [r for r in rows if r["league"]==code]
        result = leagues[code] = rollup(fixtures, prices)
        if not fixtures:
            selected = [x for x in schedules if x["league"]==code]
            result["empty_scope"] = _empty_scope(day,root,code,selected[0] if len(selected)==1 else {},census)
        result["native_stage"] = entry["stage"]
        try:
            result["native_scope"] = _fixture_reasons(stages,audit,code,entry) or _native_stage(entry)
        except (KeyError, ValueError, TypeError, AttributeError, OSError) as exc:
            result["native_scope"] = dict(disposition="PIPELINE_FAILURE",
                                          reason_code="NATIVE_INVENTORY_UNVERIFIED",detail=str(exc)[:140])
        result["native_comparisons"] = sum(len(e["compared_rows"]) for e in entry["events"] if e["layer"]=="native")
        result["native_pair_comparisons"] = sum(g["comparisons"] for g in fixtures if g["use"]=="NATIVE_PAIRS")
        result["parser_holds_by_source"] = {k:v for (lg,k),v in holds.items() if lg==code and v}
        result["unmatched_complete_records"] = result["unmatched_or_partial_records"]["count"]
        result["invalid_or_partial_parser_holds"] = {
            k:v["INCOMPLETE_OR_INVALID_PAIR"] for k,v in result["parser_holds_by_source"].items()
            if v.get("INCOMPLETE_OR_INVALID_PAIR")}
        # Early dashboard probes recorded forecast counts in by_layer. Use retained
        # row indexes for those packets and require the same total in either schema.
        compared = result["compared"]["count"]
        check(compared==sum(g["comparisons"] for g in fixtures), "EVENT_INDEX_CENSUS")
        if "captured" in entry["markets"]:
            check(len(prices)==entry["markets"]["captured"] and
                  compared == entry["markets"]["by_layer"]["dashboard"], "PRICE_CENSUS")
        if "compared" in entry["markets"]:
            evaluations = entry["markets"].get("evaluations", entry["markets"]["compared"])
            check(compared+result["native_comparisons"] == evaluations, "COMPARISON_CENSUS")
            result["distinct_compared_prices"] = entry["markets"]["compared"]
    summary = rollup(dashboard,rows)
    summary["failed_schedule_publishers"] = [dict(league=x["league"],url=x.get("url"),error=x.get("error"))
                                               for x in schedules if x.get("status")=="FAILED"]
    summary["unknown_native_stages"] = [code for code,v in leagues.items()
                                         if v["native_scope"]["reason_code"]=="UNCLASSIFIED"]
    summary["native_inventory_failures"] = [code for code,v in leagues.items()
                                            if v["native_scope"]["disposition"]=="PIPELINE_FAILURE"]
    summary["unverified_empty_scopes"] = [code for code,v in leagues.items()
                                         if v.get("empty_scope",{}).get("absence_class")=="PIPELINE_FAILURE"]
    data = {k:audit[k] for k in ("date_pt","trigger","run_id","run_attempt","code_sha","native_comparisons")}
    data.update(schema="research.source_absence_ledger.v1", built=card["built"], rollup=summary,
                leagues=leagues,games=list(games.values()),source_table=sources,
                study="SCHEDULED" if scheduled else "SIMULATION_ONLY",
                gate="Timestamped retrieval <= frozen forecast cutoff < scheduled start. No lower age limit.",
                timestamp_coverage=summary["timestamp_coverage"], authenticated_sportsbook_feed=False,
                parser_holds_count_as_prices=False, research_only=True, action_authority=False,
                official_units=0, market_overlay=False, publication_eligible=False, close_verified=False)
    _csv(root/"source-absence-ledger.csv", data["games"])
    _csv(root/"source-price-ledger.csv", rows)
    data["evidence_sha256"] = {name:sw.scanner.digest(root/name) for name in (
        "source-run-audit.json","paired/errors.json","paired/CBB.json",
        "source-absence-ledger.csv","source-price-ledger.csv","mls-secondary/report.json") if (root/name).exists()}
    sw.write(root/"source-absence-ledger.json",data)
    return data
