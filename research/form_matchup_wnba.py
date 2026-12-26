"""Replay the WNBA FF7 fitter and pregame inference on date-frozen states.

Data sources are the pinned official WNBA team boxes plus independent ESPN team
scores/UTC tips from the repository's staged sportsdataverse archives. Every
fit sees only earlier dates. The replay preserves the incumbent's seven features,
fixed-ridge fit, training sample preparation, and published rounding. Historical
forecast-time source availability is unverified. A reconstructed research run
does not create historical registrations.
"""
import csv
from collections import Counter
from datetime import datetime
from hashlib import sha256
import io
from itertools import groupby
import json
import math
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
BASELINE_ID = "wnba.rs.ff7_logit_ridge.v1_0.shadow"
EVAL_SEASONS = ("2025",)
MANIFEST = "data/wnba/source/STAGING_MANIFEST_2026-08-11.json"
ODDS = "data/research/form_matchup/wnba_2025_espnbet_closes.csv"
SOURCES = {
    MANIFEST: "c6e3ff1b9549d660070b870f2c38d0a53bd9ec49b538a5e26e4da9beb39139e5",
    "data/wnba/source/STAGING_EXTENSION_2026-08-12.json": "94e101b47f9b8db859c3e8dd8e8db518af067f9fe48a421b6c9ab4aa1331f244",
    "harness/wnba_model_v1.py": "7f128ba323ee939b8f40bf55eb2e1f6e9a24611e29ca4eb743962af2608af4e0",
    "harness/ml_regression.py": "1e0ca3ccc81ea6c4aa832cf871780201da8b9d42aef54e79ac32ae9e6966d00f",
    ODDS: "598c273f02ac446da6ff4645244b9f6bd7b1acf347e4c2035fb73a071056bdd5",
}
RATE_DESCRIPTION = (
    "Points per 100 estimated possessions; possession estimate is the mean for both teams of "
    "FGA - offensive rebounds + turnovers + 0.44*FTA. FF7 controls use original rounded "
    "predict_slate outputs fitted strictly on earlier dates, including the archived fitter's "
    "historical training rows; all target-date state is frozen. Regular-season outputs only."
)
PRICE_DESCRIPTION = (
    "2025 ESPN Core API historical provider 58 ESPN BET close fields, matched to the official "
    "teams, date, and final score using ESPN schedule identity. Individual provider observation "
    "times are unavailable. Raw-source SHA-256 per event. Other books and live odds are excluded."
)
UNAVAILABLE_MODELS = {
    "wnba.efficiency_monte_carlo.v1": "Archived per-team pregame availability adjustments required by its configuration are absent.",
    "wnba.efficiency_monte_carlo.v1_1.defense_direction_fix.shadow": "Archived per-team pregame availability adjustments required by its configuration are absent.",
    "wnba.fallback.STANDINGS_LOG5_v1": "Its 21-game frozen home prior was set in August 2026 after the study season; dated fallback-trigger evidence is absent.",
}
PRICE_FIELDS = ("home_ml", "away_ml", "home_spread", "home_spread_odds", "away_spread_odds",
                "total_line", "over_odds", "under_odds")


def _verify(path, expected):
    raw = (ROOT/path).read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError("WNBA source digest mismatch: " + path)
    return raw


def _sources():
    # Native build_games loads the 2026 files too. Although no 2026 row contributes
    # to this study, verify every native input before invoking the fitter.
    families = json.loads(_verify(MANIFEST, SOURCES[MANIFEST]))["families"]
    for family, entry in families.items():
        if not isinstance(entry, dict):
            continue
        for file in entry.get("files", []):
            if file["role"] == "results_long" or (family == "ESPN" and file["role"] == "team_box"):
                _verify(file["staged_path"], file["sha256"])
    path = "data/wnba/source/STAGING_EXTENSION_2026-08-12.json"
    for f in json.loads(_verify(path, SOURCES[path]))["files"]:
        _verify("data/wnba/source/staging/" + f["family"] + "/" + f["relative_path"], f["sha256"])
    for path, digest in SOURCES.items():
        if path.startswith("harness/"):
            _verify(path, digest)


def _espn_index(w):
    import pyarrow.parquet as pq
    fields = ["game_id", "game_date_time", "home_abbreviation", "away_abbreviation",
              "home_score", "away_score", "home_id", "away_id", "status_type_completed", "season_type"]
    result = {}
    for year in range(2017, 2026):
        path = ROOT/f"data/wnba/source/staging/ESPN/wnba/schedules/parquet/wnba_schedule_{year}.parquet"
        for r in pq.read_table(path, columns=fields).to_pylist():
            if not r["status_type_completed"] or r["season_type"] != 2:
                continue
            start = r["game_date_time"]
            if start is None or start.tzinfo is None:
                continue
            key = (w.et_date(start), w._xw(r["home_abbreviation"], year), w._xw(r["away_abbreviation"], year),
                   r["home_score"], r["away_score"])
            if key in result:
                raise ValueError("Ambiguous WNBA event crosswalk")
            result[key] = r
    return result


def _poss(raw):
    return raw["fga"] - raw["oreb"] + raw["tov"] + .44 * raw["fta"]


def extract_prices(schedule, source_directory):
    """Rebuild the source-pinned derived CSV from ESPN Core responses; returns bytes.

    Each response is GET https://sports.core.api.espn.com/v2/sports/basketball/
    leagues/wnba/events/{id}/competitions/{id}/odds, saved as {id}.json. Retrieve
    once per completed ESPN regular-season game. Materialized fields come only
    from the single named non-live bookmaker's closing object.
    """
    out = io.StringIO()
    fields = ("espn_id", "home_id", "away_id", "raw_sha256", *PRICE_FIELDS)
    writer = csv.DictWriter(out, fields, lineterminator="\n")
    writer.writeheader()
    for game in sorted(schedule, key=lambda r: int(r["game_id"])):
        eid = str(game["game_id"])
        raw = (Path(source_directory)/(eid+".json")).read_bytes()
        document = json.loads(raw)
        rows = [r for r in document["items"] if r["provider"]["id"] == "58"
                and r["provider"]["name"].upper() == "ESPN BET"]
        if len(rows) > 1:
            raise ValueError("Multiple WNBA non-live source prices")
        dst = dict(espn_id=eid, raw_sha256=sha256(raw).hexdigest(), home_id=str(game["home_id"]),
                   away_id=str(game["away_id"]))
        if rows:
            q = rows[0]
            if urlparse(q["$ref"]).path.split("/")[-5:] != [eid, "competitions", eid, "odds", "58"]:
                raise ValueError("WNBA price identity")
            for side in ("home", "away"):
                ref = urlparse(q[side+"TeamOdds"]["team"]["$ref"]).path.split("/")[-1]
                if ref != dst[side+"_id"]:
                    raise ValueError("WNBA price side conflict")
            def number(obj, key):
                item = obj.get(key, {}).get("american")
                if item is None or str(item).upper() in ("OFF", "N/A", "-"):
                    return None
                n = float(item)
                return n if math.isfinite(n) else None
            h = q["homeTeamOdds"].get("close", {})
            a = q["awayTeamOdds"].get("close", {})
            c = q.get("close", {})
            hm, am = number(h, "moneyLine"), number(a, "moneyLine")
            if hm is not None and am is not None and min(abs(hm), abs(am)) >= 100:
                dst.update(home_ml=int(hm), away_ml=int(am))
            hs, ats = number(h, "pointSpread"), number(a, "pointSpread")
            ho, ao = number(h,"spread"), number(a,"spread")
            if hs is not None and ats == -hs and ho and ao and min(abs(ho), abs(ao)) >= 100:
                dst.update(home_spread=hs, home_spread_odds=int(ho), away_spread_odds=int(ao))
            total, over, under = number(c, "total"), number(c, "over"), number(c, "under")
            if total and over and under and min(abs(over), abs(under)) >= 100:
                dst.update(total_line=total, over_odds=int(over), under_odds=int(under))
        writer.writerow(dst)
    return out.getvalue().encode()


def _quotes():
    rows = list(csv.DictReader(io.StringIO(_verify(ODDS, SOURCES[ODDS]).decode())))
    index = {r["espn_id"]: r for r in rows}
    if len(rows) != len(index):
        raise ValueError("duplicate WNBA price sources")
    return index


def _build(w, games, index, quotes):
    # The actual current adapter calls fit_full on earlier native make_rows and
    # predict_slate at the forecast cutoff. Precompute rows once, then fit only
    # rows strictly before this day. predict_slate has no access to current results.
    features, _, _ = w.make_rows(games)
    state = w.TeamState()
    total_sum, count, pace_sum = 0., 0, 0.
    result = []
    for day, group in groupby(games, key=lambda g: g["date"]):
        batch = list(group)
        keys = [(g[s],g["season"]) for g in batch for s in ("home","away")]
        if len(keys) != len(set(keys)):
            raise ValueError("WNBA ambiguous same-day team games")
        train = [r for r in features if r["date"] < day]
        model = w.fit_full(train) if len(train) >= w.BURN_IN and any(
            g["H"]["stype"] == "regular-season" for g in batch) else None
        for g in batch:
            if g["H"]["stype"] != "regular-season":
                continue
            espn = index.get((day, g["home"],g["away"],g["hpts"],g["apts"]))
            baseline, quote = {}, {}
            if espn:
                if model:
                    slate = [(g["away"], g["home"], espn["game_date_time"].isoformat())]
                    baseline = w.predict_slate(model,state,(total_sum,count,pace_sum),slate,g["season"])[0]
                quote = quotes.get(str(espn["game_id"]), {})
                if quote and (quote["home_id"],quote["away_id"]) != (str(espn["home_id"]),str(espn["away_id"])):
                    raise ValueError("WNBA odds/schedule conflict")
            poss = (_poss(g["H"])+_poss(g["A"]))/2
            rates = [100 * g[k]/poss if poss > 0 else None for k in ("hpts","apts")]
            result.append(dict(event_id="WNBA:"+g["gid"],season=str(g["season"]),date=day,
                        home="PHX" if g["home"]=="PHO" else g["home"], away="PHX" if g["away"]=="PHO" else g["away"],
                        home_score=g["hpts"], away_score=g["apts"], home_rate=rates[0], away_rate=rates[1],
                        base_p=baseline.get("p_home"),base_margin=baseline.get("margin_home"),
                        base_total=baseline.get("total"),
                        **{k:float(quote[k]) if quote.get(k) else None for k in PRICE_FIELDS}))
        # Native states update only after every forecast on this date is materialized.
        for g in batch:
            state.update(g)
            total_sum += g["hpts"] + g["apts"]
            count += 1
            pace_sum += (_poss(g["H"])+_poss(g["A"]))/2
    return result


def load():
    _sources()
    from harness import wnba_model_v1 as w
    games = [g for g in w.build_games() if g["season"] <= 2025]
    return _build(w, games, _espn_index(w), _quotes())
