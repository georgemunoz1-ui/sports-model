"""Rebuild source-bound retrospective result ledgers without editing their parents."""

import argparse
from collections import defaultdict
from datetime import datetime
import gzip
import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo

import pandas as pd

from harness.result_binding_gate import bind_cohort
from scripts.audit_mlb_provisional_scores import reconcile, pinned, TEAMS
from scripts.verify_mlb_archive_window import ROOT, SCHEDULE, SCHEDULE_SHA, completed

RC = ROOT / "docs/releases/2026-12-05-cbb-rc"
WNBA_SHA = "494f548b3d2ef34506aca376169d90666d09d6f728eb36944b86da38d6c4e101"
LAA = "mlb:2026:ws0807-LAAMIA"
DH = {"mlb:2026:ws0729-ATLNYM", "mlb:2026:ws0729-ATLNYMb"}


def official_games():
    feed = json.loads(pinned(gzip.decompress(SCHEDULE.read_bytes()), SCHEDULE_SHA))
    clubs = json.loads(
        pinned(
            gzip.decompress(TEAMS.read_bytes()),
            "bb09edbe7653b80830433a0b0ab8a29cf82ec005cff2936bdc408c6e28a0b49e",
        )
    )
    ids = {t["id"]: t["abbreviation"] for t in clubs["teams"]}
    games = {}
    for day in feed["dates"]:
        for g in day["games"]:
            if not completed(g):
                continue
            away, home = (g["teams"][s] for s in ("away", "home"))
            row = dict(
                sport="mlb",
                game_pk=f"MLB_STATSAPI:{g['gamePk']}",
                scheduled_date=g["officialDate"],
                result_date=g["officialDate"],
                away=ids[away["team"]["id"]],
                home=ids[home["team"]["id"]],
                away_score=away["score"],
                home_score=home["score"],
                game_number=g["gameNumber"],
                start_utc=g["gameDate"],
            )
            if g["gamePk"] in games and row != games[g["gamePk"]]:
                raise ValueError("Conflicting game rows")
            games[g["gamePk"]] = row
    return games


def corrected_scores(games):
    audit = reconcile()
    canonical, excluded = [], []
    for r in audit["rows"]:
        key = r["legacy_id"]
        if key in DH:
            if set(r["official_candidates"]) != {823596, 823598}:
                raise ValueError("Doubleheader evidence changed")
            excluded.append(key)
            continue
        if key == LAA:
            if (
                r["game_pk"],
                r["legacy_away_home_score"],
                r["official_away_home_score"],
            ) != (823836, [4, 2], [4, 3]):
                raise ValueError("Manual correction no longer matches both sources")
        elif r["status"] != "SCORE_CONFIRMED":
            raise ValueError("Unexpected score exception: " + key)
        canonical.append(
            dict(
                games[r["game_pk"]],
                legacy_id=key,
                correction="OFFICIAL_FINAL_4_3" if key == LAA else None,
            )
        )
    # Replace the pair as a set. There is no identifiable one-to-one legacy mapping.
    for number, pk in enumerate((823596, 823598), start=1):
        g = games[pk]
        if (g["scheduled_date"], g["away"], g["home"], g["game_number"]) != (
            "2026-07-29",
            "ATL",
            "NYM",
            number,
        ):
            raise ValueError("Official doubleheader identity mismatch")
        canonical.append(
            dict(g, legacy_id=None, correction="DOUBLEHEADER_SET_REPLACEMENT")
        )
    if (
        set(excluded) != DH
        or len({r["game_pk"] for r in canonical}) != 126
        or len(canonical) != 126
    ):
        raise ValueError("Incorrect final ledger denominator")
    return dict(
        rows=canonical,
        excluded_legacy_ids=sorted(excluded),
        provider_sha256=SCHEDULE_SHA,
    )


def wnba_games():
    path = RC / "wnba_schedule_2026.parquet"
    pinned(path.read_bytes(), WNBA_SHA)
    alias = {"GS": "GSV", "LA": "LAS", "WSH": "WAS", "POR": "PDX"}
    games = []
    for g in pd.read_parquet(path).itertuples():
        if g.status_type_name != "STATUS_FINAL":
            continue
        day = (
            datetime.fromisoformat(g.date.replace("Z", "+00:00"))
            .astimezone(ZoneInfo("America/New_York"))
            .date()
            .isoformat()
        )
        games.append(
            dict(
                sport="wnba",
                game_pk=f"ESPN_GAMEID:{g.id}",
                scheduled_date=day,
                result_date=day,
                away=alias.get(g.away_abbreviation, g.away_abbreviation),
                home=alias.get(g.home_abbreviation, g.home_abbreviation),
                away_score=int(g.away_score),
                home_score=int(g.home_score),
                start_utc=g.date,
            )
        )
    return games


def migrate():
    official = official_games()
    index = defaultdict(list)
    for g in [*official.values(), *wnba_games()]:
        index[g["sport"], g["scheduled_date"], g["away"], g["home"]].append(g)
    cohorts = []
    for day in range(24, 28):
        date = f"2026-08-{day}"
        path = (
            ROOT
            / "cards"
            / (date + ("_mlb_board.json" if day == 27 else "_board.json"))
        )
        source = json.loads(path.read_bytes())
        if source["slate_date"] != date:
            raise ValueError("Parent slate date conflict")
        for sport in ("mlb",) if day == 27 else ("mlb", "wnba"):
            parent = path
            if day == 26 and sport == "wnba":
                parent = ROOT / "data/audit/2026-08-26_wnba_refresh_forecasts.json"
                events = [
                    (r["away"], r["home"], r["tip_utc"])
                    for r in json.loads(parent.read_bytes())["predictions"]
                ]
                expected = 2
            else:
                panel = source[sport]
                events = set()
                for row in panel["rows"]:
                    prefix, teams = row["game"].split(":")
                    if prefix != sport:
                        raise ValueError("Source sport mismatch")
                    events.add((*teams.split("@"), row["game_start_utc"]))
                expected = panel["n_games"]
            board = dict(sport=sport, slate_date=date, games={})
            rows = []
            for away, home, start in sorted(events):
                matches = index[sport, date, away, home]
                if len(matches) != 1:
                    raise ValueError(
                        f"Ambiguous or absent source: {date} {sport} {away}@{home}"
                    )
                g = matches[0]
                key = f"{sport}:{away}@{home}"
                board["games"][key] = dict(
                    game_pk=g["game_pk"], away=away, home=home, start_utc=start
                )
                rows.append(g)
            proof = bind_cohort(rows, board)
            if (
                len(rows) != expected
                or proof["n_bound"] != expected
                or proof["cohort_problems"]
            ):
                raise ValueError(f"Incomplete binding: {date} {sport} {proof}")
            cohorts.append(
                dict(
                    date=date,
                    sport=sport,
                    source=str(parent.relative_to(ROOT)),
                    parent_sha256=hashlib.sha256(parent.read_bytes()).hexdigest(),
                    bound=proof["n_bound"],
                    rows=rows,
                )
            )
    return dict(
        schema="historical_result_successor.v1",
        scope="retrospective_only",
        official_units=0,
        score_ledger=corrected_scores(official),
        cohorts=cohorts,
        wnba_source_sha256=WNBA_SHA,
    )


def save_once(path, value):
    raw = (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            try:
                os.link(temp, path)
            except FileExistsError:
                if path.read_bytes() != raw:
                    raise ValueError("Destination has conflicting bytes")
        finally:
            temp.unlink()
    return hashlib.sha256(raw).hexdigest()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    print(save_once(args.output, migrate()))
