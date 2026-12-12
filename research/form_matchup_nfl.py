"""Adapt recorded NFL regular seasons and frozen QB out-of-fold controls for research."""

from collections import defaultdict
from datetime import datetime
import math

from pipelines.cards import nfl_historical_benchmark as archive


SOURCES = {
    archive.SCHEDULE.relative_to(archive.ROOT).as_posix(): archive.SCHEDULE_SHA,
    archive.OOF.relative_to(archive.ROOT).as_posix(): archive.OOF_SHA,
}
EVAL_SEASONS = ("2025",)
RATE_DESCRIPTION = (
    "Full-game team points scored and allowed per game, including any overtime. "
    "The defensive matchup is a scoreboard proxy; drive counts, play mix, field "
    "position, defensive/special-teams scores and lineup matchups are unresolved."
)
PRICE_DESCRIPTION = (
    "nflverse recorded full-game American prices and lines. Book, observation "
    "time and settlement terms are unavailable. Price bands are descriptive."
)
EVENT_FIELDS = (
    "game_id", "season", "week", "gameday", "gametime", "game_type",
    "home_team", "away_team", "home_score", "away_score", "espn",
)


def _number(raw):
    if raw in (None, ""):
        return None
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError("Nonfinite NFL observation")
    return value


def _odds(raw):
    value = _number(raw)
    if value is None:
        return None
    if not value.is_integer() or abs(value) < 100:
        raise ValueError("Invalid recorded American odds")
    return int(value)


def _baseline(game, forecast, home_score, away_score):
    if forecast is None:
        return None, None, None
    home_win = None if home_score == away_score else int(home_score > away_score)
    if (forecast["arm"] != "qb" or forecast["season"] != game["season"]
            or int(forecast["week"]) != int(game["week"])
            or _number(forecast["home_margin"]) != home_score - away_score
            or _number(forecast["total_points"]) != home_score + away_score
            or _number(forecast["home_win"]) != home_win):
        raise ValueError("NFL frozen QB control conflicts with event or final")
    p = _number(forecast["p_home"])
    if p is not None and not 0 <= p <= 1:
        raise ValueError("Invalid frozen QB home probability")
    return p, _number(forecast["pred_margin"]), _number(forecast["pred_total"])


def _adapt(records, forecasts):
    controls = archive._index(forecasts)
    markets = defaultdict(dict)
    for row in records:
        by_market = markets[row["game_id"]]
        market = row["market"]
        if market not in {"moneyline", "spread", "total"} or market in by_market:
            raise ValueError("Invalid or duplicate NFL event/market")
        by_market[market] = row
    if controls.keys() - markets.keys():
        raise ValueError("NFL QB control outside schedule")

    games = []
    for event, by_market in markets.items():
        game = next(iter(by_market.values()))
        if any(side[field] != game[field] for side in by_market.values() for field in EVENT_FIELDS):
            raise ValueError("NFL market rows disagree on event identity or score")
        season, week, away, home = event.split("_")
        hs, vs = int(game["home_score"]), int(game["away_score"])
        if (season not in archive.SEASONS or game["game_type"] != "REG" or season != game["season"]
                or int(week) != int(game["week"]) or home != game["home_team"] or away != game["away_team"]
                or home == away or min(hs, vs) < 0 or not game["espn"]):
            raise ValueError("Invalid NFL game identity or score")
        start = datetime.strptime(game["gameday"] + " " + game["gametime"], "%Y-%m-%d %H:%M")
        day = start.replace(tzinfo=archive.ET).astimezone(archive.PT).date().isoformat()
        p, margin, total = _baseline(game, controls.get(event), hs, vs)
        moneyline, spread, points = (by_market.get(market, {}) for market in ("moneyline", "spread", "total"))
        if moneyline.get("raw_line"):
            raise ValueError("Unexpected line on NFL moneyline")
        recorded_spread = _number(spread.get("raw_line"))
        games.append(dict(
            event_id=event, season=season, date=day, home=home, away=away,
            home_score=hs, away_score=vs, home_rate=hs, away_rate=vs,
            base_p=p, base_margin=margin, base_total=total,
            home_ml=_odds(moneyline.get("side_odds")), away_ml=_odds(moneyline.get("opposite_odds")),
            home_spread=None if recorded_spread is None else -recorded_spread,
            total_line=_number(points.get("raw_line")),
            home_spread_odds=_odds(spread.get("side_odds")), away_spread_odds=_odds(spread.get("opposite_odds")),
            over_odds=_odds(points.get("side_odds")), under_odds=_odds(points.get("opposite_odds")),
        ))
    return sorted(games, key=lambda item: (item["date"], item["event_id"]))


def _load_primary():
    records = archive._verified_csv(archive.SCHEDULE, archive.SCHEDULE_SHA)
    forecasts = archive._verified_csv(archive.OOF, archive.OOF_SHA)
    return _adapt(records, [row for row in forecasts if row["season"] in archive.SEASONS])


from research import form_matchup_alternate_controls as alternates

BASELINE_ID = archive.MODEL
ALTERNATE_IDS = alternates.NFL_IDS
ALTERNATE_SOURCE = "data/research/form_matchup/nfl_alternate_controls.csv.gz"
SOURCES[ALTERNATE_SOURCE] = "da4344156e8b9ee09851fdfdf30021b71d2ebb690e6137f1524e75381e94bbda"


def load():
    return alternates.attach(_load_primary(), ALTERNATE_SOURCE, SOURCES[ALTERNATE_SOURCE], ALTERNATE_IDS)

UNAVAILABLE_MODELS = {
    "nfl.market_ensemble.v1.research": "Registered model uses prices as predictors; independent market-blind comparison would change the parent.",
    "nfl.live_state_hgb.v1.research": "Requires in-game state and a different prediction time from the pregame study.",
    "nfl.halftime_joint_ridge.v1.research": "Joint halftime/full-time simulation has a different forecast and residual contract from these standalone full-game parents.",
    "nfl.halftime_scaled_baseline.v1": "Halftime reference requires a halftime target, outside the full-game study.",
}
