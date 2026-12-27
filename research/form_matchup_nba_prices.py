"""Source-bound NBA DraftKings full-game (OT included) two-way moneylines.

Closing odds data from Odds-API.io (https://odds-api.io/historical-odds-api),
copyright 2026 Outlier AS, licensed under CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/). Adaptation: filter the published
sample to NBA/DraftKings/ML and join only the MATCHED events in the repository's
exact provider-to-ESPN crosswalk. Both original decimal strings are retained. A
scheduled tip and the publisher's closing designation supply no observation clock.

Original ZIP: https://odds-api.io/datasets/odds-api-io-closing-odds-sample-2025-26.zip
Of 963 NBA source events, 865 match the native event bridge. The sample
contains 948 DraftKings two-way NBA moneylines. Exactly 856 intersect the 865
matches, leaving nine matched events without a pair and 92 pairs outside that
population. These counts precede any research-cohort or season filtering.
"""

import argparse
import csv
from decimal import Decimal
from hashlib import sha256
import io
from pathlib import Path
from zipfile import ZipFile

from pipelines.cards import nba_close_point_reference as bridge


CACHE = bridge.ROOT / "data/research/form_matchup/nba_dk_ml.csv"
CACHE_SHA = "d6b6e1d8d7065480e9b1ef16164dcf9d85f2d4c97658ec873e6f20e413bc075a"
SOURCES = {CACHE.relative_to(bridge.ROOT).as_posix(): CACHE_SHA,
           bridge.CACHE.relative_to(bridge.ROOT).as_posix(): bridge.CACHE_SHA}
MEMBERS = {
    "events.csv": "4b3ace44b3808bf1ade80161038af6f8b25bbd5e6b002f2db2a5e04d6fad6e1d",
    "closing_odds.csv": "551a1a6417b197b1e650565827f30185b5f40c13d965f19c19435bcc85948695",
    "DATA_DICTIONARY.md": "1f85eb83b66449e658e0a8a3b538b3882a2653e062f45889b7cf0334016bcf47",
    "LICENSE.txt": "e7e9a649624027e6707a9e670fecafb6fb4782ea2fa83807134ca4854e7b26a7",
}
FIELDS = ("espn_event", "odds_api_event", "home_ml_decimal", "away_ml_decimal")


def _csv(data):
    return csv.DictReader(io.StringIO(data.decode("utf-8")))


def _price(text):
    value = Decimal(text)
    if not value.is_finite() or value <= 1:
        raise ValueError("Invalid full-game decimal price")
    return value


def _extract(events, quotes, crosswalk):
    event_index = {}
    for row in events:
        if row["league"] == "NBA":
            event_id = row["event_id"]
            if event_id in event_index:
                raise ValueError("Duplicate NBA provider event")
            event_index[event_id] = row
    by_provider = {}
    for row in crosswalk:
        provider_id = row["odds_api_event"]
        if provider_id in by_provider:
            raise ValueError("Duplicate provider event in NBA bridge")
        by_provider[provider_id] = row
    if event_index.keys() != by_provider.keys():
        raise ValueError("NBA bridge and published event populations differ")

    seen_quotes, matched_native = set(), set()
    saved = []
    common = ("kickoff_utc", "home_team", "away_team", "home_score", "away_score")
    for q in quotes:
        if (q["league"], q["bookmaker"], q["market"]) != ("NBA", "DraftKings", "ML"):
            continue
        provider_id = q["event_id"]
        if provider_id not in event_index or provider_id in seen_quotes:
            raise ValueError("Duplicate or unknown DraftKings NBA ML event")
        seen_quotes.add(provider_id)
        event = event_index[provider_id]
        if any(q[k] != event[k] for k in common + ("sport", "season", "result", "league_slug")):
            raise ValueError("NBA ML quote identity or score conflicts with publisher event")
        if (q["sport"], q["league_slug"], q["season"]) != ("Basketball", "usa-nba", "2025-26"):
            raise ValueError("Wrong NBA source scope")
        if any(q[k] for k in ("line", "price_draw", "price_over", "price_under")):
            raise ValueError("Unexpected side or line for full-game NBA moneyline")
        for side in ("price_home", "price_away"):
            _price(q[side])
        link = by_provider[provider_id]
        if tuple(event[k] for k in common) != tuple(link[k] for k in ("utc", "home", "away", "final_home", "final_away")):
            raise ValueError("NBA ML quote and native bridge disagree")
        if link["crosswalk"] != "MATCHED":
            continue
        native_id = link["espn_event"]
        if native_id in matched_native or not native_id.startswith("NBA:") or not native_id[4:].isdigit():
            raise ValueError("Duplicate or invalid bound native NBA event")
        matched_native.add(native_id)
        saved.append((native_id, provider_id, q["price_home"], q["price_away"]))
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(FIELDS)
    writer.writerows(sorted(saved))
    return output.getvalue().encode("utf-8")


def rebuild(published_zip):
    with ZipFile(io.BytesIO(bridge._pin(published_zip, bridge.ZIP_SHA))) as archive:
        members = {}
        for name, digest in MEMBERS.items():
            if archive.namelist().count(name) != 1:
                raise ValueError("Missing or duplicate NBA source member: " + name)
            members[name] = archive.read(name)
            if sha256(members[name]).hexdigest() != digest:
                raise ValueError("NBA archive member digest mismatch: " + name)
    return _extract(_csv(members["events.csv"]), _csv(members["closing_odds.csv"]),
                    _csv(bridge._pin(bridge.CACHE, bridge.CACHE_SHA)))


def load_moneylines():
    data = _csv(bridge._pin(CACHE, CACHE_SHA))
    if tuple(data.fieldnames or ()) != FIELDS:
        raise ValueError("NBA ML cache schema mismatch")
    result = {}
    for source in data:
        native = source["espn_event"]
        if native in result:
            raise ValueError("Duplicate NBA ML native event")
        result[native] = {k: float(_price(source[k])) for k in ("home_ml_decimal", "away_ml_decimal")}
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Reproduce the native NBA moneyline lookup from the pinned archive")
    p.add_argument("published_zip", type=Path)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    raw = rebuild(args.published_zip)
    if sha256(raw).hexdigest() != CACHE_SHA:
        raise ValueError("NBA ML cache rebuild digest mismatch")
    with args.output.open("xb") as f:
        f.write(raw)
