"""Verify source hashes and replay the exact pregame DraftKings close fields for this cohort."""
import argparse
import gzip
import hashlib
import json
import math
import tarfile
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent


def stamp(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.utcoffset() is None:
        raise ValueError("source receipt requires timezone")
    return result


def extract_checked(bundle, name, source):
    member = bundle.getmember(name)
    if not member.isfile():
        raise ValueError(f"Expected a regular JSON file for {name}")
    data = bundle.extractfile(member).read()
    if hashlib.sha256(data).hexdigest() != source["source_sha256"]:
        raise ValueError(f"Hash mismatch for {name}")
    return json.loads(data)


def extract_pair(odds, side):
    closing = odds[f"{side}TeamOdds"]["close"]
    return float(closing["pointSpread"]["american"]), float(closing["spread"]["american"])


def verify(folder, input_path):
    receipt = json.loads((folder / "espn_draftkings_closes.json").read_text())
    frozen_bytes = input_path.read_bytes()
    if hashlib.sha256(frozen_bytes).hexdigest() != receipt["frozen_input_sha256"]:
        raise ValueError("Frozen input mismatch")
    frozen = json.loads(gzip.decompress(frozen_bytes))["margin_evaluation"]
    starts = {r["event_id"]: stamp(r["start_time_utc"]) for r in frozen}
    ids = [r["event_id"] for r in receipt["events"]]
    if len(set(ids)) != len(ids) or set(ids) != set(starts):
        raise ValueError("Event population mismatch")
    if receipt.get("close_clock") is not None:
        raise ValueError("No closing-quote clock was present in this endpoint")
    counts = Counter()
    with tarfile.open(folder / "espn_draftkings_responses.tar.gz", "r:gz") as bundle:
        expected = {f"{key.split(':')[1]}-{kind}.json" for key in ids for kind in ("odds", "competition")}
        names = bundle.getnames()
        if len(names) != len(set(names)) or set(names) != expected:
            raise ValueError("Archive membership mismatch")
        for row in receipt["events"]:
            key = row["event_id"]
            game = key.split(":")[1]
            prefix = f"/v2/sports/basketball/leagues/mens-college-basketball/events/{game}/competitions/{game}"
            for kind, source in [("competition", row["competition"]), ("odds", row)]:
                path = prefix if kind == "competition" else prefix + "/odds"
                for field in ("source_url", "source_final_url"):
                    u = urlsplit(source[field])
                    if (u.scheme, u.netloc, u.path) != ("https", "sports.core.api.espn.com", path):
                        raise ValueError(f"Unexpected source URL for {key}")
                if source["http_status"] != 200 or stamp(source["fetched_at_utc"]) <= starts[key]:
                    raise ValueError(f"Invalid retrospective receipt for {key}")
            fixture = extract_checked(bundle, f"{game}-competition.json", row["competition"])
            quote = extract_checked(bundle, f"{game}-odds.json", row)
            if (fixture["id"] != game or stamp(fixture["date"]) != starts[key]
                    or stamp(row["start_time_utc"]) != starts[key]
                    or {s["homeAway"]: s["id"] for s in fixture["competitors"]} != row["team_ids"]):
                raise ValueError(f"Fixture identity mismatch for {key}")
            providers = [{k: r["provider"][k] for k in ("id", "name")} for r in quote["items"]]
            if providers != row["providers"] or quote["pageCount"] != 1 or quote["count"] != len(providers):
                raise ValueError(f"Provider coverage mismatch for {key}")
            counts["in_game_offerings_excluded"] += sum(p["id"] == "200" and p["name"] == "Draft Kings - Live Odds"
                                                       for p in providers)
            closes = [line for line in quote["items"]
                      if line["provider"]["id"] == "100" and line["provider"]["name"] == "Draft Kings"]
            if len(closes) != 1 or row["provider_id"] != "100" or row["provider"] != "Draft Kings":
                raise ValueError(f"Unknown pregame DraftKings entry for {key}")
            h_line, h_price = extract_pair(closes[0], "home")
            a_line, a_price = extract_pair(closes[0], "away")
            market = closes[0]["close"]
            lines = (h_line, a_line, float(market["total"]["american"]))
            prices = (h_price, a_price, float(market["over"]["american"]), float(market["under"]["american"]))
            if (not all(math.isfinite(v) for v in (*lines, *prices)) or h_line != -a_line
                    or lines[2] <= 0 or any(abs(v) < 100 or not v.is_integer() for v in prices)):
                raise ValueError(f"Invalid paired price or line for {key}")
            fields = ("home_spread", "away_spread", "total", "home_spread_odds",
                      "away_spread_odds", "over_odds", "under_odds")
            if tuple(row[f] for f in fields) != lines + prices:
                raise ValueError(f"Source price mismatch for {key}")
            counts["events"] += 1
    return {**counts, "raw_responses": len(names), "paired_spreads": len(ids), "paired_totals": len(ids),
            "distinct_pregame_books": 1, "coverage": "SECONDARY_PUBLISHER_LABELED_CLOSE"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=HERE)
    parser.add_argument("--frozen-input", type=Path,
                        default=HERE.parent / "score_recalibration_20261204" / "cbb_replay_inputs.json.gz")
    args = parser.parse_args()
    print(json.dumps(verify(args.evidence_dir, args.frozen_input), sort_keys=True))
