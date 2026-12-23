"""Reconcile scheduled source comparisons across two retained passes, without a forecast."""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import csv
import json
from scripts import source_run_audit as audit, source_early_markets as early, source_workflow as sw
from scripts.slate_native import check, clock

IDENTITY = ("date_pt", "run_id", "run_attempt", "code_sha", "trigger")
OFFER = ("league", "event", "operator", "market", "period", "kind", "provider")
NATIVE = ("NATIVE_PAIRS", "DIRECT_NATIVE")


def observations(doc, reports, origin, earlier=None):
    """Follow the verified row indices and link each price to its output and clock."""
    for league, block in doc["leagues"].items():
        events = list(block["events"])
        if earlier:
            events += [e for e in earlier["elapsed_pairs"] if e["league"] == league]
        indexed = {(e["layer"], e["event_id"]): e for e in events if e["trusted"]}
        found = 0
        for layer, samples in reports.items():
            for day, review in samples.items():
                for index, row in enumerate(review["rows"]):
                    if row["league"] != league:
                        continue
                    event = indexed.get((layer, row["event_id"]))
                    if not event:
                        continue
                    if earlier:
                        if (layer != "native" and event["use"] != "NATIVE_PAIRS" or
                                row["status"] != "DIAGNOSTIC" or row["conflict"] is not False or
                                row["period"] != "FG" or row["timing"] != "CAPTURED_BY_CUTOFF"):
                            continue
                    elif event["board_date_et"] != day or index not in event["compared_rows"]:
                        continue
                    check(all(row[k] == event[k] for k in ("model_id", "forecast_sha256", "cutoff"))
                          and row["status"] == "DIAGNOSTIC" and row["conflict"] is False
                          and row["period"] == "FG" and row["market"] in ("ML", "ATS", "TOTAL")
                          and row["source_sha256"] and row["timing"] == "CAPTURED_BY_CUTOFF"
                          and clock(row["captured_at"]) <= clock(row["cutoff"]) < clock(event["start"]),
                          "OFFER_REPLAY")
                    route = ("DIRECT_NATIVE" if layer == "native" else
                             "NATIVE_PAIRS" if event["use"] == "NATIVE_PAIRS" else "RESEARCH")
                    found += 1
                    yield dict(origin=origin, route=route, layer=layer, board=day, index=index,
                               event=event.get("native_event_id", row["event_id"]).removeprefix(league+":"),
                               method=row.get("method"), model=row.get("model"), push=row.get("push"),
                               context_sha256=row.get("context_sha256"), provider_event_id=row.get("provider_event_id"),
                               native_law_sha256=row.get("native_law_sha256"),
                               native_witness_sha256=row.get("native_witness_sha256"),
                               input_snapshot_hash=row.get("input_snapshot_hash"),
                               **{k: row[k] for k in ("league", "provider", "operator", "kind", "period",
                                  "market", "american", "line", "source_sha256", "captured_at", "cutoff",
                                  "forecast_sha256", "model_id", "event_id")})
        expected = earlier["leagues"][league] if earlier else block["markets"]
        check(found == expected.get("evaluations", expected["compared"]), "OFFER_COUNT")


def key(row):
    return tuple(row[k] for k in OFFER)


def terms(row):
    return (row["line"], tuple(sorted(row["american"].items())))


def summarize(rows):
    # One publisher offer, no matter how many times a price or model changed.
    passes, routes = defaultdict(set), defaultdict(set)
    prices, publishers = defaultdict(set), defaultdict(set)
    for row in rows:
        k = key(row)
        passes["refresh" if row["origin"]=="refresh" else "initial"].add(k)
        routes[row["route"]].add(k)
        prices[k].add(terms(row))
        publishers[k[:-1], row["provider"]].add(terms(row))
    first, second = passes["initial"], passes["refresh"]
    union = first | second
    native = routes["NATIVE_PAIRS"] | routes["DIRECT_NATIVE"]
    by_book = Counter((r[-1], r[2], r[3], r[5]) for r in union)
    operators = defaultdict(dict)
    for (k, publisher), variants in publishers.items():
        operators[k][publisher] = variants
    differences = [dict(zip(OFFER[:-1], k)) for k, feeds in sorted(operators.items())
                   if len(feeds) > 1 and len(set.union(*feeds.values())) > 1]
    return dict(initial_only=len(first-second), refresh_only=len(second-first),
                both=len(first & second), unique_offers=len(union), unique_operator_keys=len(operators),
                research_only=len(union-native), native_union=len(native),
                native_pair_imports=len(routes["NATIVE_PAIRS"]), direct_native=len(routes["DIRECT_NATIVE"]),
                research_also_native=len(routes["RESEARCH"] & native),
                direct_also_imported=len(routes["NATIVE_PAIRS"] & routes["DIRECT_NATIVE"]),
                direct_only=len(routes["DIRECT_NATIVE"]-routes["NATIVE_PAIRS"]),
                direct_by_market=dict(Counter(k[3] for k in routes["DIRECT_NATIVE"])),
                repriced_offers=sum(len(v)>1 for v in prices.values()),
                differing_terms_across_publishers=differences,
                by_market=dict(Counter(k[3] for k in union)),
                by_book=[dict(provider=p, operator=o, market=m, kind=t, offers=n)
                         for (p,o,m,t), n in sorted(by_book.items())])


def normalize_events(rows):
    seen = {}
    for row in rows:
        if row["route"] == "RESEARCH" or not row["provider_event_id"]:
            continue
        k = row["league"],row["provider"],row["provider_event_id"]
        check(seen.setdefault(k,row["event"]) == row["event"], "NATIVE_EVENT_CONFLICT")
    for row in rows:
        k = row["league"],row["provider"],row["provider_event_id"]
        if row["route"] == "RESEARCH" and k in seen:
            row["event"] = seen[k]


def direct_diagnostic(league, group, linked, refresh):
    stage = group["stage"]
    verified = linked["stages"].get(league.lower(), {})
    diagnostic = dict(stage_status=stage["status"], reason=stage.get("reason"),
                      verified_heads=verified.get("verified"), stage_hold=verified.get("held"),
                      rejected=verified.get("rejected",{}), source_trace=stage.get("trace"))
    for label, reports in (("initial",linked["reports"]), ("refresh",refresh)):
        counts = Counter()
        for report in reports.get("native",{}).values():
            for row in report["rows"]:
                if row["league"] != league:
                    continue
                reason = ("CONFLICT" if row["conflict"] else row.get("reason","HOLD")
                          if row["status"] != "DIAGNOSTIC" else row["timing"])
                counts[reason] += 1
        diagnostic[label+"_matched_rows"] = dict(counts)
    return diagnostic


def packet(day, folder, stages):
    doc = sw.read(folder/"source-run-audit.json")
    check(doc == audit.build(day,folder,stages), "AUDIT_REPLAY")
    ledger = sw.read(folder/"source-absence-ledger.json")
    check(all(doc[k] == ledger[k] for k in IDENTITY), "LEDGER_SCOPE")
    for name in ("source-price-ledger.csv","source-absence-ledger.csv","source-run-audit.json"):
        check(sw.scanner.digest(folder/name) == ledger["evidence_sha256"][name], "LEDGER_HASH")
    with (folder/"source-price-ledger.csv").open(newline="") as f:
        prices = list(csv.DictReader(f))
    check(len(prices) == ledger["rollup"]["complete_records"]["count"] and
          all(p["date_pt"] == day and p["league"] in audit.LEAGUES and p["disposition"]
              and p["reason_code"] for p in prices), "LEDGER_CENSUS")
    reports = dict(dashboard=sw.read(folder/"book-comparisons.json"))
    if stages:
        reports["native"] = sw.read(folder/"native-book-comparisons.json")["reports"]
    counts = {}
    for league in audit.LEAGUES:
        batch = [p for p in prices if p["league"] == league]
        counts[league] = dict(collected=len(batch), matched=sum(p["record_state"]=="MATCHED_COMPLETE" for p in batch),
            retrieved=sum(p["retrieval_time_verified"]=="True" for p in batch),
            published=sum(p["publication_time_verified"]=="True" for p in batch),
            by_disposition=dict(Counter(p["disposition"] for p in batch)),
            by_publisher=dict(Counter(p["source"] for p in batch)))
    return doc,reports,counts


def build(day, initial, refresh, stages):
    one, before, c1 = packet(day,initial,None)
    two, after, c2 = packet(day,refresh,stages)
    check(all(one[k] == two[k] and one[k] for k in IDENTITY), "ATTEMPT_MISMATCH")
    linked = sw.read(refresh/"early-native-comparisons.json")
    check(linked["status"] == "REPLAYED" and
          linked == early.build(day,refresh,initial,stages,two), "EARLY_REPLAY")
    rows = list(observations(one,before,"initial"))
    rows.extend(observations(two,after,"refresh"))
    rows.extend(observations(two,linked["reports"],"initial_to_native",linked))
    # ESPN slate IDs and native IDs can differ (especially for NFL). Link through the
    # same verified quote on the same page, then carry that linkage to the other pass.
    normalize_events(rows)
    leagues = {}
    for league in audit.LEAGUES:
        group = two["leagues"][league]
        leagues[league] = dict(initial=c1[league], refresh=c2[league], source_use=group["source_use"],
                               stage=group["stage"]["status"],
                               direct_diagnostic=direct_diagnostic(league,group,linked,after),
                               **summarize([r for r in rows if r["league"]==league]))
    files = ("source-run-audit.json","source-absence-ledger.json","pregame-timing.json")
    digests = {label+"/"+f:sw.scanner.digest(folder/f)
               for label,folder in (("initial",initial),("refresh",refresh)) for f in files}
    digests["refresh/early-native-comparisons.json"]=sw.scanner.digest(refresh/"early-native-comparisons.json")
    return dict(schema="research.two_pass_offers.v1", **{k:two[k] for k in IDENTITY},
                leagues=leagues, evidence_sha256=digests, offers=summarize(rows), rows=rows,
                deduplication=list(OFFER), action_authority=False, market_input=False,
                publication_eligible=False, close_verified=False,
                note="Rows trace each use. Count unique_offers once. Different retrievals can disagree. "
                     "No consensus or opening or closing clock is inferred.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day")
    parser.add_argument("initial",type=Path)
    parser.add_argument("refresh",type=Path)
    parser.add_argument("stages",type=Path)
    args = parser.parse_args()
    output=build(args.day,args.initial,args.refresh,args.stages)
    sw.write(args.refresh/"two-pass-readback.json",output)
    print(json.dumps({k:v["unique_offers"] for k,v in output["leagues"].items()},sort_keys=True))
