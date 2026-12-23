"""Compare the first retained board to later native forecasts from the same execution.

Guard against a common timing gap. A refresh page can arrive after the native
cutoff even when a complete pair was retained in the initial pass. Each pass
has its own evidence. Never splice lines, reuse a different attempt or add up
the observations as independent trials.
"""
from collections import Counter
from scripts import source_workflow as sw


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
        trusted = {(e["layer"], e["event_id"], e["model_id"], e["forecast_sha256"], e["cutoff"])
                   for e in entry["events"] if e["trusted"] and
                   (e["layer"] == "native" or e["use"] == "NATIVE_PAIRS")}
        rows, matched, events = [], 0, set()
        for layer, samples in reports.items():
            for report in samples.values():
                for row in report["rows"]:
                    if row["league"] != league:
                        continue
                    matched += 1
                    key = (layer,row["event_id"],row["model_id"],row["forecast_sha256"],row["cutoff"])
                    if (key in trusted and row["period"] == "FG" and row["status"] == "DIAGNOSTIC"
                            and row["conflict"] is False and row["timing"] == "CAPTURED_BY_CUTOFF"):
                        rows.append(row)
                        events.add(row["event_id"])
        results[league] = dict(matched=matched, compared=len(rows), events=sorted(events),
            **{"by_"+k:dict(Counter(r[k] for r in rows)) for k in ("market","provider","kind","operator")})
    return results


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
        out.update(status="REPLAYED", initial_card_sha256=sw.scanner.digest(prior/"card.json"),
                   initial_scan_sha256={d:sw.scanner.digest(p/"scan.json") for d,p in boards.items()},
                   refresh_audit_sha256=sw.scanner.digest(root/"source-run-audit.json"),
                   stages=native["stages"], reports=reports, leagues=_count(reports,audit))
    except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError) as exc:
        out.update(status="HOLD", reason=str(exc)[:180])
    return out
