"""Read-only producer and retrieval timing for an individual Pacific slate and pass."""
from collections import Counter
import csv
import datetime as dt
import os
from zoneinfo import ZoneInfo

from scripts import source_workflow as sw
from scripts.daily_slot import CRONS, PRIMARY as CRON
from scripts.slate_native import clock, check

PT = ZoneInfo("America/Los_Angeles")


def planned(day, trigger, expression):
    if trigger != "schedule":
        return None
    check(expression in CRONS, "UNRECOGNIZED_DAILY_CRON")
    minute, hour = [int(n) for n in CRON.split()[:2]]
    date = dt.date.fromisoformat(day)
    target = dt.datetime.combine(date,dt.time(hour,minute),dt.timezone.utc)
    check(target.astimezone(PT).date() == date, "WRONG_SCHEDULE_DAY")
    return target


def split(rows):
    """Classify each physical observation once, regardless of the number of consumers."""
    groups, reasons = Counter(), Counter()
    starts, times, leads = [], [], []
    for row in rows:
        if row["time_vs_start"] == "UNVERIFIED":
            groups["CLOCK_UNVERIFIED"] += 1
            continue
        start, capture = clock(row["start"]), clock(row["captured_at"])
        starts.append(start)
        times.append(capture)
        leads.append((start-capture).total_seconds())
        if capture >= start:
            check(row["time_vs_start"] == "AT_OR_AFTER_START" and
                  row["disposition"] != "COMPARED" and row.get("native_disposition") != "COMPARED",
                  "LATE_COMPARISON")
            groups["AT_OR_AFTER_START"] += 1
        else:
            check(row["time_vs_start"] == "BEFORE_START", "PRICE_CLOCK_DRIFT")
            groups["BEFORE_START"] += 1
        reasons[row["reason_code"]] += 1
    return dict(records=len(rows), at_or_after_start=groups["AT_OR_AFTER_START"],
                before_start=groups["BEFORE_START"], clock_unverified=groups["CLOCK_UNVERIFIED"],
                first_price_utc=min(times).isoformat() if times else None,
                last_price_utc=max(times).isoformat() if times else None,
                earliest_priced_start_utc=min(starts).isoformat() if starts else None,
                latest_priced_start_utc=max(starts).isoformat() if starts else None,
                minimum_lead_seconds=min(leads,default=None),maximum_lead_seconds=max(leads,default=None),
                by_kind=dict(Counter(x["kind"] for x in rows)),by_reason=dict(reasons))


def native_routes(row, imported):
    """Validate every accepted route using its own cutoff, even on a shared quote."""
    direct = row.get("native_route") == "DIRECT_NATIVE" and row.get("native_disposition") == "COMPARED"
    pair = row["event_id"] in imported and row["disposition"] == "COMPARED"
    for used, name in ((pair,"cutoff"), (direct,"native_cutoff")):
        if used:
            check(clock(row["captured_at"]) <= clock(row[name]) < clock(row["start"]), "NATIVE_PRICE_CLOCK")
    return direct, pair


def write_timing(day,root,audit,started):
    ledger = sw.read(root/"source-absence-ledger.json")
    check(ledger["date_pt"] == audit["date_pt"] == day and all(ledger[k]==audit[k] for k in
          ("run_id","run_attempt","code_sha","trigger")), "TIMING_RUN")
    for file,digest in ledger["evidence_sha256"].items():
        check(sw.scanner.digest(root/file)==digest, "TIMING_BINDING")
    with (root/"source-price-ledger.csv").open(newline="") as f:
        rows=list(csv.DictReader(f))
    check(len(rows)==ledger["rollup"]["complete_records"]["count"], "TIMING_CENSUS")
    nominal = planned(day,audit["trigger"],os.getenv("DAILY_TRIGGER_CRON"))
    beginning = clock(started) if started else None
    if beginning:
        check(beginning <= clock(ledger["built"]), "INVALID_PASS_CLOCK")
    early = root/"early-native-comparisons.json"
    previous = sw.read(early) if early.exists() else {}
    leagues = {}
    for code,data in audit["leagues"].items():
        observations = [x for x in rows if x["league"]==code]
        dashboard = [e for e in data["events"] if e["layer"]=="dashboard"]
        native = [e for e in data["events"] if e["layer"]=="native" and e["trusted"]]
        first = min((clock(e["start"]) for e in dashboard),default=None)
        imported = {e["event_id"] for e in dashboard if e["use"]=="NATIVE_PAIRS" and e["trusted"]}
        routes = [native_routes(x,imported) for x in observations]
        comparisons = [x for x,used in zip(observations,routes) if any(used)]
        prior = previous.get("leagues",{}).get(code,{})
        leagues[code]=dict(**split(observations),stage=data["stage"]["status"],
            dashboard_prestart_count=len(dashboard), native_verified=len(native),
            dashboard_compared=ledger["leagues"][code]["compared"]["count"],
            native_price_rows_this_pass=len(comparisons),
            direct_native_this_pass=sum(d for d,p in routes), pair_imports_this_pass=sum(p for d,p in routes),
            both_routes_this_pass=sum(d and p for d,p in routes),
            native_price_rows_from_initial=prior.get("compared"), direct_native_from_initial=prior.get("direct_native"),
            pair_imports_from_initial=prior.get("pair_imports"), both_routes_from_initial=prior.get("both_routes"),
            first_remaining_start_utc=first.isoformat() if first else None,
            first_remaining_lead_seconds=(first-beginning).total_seconds() if first and beginning else None,
            native_timestamp_coverage=dict(denominator=len(comparisons),
                capture=sum(x["retrieval_time_verified"]=="True" for x in comparisons),
                publication=sum(x["publication_time_verified"]=="True" for x in comparisons)))
    check(sum(x["records"] for x in leagues.values())==len(rows),"TIMING_LEAGUE")
    output = dict(schema="research.pregame_timing.v1",date_pt=day,trigger=audit["trigger"],
        run_id=audit["run_id"],attempt=audit["run_attempt"],code_sha=audit["code_sha"],
        scheduled_trigger=os.getenv("DAILY_TRIGGER_CRON") if nominal else None,
        nominal_schedule_utc=nominal.isoformat() if nominal else None,pass_started_utc=started,
        pass_start_offset_seconds=(beginning-nominal).total_seconds() if nominal and beginning else None,
        ledger_sha256=sw.scanner.digest(root/"source-absence-ledger.json"),
        previous_prices_status=previous.get("status"),price_clocks=split(rows),leagues=leagues,
        timing_rule="observed <= matching forecast cutoff < start and forecast written before start",
        purpose="Separate observations. Never add initial and refresh counts as independent cases.",
        market_input=False, action_authority=False,publication_eligible=False)
    sw.write(root/"pregame-timing.json",output)
    return output
