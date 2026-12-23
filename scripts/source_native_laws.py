"""Read native distributions from sealed producer outputs. No model or quote acquisition."""
from __future__ import annotations

import io
import math
import re

import numpy as np

from models.common.discrete_research import digest
from scripts import slate_native as native
from scripts.slate_native import check, clock

CBB = "cbb.men.d1.opponent_adjusted_score_residual.v1.research"
QB = "nfl.integrated_context.qb.v1.research"
# nflverse short codes. Use full team names so a shared city never suffices.
NFL = dict(zip(
    "ARI ATL BAL BUF CAR CHI CIN CLE DAL DEN DET GB HOU IND JAX KC LA LAC LV MIA MIN NE NO NYG NYJ PHI PIT SEA SF TB TEN WAS".split(),
    ("Arizona Cardinals|Atlanta Falcons|Baltimore Ravens|Buffalo Bills|Carolina Panthers|Chicago Bears|"
     "Cincinnati Bengals|Cleveland Browns|Dallas Cowboys|Denver Broncos|Detroit Lions|Green Bay Packers|"
     "Houston Texans|Indianapolis Colts|Jacksonville Jaguars|Kansas City Chiefs|Los Angeles Rams|"
     "Los Angeles Chargers|Las Vegas Raiders|Miami Dolphins|Minnesota Vikings|New England Patriots|"
     "New Orleans Saints|New York Giants|New York Jets|Philadelphia Eagles|Pittsburgh Steelers|"
     "Seattle Seahawks|San Francisco 49ers|Tampa Bay Buccaneers|Tennessee Titans|Washington Commanders").split("|"),
    strict=True))


def probability(x):
    return type(x) in (int, float) and 0 <= x <= 1


def validate_pmf(law, kind):
    points, masses = law["support"], law["masses"]
    check(kind in ("total", "margin") and type(points) is list and type(masses) is list
          and 0 < len(points) == len(masses) and all(type(x) is int for x in points)
          and sorted(set(points)) == points and all(probability(x) and x > 0 for x in masses)
          and abs(math.fsum(masses)-1) <= 1e-10
          and (points[0] > 0 if kind == "total" else 0 not in points), "NATIVE_PMF_DOMAIN")


def settle(law, market, line):
    """Mass at the posted spread or total pushes. Compare the two decisive outcomes."""
    total = market == "TOTAL"
    check(market in ("TOTAL", "ATS") and type(line) in (int, float) and math.isfinite(line),
          "NATIVE_LINE")
    validate_pmf(law, "total" if total else "margin")
    threshold = line if total else -line
    outcomes = list(zip(law["support"], law["masses"], strict=True))
    up = math.fsum(p for x, p in outcomes if x > threshold)
    down = math.fsum(p for x, p in outcomes if x < threshold)
    push = math.fsum(p for x, p in outcomes if x == threshold)
    check(up + down > 0, "NO_DECISIVE_DRAWS")
    a, b = ("over", "under") if total else ("home", "away")
    return dict(method="NATIVE_DISCRETE_PMF", push=push, model={a:up/(up+down), b:down/(up+down)})


def college(card, row, load):
    """Verify both the archived analytical distributions and their simulation witness."""
    x = row["model_input_snapshot"]
    check(card["schema"] == "sports.cbb.shadow_card.v1" and card["market_input"] is False
          and card["canonical_registration"] is False and card["official_release_eligible"] is False
          and card["action_authority"] is False and row["qualification"] == "NO_PICK"
          and row["model_id"] == card["model"]["model_id"] == CBB and x["d1"] is True
          and row["source_status"] == "STATUS_SCHEDULED", "CBB_NATIVE_SCOPE")
    check(digest(card["model"]) == row["model_state_config_hash"]
          and digest(x) == row["input_snapshot_hash"]
          and re.fullmatch("[a-f0-9]{64}", row["distribution_input_sha256"]), "CBB_INPUT_BINDING")
    check(x["id"].isdigit() and row["event_id"] == "CBB:" + x["id"]
          and row["simulation"]["file"] == x["id"] + ".npz"
          and x["h"] != x["a"] and x["hn"] == row["home_team"] and x["an"] == row["away_team"]
          and clock(x["utc"]) == clock(row["start_time_utc"])
          and clock(card["generated_at_utc"]) < clock(row["pregame_cutoff_utc"]) <= clock(x["utc"]),
          "CBB_NATIVE_IDENTITY")
    g = dict(id=x["id"], hid=x["h"], aid=x["a"], neutral=x["neutral"], start=x["utc"])
    home, away, sim = native.cbb(g, row, load)
    check(sim["n"] == 100000 and np.all(home >= 0) and np.all(away >= 0), "CBB_DRAWS")
    laws = row["distributions"]
    h, a = home.astype(np.int64), away.astype(np.int64)
    for kind, values in (("margin", h-a), ("total", h+a)):
        validate_pmf(laws[kind], kind)
        check(set(np.unique(values)) <= set(laws[kind]["support"]), "CBB_DRAW_SUPPORT")
    m = laws["margin"]
    win = math.fsum(v for x,v in zip(m["support"],m["masses"]) if x > 0)
    check(probability(row["p_home_win"]) and abs(win-row["p_home_win"]) < 1e-10, "CBB_WIN_MASS")
    return dict(model_p_home=row["p_home_win"], native_marginals=laws,
                native_law_sha256=digest(laws), native_witness_sha256=sim["sha256"])


def quarterback(card, row, load):
    """The selected binary QB head is conditional on a decisive game. Never use it for ATS/totals."""
    check(row["model_id"] == QB and row["diagnostics"]["market_input"] is False
          and row["action_status"] == "SHADOW_ONLY" and row["dose"] == 0, "NFL_NATIVE_SCOPE")
    a,h = row["away_team"],row["home_team"]
    key = row["event_id"]
    check(re.fullmatch(r"[0-9]{4}_[0-9]{2}_[A-Z]+_[A-Z]+", key) and key.endswith("_"+a+"_"+h)
          and a != h and row["model_winner"] in (a,h), "NFL_NATIVE_IDENTITY")
    sim = row["simulation"]["binary"]
    raw = load("card/draws/"+key+"/winner_draws.npy")
    flags = np.load(io.BytesIO(raw), allow_pickle=False)
    check(flags.dtype.kind in "iub" and sim["scope"].startswith("BINARY_NON_TIE")
          and flags.shape == (sim["count"],) and sim["count"] == card["simulation_count"] > 0
          and np.isin(flags,[0,1]).all() and native.sha(flags.tobytes()) == sim["sha256"]
          and float(flags.mean()) == sim["home_win_probability"], "NFL_NATIVE_BINARY")
    p = row["grading"]["analytic_p_home"]
    picked_home = row["model_winner"] == h
    check(probability(p) and p == row["qb_home_probability"]
          and abs((p if picked_home else 1-p)-row["model_p"]) <= 1e-10
          and abs((flags.mean() if picked_home else 1-flags.mean())-row["sim_p"]) <= 1e-10,
          "NFL_WIN_BINDING")
    return dict(home=NFL[native.team(h)], away=NFL[native.team(a)], model_p_home=p,
                qb_decisive_only=True, native_witness_sha256=sim["sha256"])


def quote_id(row):
    """One physical observation can be evaluated against multiple forecasts."""
    return (row.get("league"),row["provider"],row.get("source_sha256"),
            row.get("provider_event_id") or row["event_id"],row["operator"],row["kind"],
            row["period"],row["market"],row.get("line"),tuple(sorted(row.get("american",{}).items())),
            row.get("captured_at"))
