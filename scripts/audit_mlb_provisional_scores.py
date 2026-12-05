"""Bind the 126 historical RJ-001B score records to official MLB finals, without mutating them."""

from collections import Counter, defaultdict
import csv
import gzip
import hashlib
import json
from pathlib import Path

from scripts.verify_mlb_archive_window import ROOT, SCHEDULE, SCHEDULE_SHA, completed

HISTORICAL = ROOT / "data/backfill/mlb/2026/results_pre_rj001_bind.csv"
TEAMS = SCHEDULE.with_name("mlb-teams.json.gz")


def pinned(raw, expected):
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Historical evidence SHA mismatch")
    return raw


def reconcile():
    feed = json.loads(pinned(gzip.decompress(SCHEDULE.read_bytes()), SCHEDULE_SHA))
    teams = json.loads(
        pinned(
            gzip.decompress(TEAMS.read_bytes()),
            "bb09edbe7653b80830433a0b0ab8a29cf82ec005cff2936bdc408c6e28a0b49e",
        )
    )
    ids = {t["id"]: t["abbreviation"] for t in teams["teams"]}
    source = pinned(
        HISTORICAL.read_bytes(),
        "2e8483027359655773d2c9f5f87f2209605738d136df79dc2ff18680795f1df2",
    )
    candidates = defaultdict(dict)
    for day in feed["dates"]:
        for g in day["games"]:
            if not completed(g):
                continue
            a, h = (g["teams"][side] for side in ("away", "home"))
            key = (g["officialDate"], ids[a["team"]["id"]], ids[h["team"]["id"]])
            outcomes = candidates[key]
            scores = (a["score"], h["score"])
            if g["gamePk"] in outcomes and outcomes[g["gamePk"]] != scores:
                raise ValueError("Conflicting final for an official game identity")
            outcomes[g["gamePk"]] = scores
    rows = []
    for r in csv.DictReader(source.decode().splitlines()):
        if r["source_tier"] not in {"2", "3"} or r["result_status"] != "PROVISIONAL":
            continue
        offers = candidates[(r["date"], r["away"], r["home"])]
        token = r["game_id"].split(":")[-1]
        if token.isdecimal():
            offers = {pk: sc for pk, sc in offers.items() if str(pk) == token}
        entry = dict(
            legacy_id=r["game_id"],
            date=r["date"],
            home=r["home"],
            away=r["away"],
            legacy_away_home_score=[int(r["away_score"]), int(r["home_score"])],
            official_candidates=sorted(offers),
        )
        if len(offers) != 1:
            entry["status"] = "AMBIGUOUS_IDENTITY" if offers else "NO_IDENTITY_MATCH"
        else:
            pk, scores = next(iter(offers.items()))
            entry.update(
                game_pk=pk,
                official_away_home_score=list(scores),
                status="SCORE_CONFIRMED"
                if list(scores) == entry["legacy_away_home_score"]
                else "SCORE_CONFLICT",
            )
        rows.append(entry)
    if len(rows) != 126 or len({r["legacy_id"] for r in rows}) != len(rows):
        raise ValueError("Historical phase inventory mismatch")
    assigned = [r["game_pk"] for r in rows if "game_pk" in r]
    if len(assigned) != len(set(assigned)):
        raise ValueError("More than one historical unit uses the same MLB game")
    return dict(
        scope="RJ-001B retrospective identity and score reconciliation",
        source_schedule_sha256=SCHEDULE_SHA,
        original_pregame_availability_verified=False,
        release_authority=False,
        total_units=len(rows),
        counts=Counter(r["status"] for r in rows),
        rows=rows,
    )


if __name__ == "__main__":
    print(json.dumps(reconcile(), indent=2))
