"""Replay retained public pages into a comparison feed. No HTTP or model inputs.

A row is a pre-start observation. A page clock cannot authenticate a book's
last update, a fill, a decision price or a close. Nothing here enrolls evidence.
"""
import argparse
from collections import Counter, defaultdict
import csv
import datetime as dt
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
import re

from scripts import slate_sources, source_market_review, source_workflow as sw
from scripts.source_early_markets import _identity

MARKETS = ("ML", "ATS", "TOTAL")
IDENTITY = ("league", "id", "start", "home", "away", "hid", "aid", "neutral")
CLOCK = sw.schedules.clock
PROXY = "PRESTART_OBSERVATION_ONLY"


def _schedule(root, card):
    """Recover the saved pregame census even if no forecast was produced."""
    day = dt.date.fromisoformat(card["day"])
    meta = sw.read(root / "sources.json")
    expected = {(league, (day + dt.timedelta(days=i)).strftime("%Y%m%d"))
                for league in slate_sources.SLUGS for i in (0, 1)}
    if meta["day"] != card["day"] or meta["errors"]:
        raise ValueError("SCHEDULE_SCOPE")
    seen = {}
    complete = True
    for source in meta["sources"]:
        key = source["league"], source["date"]
        if key not in expected:
            raise ValueError("UNKNOWN_SCHEDULE")
        expected.remove(key)
        if source["status"] == "failed":
            complete = False
            continue
        if (source["status"] not in ("ok", "limit_reached")
                or source["file"] != "raw/%s_%s.json.gz" % key
                or CLOCK(source["captured"]) > CLOCK(card["built"])):
            raise ValueError("SCHEDULE_CAPTURE")
        raw = gzip.decompress((root / source["file"]).read_bytes())
        if sha256(raw).hexdigest() != source["sha256_raw"]:
            raise ValueError("SCHEDULE_DIGEST")
        events = json.loads(raw)["events"]
        if len(events) != source["n"]:
            raise ValueError("SCHEDULE_SIZE")
        complete &= source["status"] == "ok" and len(events) < 500
        for event in events:
            g = slate_sources.extract(event, source, day)
            if g and "excluded" not in g:
                old = seen.setdefault(g["id"], g)
                if any(old[k] != g[k] for k in IDENTITY):
                    raise ValueError("DUPLICATE_EVENT")
    games = sorted(seen.values(), key=lambda g: (g["start"], g["league"], g["id"]))
    if (expected or games != sw.read(root / "slate.json") or len(games) != len(card["games"])
            or any(a[k] != b[k] for a, b in zip(games, card["games"]) for k in IDENTITY)):
        raise ValueError("SLATE_BINDING")
    return seen, bool(complete and meta["complete_sources"] is True)


def _pass(root, card, after=None):
    games, complete = _schedule(root, card)
    observations, excluded = [], Counter()
    digests = {p: sw.scanner.digest(root / p) for p in ("card.json", "sources.json", "slate.json")}
    for sample in sw.board_dates(card["day"], games.values()):
        folder = root / ("book-scan-" + sample)
        sw.verify_boards(sample, folder)
        digests[folder.name + "/scan.json"] = sw.scanner.digest(folder / "scan.json")
        population = [g for g in games.values()
                      if CLOCK(g["start"]).astimezone(sw.schedules.ET).date().isoformat() == sample]
        inputs = list(sw.inputs_for_review(population, root, {}, {}))
        report = source_market_review.review(folder, inputs, observation_only=True)
        for row in report["rows"]:
            if (row["kind"] != "PRESTART_RETRIEVAL_ONLY" or row["period"] != "FG" or
                    row.get("reason") != "OBSERVATION_ONLY" or row["conflict"] is not False or
                    row["timing"] != "NO_CUTOFF" or not row["provider_event_id"]):
                reason = row.get("reason")
                excluded[reason if reason and reason != "OBSERVATION_ONLY" else "OTHER_VINTAGE_OR_ID"] += 1
                continue
            when = CLOCK(row["captured_at"])
            if when > CLOCK(card["built"]) or (after is not None and when <= after):
                raise ValueError("PASS_CLOCK")
            observations.append(row)
    return games, observations, dict(built=card["built"], schedule_complete=complete,
                                     digests=digests, excluded_matched_rows=dict(excluded))


def _book(rows):
    """Syndicated copies count once. Different reporting times can explain conflicts."""
    if not rows:
        return "MISSING", {}
    by_source = {(r["provider"], r["provider_event_id"]): r for r in rows}
    if len({r["provider"] for r in rows}) != len(rows):
        return "AMBIGUOUS_SOURCE", {}
    if len({(r["line"], tuple(sorted(r["american"].items()))) for r in rows}) != 1:
        return "DISAGREEMENT", {}
    return PROXY, by_source


def _pair(before, after):
    states, sources = zip(_book(before), _book(after))
    record = dict(initial=states[0], refresh=states[1], delta_pp=None, common_publishers=[])
    if PROXY != states[0] or PROXY != states[1]:
        return dict(record, status="HELD")
    common = sources[0].keys() & sources[1].keys()
    if not common:
        return dict(record, status="SOURCE_CHANGED")
    record["common_publishers"] = sorted(k[0] for k in common)
    a, b = (s[min(common)] for s in sources)
    if CLOCK(a["captured_at"]) >= CLOCK(b["captured_at"]):
        raise ValueError("PASS_ORDER")
    if a["line"] != b["line"]:
        return dict(record, status="LINE_CHANGED")
    # Side names are contract labels. Never compare an Under with an Over.
    delta = {k: 100 * (b["no_vig"][k] - v) for k, v in a["no_vig"].items()}
    return dict(record, status="SAME_LINE", delta_pp=delta, changed=a["american"] != b["american"])


def build(initial, refresh):
    cards = [sw.read(path / "card.json") for path in (initial, refresh)]
    first, last = cards
    _identity(first, last, last["day"])
    if (not re.fullmatch("[0-9a-f]{40}", last["revision"])
            or not all(re.fullmatch("[1-9][0-9]*", str(last[k])) for k in ("run", "run_attempt"))
            or CLOCK(first["built"]) >= CLOCK(last["built"])):
        raise ValueError("RUN_BINDING")
    old, left, before = _pass(initial, first)
    new, right, after = _pass(refresh, last, CLOCK(first["built"]))
    for eid in old.keys() & new.keys():
        if any(old[eid][k] != new[eid][k] for k in IDENTITY):
            raise ValueError("EVENT_CHANGED")
    groups = defaultdict(lambda: defaultdict(lambda: [[], []]))
    for i, rows in enumerate((left, right)):
        for r in rows:
            groups[r["event_id"], r["market"]][r["operator"]][i].append(r)
    coverage, books = [], []
    for eid, g in sorted({**old, **new}.items()):
        league = "CFB" if g["league"] in ("FBS", "FCS") else g["league"]
        for market in MARKETS:
            subset = []
            for operator, passes in sorted(groups[eid, market].items()):
                pair = _pair(*passes)
                subset.append(dict(event_id=eid, league=league, away=g["away"], home=g["home"],
                                   start=g["start"], market=market, operator=operator,
                                   observations=dict(initial=passes[0], refresh=passes[1]), **pair))
            books.extend(subset)
            same_line = sum(b["status"] == "SAME_LINE" for b in subset)
            status = "COMPARABLE" if same_line else ("HELD" if subset else "NO_MATCHED_PRICE")
            coverage.append(dict(league=league, event_id=eid, away=g["away"], home=g["home"],
                start=g["start"], market=market, status=status, on_initial=eid in old, on_refresh=eid in new,
                initial_books=sum(b["initial"] == PROXY for b in subset),
                refresh_books=sum(b["refresh"] == PROXY for b in subset),
                disputed_books=sum("DISAGREEMENT" in (b["initial"], b["refresh"]) for b in subset),
                same_line_books=same_line,
                line_changes=sum(b["status"] == "LINE_CHANGED" for b in subset),
                price_changes=sum(b.get("changed", False) for b in subset)))
    by_event = Counter(c["event_id"] for c in coverage if c["same_line_books"])
    summary = {k: last[k] for k in ("day", "run", "revision", "run_attempt", "trigger")}
    summary.update(schema="keyfree.quotes.v1", data_class=PROXY, initial=before, refresh=after,
        events=len(set(old) | set(new)), cells=len(coverage),
        paired_cells=sum(c["same_line_books"] > 0 for c in coverage),
        full_events=sum(n == len(MARKETS) for n in by_event.values()),
        observations=[len(left), len(right)], operators=sorted({b["operator"] for b in books}),
        publishers=sorted({r["provider"] for r in left + right}),
        book_markets=dict(Counter(b["status"] for b in books)),
        disputed_book_markets=sum(c["disputed_books"] for c in coverage),
        changed_same_line=sum(c["price_changes"] for c in coverage),
        source_timestamps=sum(r["price_time"] is not None for r in left + right),
        authority=False, forecast_input=False, qualified=0, close_verified=False, clv=None,
        disposition="RED/HOLD", selection="NO_PICK", action="ACTION_OFF", units=0, market_overlay=False)
    return summary, coverage, books


def _prices(books):
    """One line per observed side per comparable book. No cherry-picking."""
    for book in books:
        if book["status"] not in {"SAME_LINE", "LINE_CHANGED"}:
            continue
        publisher = book["common_publishers"][0]  # fixed order, never the best price
        a, b = (next(r for r in book["observations"][stage] if r["provider"] == publisher)
                for stage in ("initial", "refresh"))
        for side in sorted(a["american"]):
            row = {k: book[k] for k in ("league", "event_id", "away", "home", "start", "market", "operator", "status")}
            row.update(side=side, publisher=publisher, provider_event_id=a["provider_event_id"],
                       delta_pp=(book["delta_pp"] or {}).get(side), data_class=PROXY)
            for stage, obs in (("initial", a), ("refresh", b)):
                line = obs["line"]
                if obs["market"] == "ATS" and side == "away":
                    line = -line
                for k, v in dict(line=line, american=obs["american"][side], no_vig=obs["no_vig"][side],
                                 captured_at=obs["captured_at"], price_time=obs["price_time"],
                                 source_sha256=obs["source_sha256"]).items():
                    row[stage + "_" + k] = v
            yield row


def _csv(rows):
    stream = io.StringIO(newline="")
    if rows:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    return stream.getvalue().encode()


def export(initial, refresh, output, *, verify=False):
    summary, coverage, books = build(initial, refresh)
    files = {"coverage.csv": _csv(coverage), "prices.csv": _csv(list(_prices(books))),
             "observations.json": json.dumps(books, sort_keys=True, allow_nan=False).encode()}
    summary["files"] = {k: sha256(v).hexdigest() for k, v in files.items()}
    files["summary.json"] = json.dumps(summary, sort_keys=True, indent=2, allow_nan=False).encode()
    if verify:
        if any((output / name).read_bytes() != data for name, data in files.items()):
            raise ValueError("KEYFREE_REPLAY_MISMATCH")
    else:
        output.mkdir(parents=True, exist_ok=False)
        # Only publish a summary once the full payload is on disk.
        for name, data in files.items():
            with (output / name).open("xb") as f:
                f.write(data)
    return summary


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--initial", type=Path, required=True)
    cli.add_argument("--refresh", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--verify", action="store_true")
    print(json.dumps(export(**vars(cli.parse_args())), indent=2))
