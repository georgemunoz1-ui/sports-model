"""Replay the December 4 frozen score laws at two public archives' last recorded book prices."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import re
from statistics import median
from urllib.parse import urlsplit
from xml.etree import ElementTree
from zoneinfo import ZoneInfo
import numpy as np

from score_dec04_draftkings import HERE, LAW, PRIOR, compare as draftkings_replay
from score_dec04_draftkings import instant, pair_index, pair_quote, score_stage, summary
from scripts.ats_holdout_diagnostics import bootstrap_interval, confidence_bins, plot, slope_profile
from scripts.capture_cbb_closing_benchmark import BOOKS, american, line

EASTERN = ZoneInfo("America/New_York")
SOURCES = {"betsharp": "betsharp.com", "linesmart": "linesmart.app"}
ARCHIVE = HERE / "dec04_public_book_tables.json.gz"
MARKET_KEY = "published_books_no_vig"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def one(pattern, text):
    matches = re.findall(pattern, text, re.DOTALL)
    if len(matches) != 1:
        raise ValueError(f"Expected one matching source field, found {len(matches)} for {pattern}")
    return matches[0]


def extract(raw, receipt):
    """Retain the quoted game table and identifying source fields without the rest of the page."""
    page = raw.decode("utf-8")
    source = receipt["source"]
    ld = [json.loads(s) for s in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)]
    if source == "betsharp":
        [event] = [e for data in ld for e in data.get("@graph", []) if e.get("@type") == "SportsEvent"]
        away, home = (event[k]["name"] for k in ("awayTeam", "homeTeam"))
        start = event["startDate"]
        if not re.search(r'<span class="badge">Final(?:/[^<]+)?</span>', page):
            raise ValueError("Expected a final game page")
        et_clock = one(r'<h2>Closing lines</h2>\s*<span class="small dim">Updated ([^<]+)</span>', page)
        table = one(r'id="period-game">\s*<div class="panel tbl-wrap">\s*(<table class="odds">.*?</table>)', page)
    else:
        [event] = [d for d in ld if d.get("@type") == "ItemPage"]
        away, home = [t["name"] for t in event["about"]]
        start = event["temporalCoverage"].split("/")[0]
        if "Closing lines = the last lines we recorded before the start." not in page:
            raise ValueError("Unconfirmed source close definition")
        section = one(r'(<section\b[^>]*id="odds-s"[^>]*>.*?</section>)', page)
        if not re.search(r'<h2[^>]*>Closing lines</h2>', section):
            raise ValueError("Expected the final closing section")
        et_clock = None  # Each book column identifies its own date and Eastern time.
        table = one(r'(<table class="books pv-books">.*?</table>)', section)
    if receipt["url"] != event["url"] or urlsplit(event["url"]).netloc != SOURCES[source]:
        raise ValueError("Publisher or canonical event URL mismatch")
    return {**{k: receipt[k] for k in ("source", "event_id", "url", "retrieved_utc", "response_sha256")},
            "home": home, "away": away, "start": start, "board_updated_et": et_clock,
            "table_html": table, "table_sha256": digest(table.encode())}


def pack_from_capture(folder, output):
    records = []
    for receipt in json.loads((folder / "manifest.json").read_bytes()):
        if receipt.get("http_status") != 200 or urlsplit(receipt["url"]).scheme != "https":
            raise ValueError("Missing publisher response")
        raw = (folder / Path(receipt["filename"]).name).read_bytes()
        if digest(raw) != receipt["response_sha256"]:
            raise ValueError("Raw response hash mismatch")
        records.append(extract(raw, receipt))
    with output.open("xb") as handle:
        handle.write(gzip.compress(json.dumps(records, sort_keys=True, separators=(",", ":")).encode(), mtime=0))


def clock(text, tip, source):
    """Both sources label Eastern time. Only BetSharp gives its board time without a date."""
    local = tip.astimezone(EASTERN)
    if source == "betsharp":
        text = local.strftime("%a, %b %d") + " · " + text
    else:
        text = text.removeprefix("as of ")
    naive = datetime.strptime(str(local.year) + " " + text, "%Y %a, %b %d · %I:%M %p ET")
    result = naive.replace(tzinfo=EASTERN)
    if result.date() != local.date() or result.strftime("%a") != text[:3] or result >= local:
        raise ValueError("Market update outside the game's pretip Eastern date")
    return result.astimezone(timezone.utc)


def numeric_pair(text, label):
    if text in {"–", "—", "-", "N/A", ""}:
        return None
    tokens = text.replace("−", "-").split()
    if tokens[:1] in (["O"], ["U"]):
        if label != {"O": "over", "U": "under"}[tokens[0]]:
            raise ValueError("Total side mismatch")
        tokens = tokens[1:]
    if len(tokens) != 2:
        raise ValueError(f"Unrecognized closing price {text!r}")
    point, price = tokens
    return (0.0 if point in ("PK", "PK.", "Pick") else line(point), american(price))


def read_book_table(rec, teams, tip):
    source = rec["source"]
    if digest(rec["table_html"].encode()) != rec["table_sha256"]:
        raise ValueError("Closing table hash mismatch")
    if (instant(rec["start"]) != tip or instant(rec["retrieved_utc"]) <= tip
            or any(rec[s] != teams[s]["displayName"] for s in ("away", "home"))):
        raise ValueError("Source event, clock or team orientation mismatch")
    root = ElementTree.fromstring(rec["table_html"])
    headers = root.findall("./thead/tr/th")
    if source == "betsharp":
        cols = {i: h.find(".//*[@data-b]").get("data-b") for i, h in enumerate(headers) if i >= 2}
        clocks = {b: clock(rec["board_updated_et"], tip, source) for b in cols.values()}
        team_key, over, under = "shortDisplayName", "over total", "under total"
    else:
        cols = {i: h.attrib["data-book"] for i, h in enumerate(headers) if i >= 1}
        clocks = {b: clock(headers[i].findtext("span[@class='src']"), tip, source) for i, b in cols.items()}
        team_key, over, under = "abbreviation", "over", "under"
    if len(cols) != len(set(cols.values())):
        raise ValueError("Duplicate sportsbook column")
    subjects = {teams[s][team_key].casefold() + " spread": s for s in ("away", "home")}
    subjects.update({over: "over", under: "under"})
    sides = {}
    for row in root.findall("./tbody/tr"):
        cells = row.findall("td")
        name = " ".join(" ".join(cells[0].itertext()).split()).casefold()
        if name not in subjects:
            continue
        side = subjects[name]
        if side in sides or len(cells) != len(headers):
            raise ValueError("Ambiguous market row")
        sides[side] = {}
        for i, book in cols.items():
            if book not in BOOKS:
                continue
            c = cells[i]
            if source == "linesmart" and c.get("data-book") != book:
                raise ValueError("Book header and price disagree")
            price = numeric_pair(" ".join(c.itertext()).strip(), side)
            if price is not None:
                sides[side][book] = price
    if set(sides) != {"away", "home", "over", "under"}:
        raise ValueError("Missing spread or total row")
    return sides, clocks


def select_pair(product, sides, clocks):
    first, second = ("home", "away") if product == "margin" else ("over", "under")
    grouped = defaultdict(list)
    for book in sorted(sides[first].keys() & sides[second].keys()):
        (a, p), (b, q) = sides[first][book], sides[second][book]
        if (product == "margin" and a != -b) or (product == "total" and a != b):
            continue
        paired = pair_quote(product, (a, b), (p, q))
        grouped[a].append(dict(book=book, recorded_utc=clocks[book].isoformat(), **paired))
    if not grouped:
        return None
    point, books = min(grouped.items(), key=lambda item: (-len(item[1]), item[0]))
    if len(books) < 2:
        return None
    return dict(line=point, books=books, no_vig_decisive=median(b["no_vig_decisive"] for b in books))


def book_prices(row):
    return {(v["book"], v["line"], v["side_odds"], v["opposite_odds"]): v for v in row["close"]["books"]}


def matched_diagnostics(rows, product):
    decisive = [r["close"] for r in rows if r["close"]["side_outcome"] != "push"]
    y = np.array([r["side_outcome"] == "win" for r in decisive], dtype=int)
    def probabilities(arm):
        return np.array([r["conditional_on_decisive"][arm] for r in decisive])

    model = probabilities("challenger" if product == "margin" else "raw")
    out = {"n_decisive": len(y), "game_date_ci": None, "model_minus_benchmark": {},
           "uncertainty": "One Pacific slate. Paired percentile bootstrap treats games as independent."}
    for arm in ("coin", MARKET_KEY):
        delta = (model - y) ** 2 - (probabilities(arm) - y) ** 2
        out["model_minus_benchmark"][arm] = {
            "mean_brier_difference": float(delta.mean()) if len(delta) else None,
            "iid_game_95": bootstrap_interval(delta, range(len(delta))),
        }
    if product == "margin":
        out.update(sport="cbb", pacific_game_dates=["2026-12-04"], arms={})
        for arm in ("raw", "challenger"):
            p = probabilities(arm)
            bins, ties = confidence_bins(p, y)
            out["arms"][arm] = {"preferred_side_bins": bins, "direction_ties": ties,
                                 "home_calibration": slope_profile(p, y)}
    return out


def compare(archive):
    proof = json.loads((PRIOR / "cbb_evidence.json").read_bytes())
    frozen = (PRIOR / "cbb_replay_inputs.json.gz").read_bytes()
    if digest(frozen) != proof["derived_input_sha256"]:
        raise ValueError("Original forecast bundle mismatch")
    native = json.loads(gzip.decompress(frozen))
    laws = {m: pair_index(native[m + "_evaluation"]) for m in ("margin", "total")}
    ids = set(laws["margin"])
    if ids != set(laws["total"]):
        raise ValueError("Unequal historical forecast populations")
    board_bytes = gzip.decompress((HERE / "dec04_pregame_espn_scoreboard.json.gz").read_bytes())
    ats = pair_index(native["ats_input"]["rows"])
    if any(ats[eid]["line_source_sha256"] != digest(board_bytes) for eid in ids):
        raise ValueError("Original pregame team identity receipt mismatch")
    teams = {"CBB:" + e["id"]: {c["homeAway"]: c["team"] for c in e["competitions"][0]["competitors"]}
             for e in json.loads(board_bytes)["events"]}
    packed = archive.read_bytes()
    records = json.loads(gzip.decompress(packed))
    result = {"schema": "sports.cbb_public_book_comparison.v1",
              "status": "RETROSPECTIVE_PUBLIC_LAST_OBSERVATION", "official_units": 0, "n_target_games": len(ids),
              "operator_close_verified": False, "action_authority": False, "test_date": "2026-12-04",
              "final_status": "FINAL_PUBLIC_DIAGNOSTIC", "book_allowlist": list(BOOKS),
              "settlement_scope": "Full-game markets, assumed to include overtime. Operator ticket terms unavailable.",
              "clocks": {"betsharp": "Board-wide update, Eastern time on the game date",
                         "linesmart": "Last recorded prestart update for the named book column, Eastern time"},
              "inputs_sha256": {"public_tables": digest(packed), "native_forecasts": digest(frozen)},
              "publishers": {}}
    if len(records) != len(SOURCES) * len(ids):
        raise ValueError("Incomplete public capture inventory")
    for source in SOURCES:
        by_event = pair_index([r for r in records if r["source"] == source])
        if set(by_event) != ids:
            raise ValueError("Public source event population mismatch")
        products = {}
        for product in laws:
            rows, excluded = [], []
            for eid, rec in sorted(by_event.items()):
                game = laws[product][eid]
                tip = instant(game["start_time_utc"])
                if (game["settlement"] != LAW or game["market_input"] is not False
                        or instant(game["forecast_at_utc"]) >= tip or game["raw_final_status"] != result["final_status"]):
                    raise ValueError("Invalid frozen law or outcome scope")
                sides, clocks = read_book_table(rec, teams[eid], tip)
                quote = select_pair(product, sides, clocks)
                if quote is None:
                    excluded.append(eid)
                    continue
                grade = score_stage(game, quote, proof["ats"]["temperature_slope"], benchmark=MARKET_KEY)
                rows.append(dict(event_id=eid, source_url=rec["url"], source_sha256=rec["response_sha256"],
                                 law_sha256=game["forecast_sha256"], start=tip.isoformat(), close=grade))
            products[product] = dict(**summary(rows, "close"), rows=rows, excluded_no_common_line=excluded)
        result["publishers"][source] = products
    comparison = {}
    espn = draftkings_replay()["products"]
    for product in laws:
        a, b = [pair_index(result["publishers"][s][product]["rows"]) for s in SOURCES]
        overlap = sorted(a.keys() & b.keys())
        same_line = [e for e in overlap if a[e]["close"]["line"] == b[e]["close"]["line"]]
        dk_closes = pair_index(espn[product]["rows"])
        corroborated, espn_matched = [], []
        for eid in same_line:
            prices_a, prices_b = book_prices(a[eid]), book_prices(b[eid])
            shared = sorted(prices_a.keys() & prices_b.keys())
            if len(shared) < 2:
                continue
            dk = dk_closes[eid]["close"]
            if ("draftkings", dk["line"], dk["side_odds"], dk["opposite_odds"]) in shared:
                espn_matched.append(eid)
            point = a[eid]["close"]["line"]
            consensus = median(prices_a[key]["no_vig_decisive"] for key in shared)
            quote = dict(line=point, no_vig_decisive=consensus, books=[k[0] for k in shared])
            grade = score_stage(laws[product][eid], quote, proof["ats"]["temperature_slope"], benchmark=MARKET_KEY)
            corroborated.append(dict(event_id=eid, close=grade))
        comparison[product] = dict(matched_both_sources=len(overlap), same_selected_line=len(same_line),
                                   two_books_same_line_and_both_prices=len(corroborated),
                                   matched_espn_published_draftkings_close=len(espn_matched),
                                   espn_draftkings_matched_event_ids=espn_matched,
                                   price_matched_event_ids=[r["event_id"] for r in corroborated],
                                   price_matched_scores=summary(corroborated, "close"),
                                   price_matched_diagnostics=matched_diagnostics(corroborated, product))
    result["cross_publisher"] = comparison
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--pack-from", type=Path, help="Directory with original HTTPS responses and manifest")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--plot", type=Path, help="New PNG for ATS calibration on the price-matched subset")
    args = parser.parse_args()
    if args.output.exists() or (args.plot and args.plot.exists()):
        parser.error("Choose new output paths")
    if args.pack_from:
        pack_from_capture(args.pack_from, args.archive)
    report = compare(args.archive)
    with args.output.open("x") as f:
        json.dump(report, f, indent=2, allow_nan=False)
        f.write("\n")
    if args.plot:
        plot(report["cross_publisher"]["margin"]["price_matched_diagnostics"], args.plot)
