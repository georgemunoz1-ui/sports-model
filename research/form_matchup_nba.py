"""Retained, retrospective NBA controls, regular-season team boxes and closing lines.

The control is the October 2026 cutoff-aligned refit in NBA_RUN (not a pregame
registration). To reproduce the extract, call rebuild() with the two extracted
archive members identified by NBA_COMPONENTS below. Their enclosing archive's
digest is SWARM_DIGEST in pipelines.cards.close_benchmark_source. Upstream
SportsDataverse/ESPN schedule and box URLs, retrieval dates and SHA-256s are
in docs/research/efficiency_2026_10_23/acquisition_manifest.json.

DK closing lines are from Odds-API.io © Outlier AS 2026 (CC BY 4.0). The
publisher file, license, attribution and changes are in
docs/research/CROSS_SPORT_CLOSE_SOURCES.md. An absent control or conflicting
box is retained as an empty field on the scheduled game.
"""
from collections import Counter
import csv
from datetime import datetime, timedelta, timezone
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

from research import form_matchup_nba_prices as nba_prices
from pipelines.cards.close_benchmark_source import NBA_COMPONENTS, NBA_MODELS, NBA_RUN
from pipelines.cards.nba_close_point_reference import CACHE, CACHE_SHA, ROOT

DATA = ROOT / "data/research/form_matchup/nba_regular_seasons.csv.gz"
SOURCES = {
    DATA.relative_to(ROOT).as_posix(): "a762fb0239ff16f991bf1847c4f73696666641c154d9d97b0c6df231c536d40a",
    CACHE.relative_to(ROOT).as_posix(): CACHE_SHA,
    **nba_prices.SOURCES,
}
EVAL_SEASONS = ("2025-26",)
RATE_DESCRIPTION = (
    "Team points per 100 box-estimated full-game possessions, overtime included. "
    "Possessions = both teams' average of FGA - offensive rebounds + total turnovers "
    "+ 0.44 * FTA. The 2023-24 regular season supplies history only. The two "
    "unreconciled team boxes remain missing in every window that requires them. "
    "Winner, margin and total controls are " + NBA_MODELS[0] + ", run " + NBA_RUN + "."
)
PRICE_DESCRIPTION = (
    "Historical Odds-API.io DraftKings published full-game closing moneylines, "
    "spreads and totals. Prices retain their original decimal units. Individual "
    "quote observation times are absent; these are retrospective comparisons."
)
WEST = ZoneInfo("America/Los_Angeles")
COLUMNS = ("event_id", "season", "start", "home", "away", "home_score", "away_score",
           "possessions", "base_p", "base_margin", "base_total")


def _verified(path, digest):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"NBA source digest mismatch: {path}")
    return raw


def rebuild(extracted_root, output):
    """Project the fixed source members to deterministic CSV. Does not fit a model."""
    from models.experiments.nba_efficiency import game_rates

    def member(key):
        path, digest = NBA_COMPONENTS[key]
        return json.loads(_verified(Path(extracted_root) / path, digest))

    native = member("schedule")
    controls = {r["event_id"]: r for r in member("eff")}
    history = {r["event_id"]: r for r in native["history"]}
    stream = io.StringIO()
    writer = csv.DictWriter(stream, COLUMNS, lineterminator="\n")
    writer.writeheader()
    seen = set()
    for game in sorted(native["score_history"], key=lambda r: (r["start_time_utc"], r["event_id"])):
        year = game["season"]
        if year not in (2024, 2025, 2026):
            continue
        # These pinned historical rows lack observed result-availability clocks
        # and explicit application cutoffs. A later source must preserve any supplied clocks.
        if game.get("forecast_cutoff_utc") or game.get("result_available_at_utc"):
            raise ValueError("NBA revised source clock requires an explicit time-aware extract")
        eid = game["event_id"]
        if not game["final"] or eid in seen:
            raise ValueError("Invalid NBA schedule source")
        seen.add(eid)
        home, away = game["home_score"], game["away_score"]
        box = history.get(eid)
        if box is not None and any(box[k] != game[k] for k in (
                "start_time_utc", "home_id", "away_id", "home_score", "away_score", "season")):
            raise ValueError(f"NBA schedule and box identities disagree: {eid}")
        poss = game_rates(box)["home"]["possessions"] if box is not None else None
        baseline = {}
        if eid in controls:
            row = controls[eid]
            baseline = row["baseline"]
            if (row["season"] != year or row["start_time_utc"] != game["start_time_utc"]
                    or baseline["event_id"] != eid or baseline["model_id"] != NBA_MODELS[0]
                    or row["actual_total"] != home + away or row["actual_home_margin"] != home - away
                    or row["actual_home_win"] != int(home > away)):
                raise ValueError(f"NBA control disagrees with scheduled game: {eid}")
        writer.writerow(dict(event_id=eid, season=f"{year - 1}-{year % 100:02d}",
                             start=game["start_time_utc"], home=game["home_team"],
                             away=game["away_team"], home_score=home, away_score=away,
                             possessions=None if poss is None else round(poss, 2),
                             base_p=baseline.get("p_home"), base_margin=baseline.get("home_margin"),
                             base_total=baseline.get("total")))
    if set(controls) - seen:
        raise ValueError("NBA control outside schedule")
    # GzipFile sets a stable OS header across supported Python versions.
    with open(output, "xb") as out, gzip.GzipFile(filename="", mode="wb", fileobj=out, mtime=0) as gz:
        gz.write(stream.getvalue().encode())


def _prices(row, market):
    if not row.get(market):
        return None, None, None
    first, second = (float(row[f"{market}_price_{i}"]) for i in (1, 2))
    line = float(row[market])
    if not all(map(math.isfinite, (line, first, second))) or min(first, second) <= 1:
        raise ValueError("Invalid NBA closing line or price pair")
    return line, first, second


def _load_primary():
    data = gzip.decompress(_verified(DATA, SOURCES[DATA.relative_to(ROOT).as_posix()]))
    quotes = list(csv.DictReader(io.StringIO(_verified(CACHE, CACHE_SHA).decode())))
    matched = [r for r in quotes if r["crosswalk"] == "MATCHED"]
    by_id = {r["espn_event"]: r for r in matched}
    if len(by_id) != len(matched) or "" in by_id:
        raise ValueError("Ambiguous NBA quote crosswalk")
    moneylines = nba_prices.load_moneylines()
    if moneylines.keys() - by_id.keys():
        raise ValueError("NBA moneyline has no exact fixture crosswalk")
    games = []
    for r in csv.DictReader(io.StringIO(data.decode())):
        eid = r["event_id"]
        home, away = int(r["home_score"]), int(r["away_score"])
        start = datetime.fromisoformat(r["start"])
        # Same historical cutoff and previous-UTC-day embargo as the retained control.
        before_tip = start.astimezone(timezone.utc) - timedelta(microseconds=1)
        boundary = before_tip.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
        q = by_id.pop(eid, {})
        if q and (datetime.fromisoformat(q["utc"].replace("Z", "+00:00")) != start
                  or q["home"] != r["home"] or q["away"] != r["away"]
                  or (int(q["final_home"]), int(q["final_away"])) != (home, away)):
            raise ValueError(f"DraftKings quote identity conflict: {eid}")
        spread, hd, ad = _prices(q, "spread")
        total, od, ud = _prices(q, "total")
        poss = float(r["possessions"]) if r["possessions"] else None
        ml = moneylines.get(eid, {})
        games.append(dict(
            event_id=eid, season=r["season"], date=start.astimezone(WEST).date().isoformat(),
            start_utc=start.isoformat(), history_before_utc=boundary.isoformat(),
            home=r["home"], away=r["away"], home_score=home, away_score=away,
            home_rate=100 * home / poss if poss else None,
            away_rate=100 * away / poss if poss else None,
            **{k: float(r[k]) if r[k] else None for k in ("base_p", "base_margin", "base_total")},
            home_ml=None, away_ml=None, home_spread=spread, total_line=total,
            home_spread_odds=None, away_spread_odds=None, over_odds=None, under_odds=None,
            home_ml_decimal=ml.get("home_ml_decimal"), away_ml_decimal=ml.get("away_ml_decimal"),
            home_spread_odds_decimal=hd, away_spread_odds_decimal=ad, over_odds_decimal=od,
            under_odds_decimal=ud))
    if by_id or len({g["event_id"] for g in games}) != len(games):
        raise ValueError("NBA source/market coverage mismatch")
    if Counter(g["season"] for g in games) != {s: 1230 for s in ("2023-24", "2024-25", "2025-26")}:
        raise ValueError("Incomplete NBA regular season")
    return sorted(games, key=lambda g: (g["date"], g["event_id"]))


from research import form_matchup_alternate_controls as alternates

BASELINE_ID = NBA_MODELS[0]
ALTERNATE_IDS = NBA_MODELS[1:]
ALTERNATE_SOURCE = "data/research/form_matchup/nba_alternate_controls.csv.gz"
SOURCES[ALTERNATE_SOURCE] = "316926c1b6a54b3a453c5b779847c851c87b28f316cdccf6c0e3bab17bf7470a"


def load():
    return alternates.attach(_load_primary(), ALTERNATE_SOURCE, SOURCES[ALTERNATE_SOURCE], ALTERNATE_IDS)
