"""Read previously reconstructed QB-arm OOF rows alongside nflverse *recorded* odds.

This is never a pregame registration, a RinkMath Elo result, an operator close,
or an executable same-book pair. The two numeric reference probabilities are
populated together only on decisive moneylines. Keep all point-only slots.
"""
import csv
from datetime import datetime
from hashlib import sha256
import io
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
OOF = ROOT / "data/nfl/qb_margin_v1/fit_02/qb_oof_predictions.csv"
SCHEDULE = ROOT / "data/research/cross_sport/sources/nflverse_reg_2023_2025.csv"
OOF_SHA = "9f1fdd0e7f0fbec6ac2ed6e0f70150e299ef753bdf352f5f46c89bda13ef8b4d"
SCHEDULE_SHA = "fa0dd06dee3d1397b33bc5986827a47658e54d1775a12165e44ca5b2e926400d"
SOURCE_SHA = "8d0fe5ab87db075105d42a1edb9f871bb47d761dfaa695c022cacb0266617698"
MODEL = "nfl.integrated_context.qb.v1.research"
COHORT = "NFL_NATIVE_OOF_VS_RECORDED_UNTIMED_MARKET"
SEASONS = {"2023", "2024", "2025"}
PRIOR_RECEIPT = SCHEDULE.with_name("nfl_naive_home_prior_1999_2022.json")
PRIOR_SHA = "426c502d4cf5bb49e5e63c21cf9ad958cac381c7ada92a21ddba10f5fc79b67e"
ET = ZoneInfo("America/New_York")
PT = ZoneInfo("America/Los_Angeles")


def _verified_csv(path, digest):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("HISTORICAL_INPUT_HASH_MISMATCH")
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))


def _prior_from_games(games):
    """Produce sufficient statistics without opening the 2023–25 evaluation results."""
    eligible, years = {}, {}
    for game in games:
        if not (1999 <= int(game["season"]) <= 2022) or game["game_type"] != "REG":
            continue
        gid = game["game_id"]
        if gid in eligible or not gid.startswith(game["season"]+"_"):
            raise ValueError("TRAIN_GAME_ID")
        h, a = int(game["home_score"]), int(game["away_score"])
        if min(h,a) < 0:
            raise ValueError("TRAIN_INVALID_SCORE")
        eligible[gid] = (h, a)
        tally = years.setdefault(game["season"], {"home_wins":0,"away_wins":0,"ties":0})
        tally["home_wins" if h>a else "away_wins" if a>h else "ties"] += 1
    n_home = sum(a["home_wins"] for a in years.values())
    n_away = sum(a["away_wins"] for a in years.values())
    if not n_home+n_away:
        raise ValueError("NO_TRAINING_DECISIONS")
    members = "".join(f"{gid},{h},{a}\n" for gid,(h,a) in sorted(eligible.items()))
    return dict(schema="nfl.train_only_home_prior.v1", source_release_sha256=SOURCE_SHA,
                source_asset_id=839914520, policy="EMPIRICAL_HOME_RATE_ON_DECISIVE_REGULAR_SEASON_FINALS",
                train_min=1999, train_max=2022, observed_home_wins=n_home,
                observed_away_wins=n_away, decisive_games=n_home+n_away,
                ties=sum(a["ties"] for a in years.values()), by_season=dict(sorted(years.items())),
                train_id_scores_sha256=sha256(members.encode()).hexdigest(),
                p_home=n_home/(n_home+n_away))


def reproduce_prior_receipt(original_release_path):
    """Recompute the versioned receipt from the separately downloadable original release."""
    games = _verified_csv(original_release_path, SOURCE_SHA)
    return _prior_from_games(games)


def _prior():
    raw = PRIOR_RECEIPT.read_bytes()
    if sha256(raw).hexdigest() != PRIOR_SHA:
        raise ValueError("NAIVE_PRIOR_RECEIPT_HASH_MISMATCH")
    rec=json.loads(raw)
    if (rec["source_release_sha256"] != SOURCE_SHA or rec["train_max"] >= min(map(int, SEASONS))
            or rec["p_home"] != rec["observed_home_wins"]/rec["decisive_games"]):
        raise ValueError("NAIVE_PRIOR_BINDING")
    return rec


def _index(rows):
    by_id = {r["game_id"]: r for r in rows}
    if len(by_id) != len(rows):
        raise ValueError("DUPLICATE_GAME_ID")
    return by_id


def _nv(side, opposite):
    def implied(x):
        n = float(x)
        if not math.isfinite(n) or abs(n) < 100:
            raise ValueError("INVALID_RECORDED_ODDS")
        return 100/(100+n) if n > 0 else -n/(100-n)
    a, b = implied(side), implied(opposite)
    return a/(a+b)


def _join(records, forecasts, naive_prior=None):
    # CSV rows are physical source positions: one per event and product.
    common = "game_id season game_type week gameday gametime away_team home_team away_score home_score espn".split()
    g, quotes = {}, {}
    for i,r in enumerate(records):
        k, product = r["game_id"], r["market"]
        if product not in {"moneyline","spread","total"} or (k,product) in quotes:
            raise ValueError("INVALID_OR_DUPLICATED_MARKET_ROW")
        if k in g and any(g[k][c] != r[c] for c in common):
            raise ValueError("MARKET_EVENT_BINDING_MISMATCH")
        g[k]=r
        quotes[k,product]=dict(r, index=i)
    if len(quotes) != 3*len(g):
        raise ValueError("MARKET_CENSUS_MISMATCH")
    f = _index(forecasts)
    if set(g) != set(f):
        raise ValueError("GAME_CENSUS_MISMATCH")
    result = []
    for gid in sorted(g):
        game, forecast = g[gid], f[gid]
        season, week, away, home = gid.split("_")
        if (season not in SEASONS or game["game_type"] != "REG"
                or forecast["arm"] != "qb" or (away, home) != (game["away_team"], game["home_team"])
                or season != game["season"] or season != forecast["season"]
                or int(week) != int(game["week"]) or int(week) != int(forecast["week"])):
            raise ValueError("EVENT_ORIENTATION_OR_SCOPE_MISMATCH")
        hs, vs = int(game["home_score"]), int(game["away_score"])
        margin, total = hs - vs, hs + vs
        y = None if margin == 0 else int(margin > 0)
        yw = float(forecast["home_win"]) if forecast["home_win"] else None
        if (float(forecast["home_margin"]) != margin or float(forecast["total_points"]) != total
                or yw != y or min(hs,vs) < 0 or not game["espn"]):
            raise ValueError("RESULT_OR_EVENT_ID_MISMATCH")
        p, pm, pt = (float(forecast[k]) for k in ("p_home", "pred_margin", "pred_total"))
        if not (0 <= p <= 1 and all(math.isfinite(n) for n in (p, pm, pt))):
            raise ValueError("INVALID_OOF_FORECAST")
        start = datetime.strptime(game["gameday"]+" "+game["gametime"], "%Y-%m-%d %H:%M").replace(tzinfo=ET)
        base = dict(sport="NFL", league="NFL", event_id=gid, game_id=gid, espn_event_id=game["espn"],
                    season=int(season), slate=start.astimezone(PT).date().isoformat(),
                    home=home, away=away, model=MODEL, model_id=MODEL, model_version=MODEL,
                    start=start.isoformat(), cutoff_ts=None, forecast_writer=None, p_model=None,
                    p_novig_cutoff=None, p_novig_close=None, line_at_cutoff=None, line_at_close=None,
                    clv_pp=None, close_source="missing", entry_status="UNKNOWN",
                    price_vintage="RECORDED_UNKNOWN", book=None, operator_clock=None,
                    evidence_cohort=COHORT, evidence_status="REUSED_RETROSPECTIVE_OOF_NOT_PROSPECTIVE",
                    forecast_source_sha256=OOF_SHA, recorded_prices_source_sha256=SCHEDULE_SHA,
                    upstream_release_sha256=SOURCE_SHA, game_final_score_home=hs,
                    game_final_score_away=vs, final_margin=margin, final_total=total,
                    draw_artifact_verified=False, model_input_clock_verified=False,
                    reference_p_model=None, reference_p_market=None, reference_outcome=None,
                    movement_dir=None, steam_flag=None, rlm_flag=None)
        # nflverse spread_line is positive for a home favorite; home handicap is its negative.
        for market in ("moneyline","spread","total"):
            m = quotes[gid,market]
            line = None if market=="moneyline" else float(m["raw_line"]) * (-1 if market=="spread" else 1)
            if (market=="moneyline" and m["raw_line"]) or (line is not None and not math.isfinite(line)):
                raise ValueError("INVALID_OR_UNEXPECTED_LINE")
            side = "OVER" if market=="total" else "HOME"
            actual = margin if market=="moneyline" else margin+line if market=="spread" else total-line
            projection = pm if market=="spread" else pt if market=="total" else p
            q = _nv(m["side_odds"], m["opposite_odds"])
            row = dict(base, market=market, side=side, recorded_line=line,
                       naive_prior_p_home=naive_prior["p_home"] if naive_prior and market=="moneyline" else None,
                       naive_prior_receipt_sha256=PRIOR_SHA if naive_prior and market=="moneyline" else None,
                       source_sha256=SCHEDULE_SHA,source_index=m["index"],source="sha256:"+SCHEDULE_SHA,
                       recorded_odds=int(m["side_odds"]), recorded_opposite_odds=int(m["opposite_odds"]),
                       recorded_decisive_novig=q, recorded_line_score_difference=actual,
                       model_output_kind="BINARY_CONDITIONAL_NO_TIE" if market=="moneyline" else "POINT_ONLY",
                       oof_point=projection if market!="moneyline" else None,
                       oof_p_home=p if market=="moneyline" else None,
                       push_flag=None, recorded_line_arithmetic_push=actual==0,
                       # Untimed recorded home handicap / total only. The legacy
                       # field above also flags tied moneylines; those are not
                       # evidence for a push on a signed spread or total.
                       push_recorded=(actual==0) if market in ("spread","total") else None,
                       push_recorded_basis={"spread":"FINAL_HOME_MARGIN_PLUS_RECORDED_HOME_HANDICAP_EQUALS_ZERO",
                                            "total":"FINAL_TOTAL_EQUALS_RECORDED_TOTAL"}.get(market),
                       push_verified=None,
                       settlement_evidence="FULL_GAME_FINAL; OPERATOR_TIE_AND_PUSH_TERMS_UNVERIFIED",
                       reference_status="MODEL_DISTRIBUTION_UNVERIFIED" if market!="moneyline" else
                       "TIED_GAME" if y is None else "DECISIVE_RECORDED_ODDS_DIAGNOSTIC")
            if market == "moneyline" and y is not None:
                row.update(reference_p_model=p,reference_p_market=q,reference_outcome=y)
            result.append(row)
    return result


def historical_rows():
    """2,448 long-form event/product slots (816 games); no admission to true CLV."""
    games = _verified_csv(SCHEDULE, SCHEDULE_SHA)
    forecasts = [r for r in _verified_csv(OOF, OOF_SHA) if r["season"] in SEASONS]
    if len(games) != 3*816 or len(forecasts) != 816:
        raise ValueError("HISTORICAL_CENSUS_MISMATCH")
    return _join(games, forecasts, _prior())
