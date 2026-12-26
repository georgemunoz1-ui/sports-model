"""NCAA men's D-I native score forecasts on released slates through 4 December 2026."""
from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
FILE = "data/research/form_matchup/cbb_2025_2027.json.gz"
SOURCES = {FILE: '492f40f2971a572dbe508524c7b8d9f5fd07c4aaf4cc50b33ca7020900825f84'}
BASELINE_ID = "cbb.men.d1.opponent_adjusted_score_residual.v1.research"
EVAL_SEASONS = ("2026-27",)
RATE_DESCRIPTION = ("Points per 100 estimated possessions from paired, score-checked hoopR boxes. "
                    "Uses both teams' mean of FGA - offensive rebounds + turnovers + 0.475 FTA. "
                    "Includes native D-I postseason games. Prior-day embargo applied. The 2026-27 "
                    "history ends Dec 4; only three released forecast slates enter paired evaluation.")
PRICE_DESCRIPTION = ("DraftKings via the ESPN pregame scoreboard. Both sides from the same "
                     "date-specific source; quote-observation times unverified. No closing or payout claim.")
UNAVAILABLE_MODELS = {}
ODDS = ("home_ml", "away_ml", "home_spread", "total_line", "home_spread_odds", "away_spread_odds", "over_odds", "under_odds")


def load():
    raw = (ROOT / FILE).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCES[FILE]:
        raise ValueError("CBB historical source digest mismatch")
    games = json.loads(gzip.decompress(raw))
    for g in games:
        for key in ODDS:
            g.setdefault(key, None)
        pos = g.pop("possessions")
        for side in ("home", "away"):
            g[side+"_rate"] = 100 * g[side+"_score"] / pos if pos else None
        for key in ("p", "margin", "total"):
            g.setdefault("base_"+key, None)
        g["date"] = datetime.fromisoformat(g.pop("start")).astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()
    return games
