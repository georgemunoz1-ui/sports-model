"""Compare the first retained board to later native forecasts from the same execution.

Guard against a common timing gap. A refresh page can arrive after the native
cutoff even when a complete pair was retained in the initial pass. Each pass
has its own evidence. Never splice lines, reuse a different attempt or add up
the observations as independent trials.
"""
import json
from collections import Counter
from zoneinfo import ZoneInfo
from scripts import source_workflow as sw
from scripts.source_native_laws import quote_id


def _identity(first, current, day):
    if (not day or first["day"] != day or current["day"] != day or
            first["authority"] is not False or current["authority"] is not False or
            any(not first.get(k) or first[k] != current.get(k)
                for k in ("run","revision","run_attempt","trigger")) or
            first["trigger"] not in {"schedule", "workflow_dispatch"} or
            sw.schedules.clock(first["built"]) > sw.schedules.clock(current["built"])):
        raise ValueError("INITIAL_EXECUTION_MISMATCH")


def _count(reports, audit):
    """Require both a verified forecast in the refresh and a full pair by its cutoff."""
    results = {}
    for league, entry in audit["leagues"].items():
        trusted = {(e["layer"], e["event_id"], e["model_id"], e["forecast_sha256"], e["cutoff"]):
                   e.get("native_event_id") or e["event_id"] for e in entry["events"] if e["trusted"] and
                   (e["layer"] == "native" or e["use"] == "NATIVE_PAIRS")}
        rows, matched, events = {}, set(), set()
        routes = {"native":set(),"pairs":set()}
        evaluations = 0
        for layer, samples in reports.items():
            for report in samples.values():
                for row in report["rows"]:
                    if row["league"] != league:
                        continue
                    observation = quote_id(row)
                    matched.add(observation)
                    key = (layer,row["event_id"],row["model_id"],row["forecast_sha256"],row["cutoff"])
                    if (key in trusted and row["period"] == "FG" and row["status"] == "DIAGNOSTIC"
                            and row["conflict"] is False and row["timing"] == "CAPTURED_BY_CUTOFF"):
                        evaluations += 1
                        routes["native" if layer=="native" else "pairs"].add(observation)
                        rows[observation] = row
                        events.add(trusted[key])
        rows = list(rows.values())
        results[league] = dict(matched=len(matched), compared=len(rows), evaluations=evaluations,
            direct_native=len(routes["native"]), pair_imports=len(routes["pairs"]),
            both_routes=len(routes["native"] & routes["pairs"]), events=sorted(events),
            **{"by_"+k:dict(Counter(r[k] for r in rows)) for k in ("market","provider","kind","operator")})
    return results


def _elapsed(first, current, excluded):
    """A changed tip, cancellation or dropped feed cannot prove that an event started."""
    allowed = {"STATUS_IN_PROGRESS","STATUS_FINAL","STATUS_HALFTIME","START_PASSED"}
    seen = {g["id"] for g in current["games"]}
    result = []
    for g in first["games"]:
        if g["league"] not in {"CBB","NFL"} or g["id"] in seen:
            continue
        hits = [e for e in excluded if e["id"]==g["id"] and e["league"]==g["league"]]
        start = sw.schedules.clock(g["start"])
        if (hits and all(e["excluded"] in allowed and sw.schedules.clock(e["start"])==start for e in hits)
                and sw.schedules.clock(g["captured"]) < start <= sw.schedules.clock(current["built"])):
            result.append(g)
    return result


def _prior_pairs(day, first, current, root, stages, boards, audit):
    """Read original CBB/NFL pairs even if the game started between the two passes."""
    from scripts import slate_native as native, source_market_review as review
    import numpy as np
    cutoff_check = native.clock
    selected, evidence, held = [], [], {}
    for g in _elapsed(first,current,sw.read(root/"sources.json")["excluded"]):
        code, eid = g["league"],g["id"]
        try:
            rec, card, load, provenance = native.stage(stages,day,code.lower())
            entry = audit["leagues"][code]
            if (any(provenance[k] != entry["stage"][k] for k in provenance) or
                    rec["run_id"] != current["run"] or rec["run_attempt"] != current["run_attempt"]
                    or rec["code_sha"] != current["revision"]):
                raise ValueError("ELAPSED_STAGE_BINDING")
            f = native.forecast(g,rec,card)
            event, = [e for e in entry["events"] if e["layer"]=="native" and e["trusted"]
                      and e["event_id"]==f["event_id"] and e["forecast_sha256"]==rec["card_sha256"]]
            model, cutoff, created = f["model_id"],card["as_of_utc"],card["generated_at_utc"]
            if code=="CBB":
                h,a,sim = native.cbb(g,f,load)
            else:
                controls = json.loads(load("designation-research/inputs.json"))
                if controls.get("holds",{}).get(f["event_id"]):
                    raise ValueError("HELD_COMBINED_PAIR")
                h,a,sim,d = native.combined(g,f,load,rec,created)
                model,cutoff,created = d["trace"]["model_id"],d["trace"]["cutoff_utc"],d["computed"]
            if not cutoff_check(cutoff) <= cutoff_check(created) < cutoff_check(g["start"]):
                raise ValueError("ELAPSED_FORECAST_CLOCK")
            game = dict(event_id=eid,league=code,home=g["home"],away=g["away"],start=g["start"],
                        forecast_sha256=sim["sha256"],model_id=model,cutoff=cutoff)
            evidence.append(dict(game,layer="elapsed",trusted=True,use="NATIVE_PAIRS",
                                 native_event_id=event["event_id"],created=created,card_sha256=rec["card_sha256"]))
            selected.append(dict(game,scores=np.column_stack((h,a))))
        except (OSError,ValueError,KeyError,TypeError,AttributeError,IndexError) as exc:
            held[eid]=str(exc)[:160]
    reports={}
    for sample,folder in boards.items():
        games=[g for g in selected if cutoff_check(g["start"]).astimezone(
               ZoneInfo("America/New_York")).date().isoformat()==sample]
        if games:
            reports[sample]=review.review(folder,games)
    return reports,evidence,held


def build(day, root, prior, stages, audit):
    out = dict(schema="research.early_native_quotes.v1", date_pt=day, forecast_input=False,
               action_authority=False, close_verified=False, publication_eligible=False)
    try:
        first, current = sw.read(prior/"card.json"), sw.read(root/"card.json")
        _identity(first,current,day)
        if sw.audit(day,prior) != sw.read(prior/"book-readback.json"):
            raise ValueError("INITIAL_BOOK_REPLAY")
        boards = {d:prior/("book-scan-"+d) for d in sw.board_dates(day,sw.read(prior/"slate.json"))}
        pairs = sw.read(root/"source-native-pairs.json")
        selected = [g for g in sw.read(root/"slate.json") if g["id"] in pairs]
        paired = sw.compare(day,root,selected,{},pairs,boards)
        native = sw.native_comparisons(day,stages,boards)
        reports = dict(dashboard=paired,native=native["reports"])
        elapsed,evidence,held=_prior_pairs(day,first,current,root,stages,boards,audit)
        if elapsed:
            reports["elapsed"]=elapsed
        extended = {"leagues":{k:dict(v,events=v["events"]+[e for e in evidence if e["league"]==k])
                               for k,v in audit["leagues"].items()}}
        out.update(status="REPLAYED", elapsed_pairs=evidence, elapsed_holds=held, initial_card_sha256=sw.scanner.digest(prior/"card.json"),
                   initial_scan_sha256={d:sw.scanner.digest(p/"scan.json") for d,p in boards.items()},
                   refresh_audit_sha256=sw.scanner.digest(root/"source-run-audit.json"),
                   stages=native["stages"], reports=reports, leagues=_count(reports,extended))
    except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError) as exc:
        out.update(status="HOLD", reason=str(exc)[:180])
    return out
