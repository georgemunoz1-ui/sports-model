"""Research-only numerical sensitivity seats; not independent forecasts."""
import math
from statistics import median
from statistics import NormalDist

def probability(x):
    x = float(x)
    if not math.isfinite(x) or not 0 <= x <= 1:
        raise ValueError("invalid probability")
    return x

def reconstruct(center, low, high, line, scale=1.0):
    center, low, high, line = map(float, (center, low, high, line))
    if not all(map(math.isfinite, (center, low, high, line))) or not low < high:
        raise ValueError("invalid distribution")
    sigma = (high-low)/(2*NormalDist().inv_cdf(.9))*scale
    d = NormalDist(center, sigma)
    return 1-d.cdf(line), [d.inv_cdf(p) for p in (.1,.5,.9)]

def run_seats(row):
    """Return market-blind sensitivity results, refusing missing inputs."""
    if row.get("status") != "FORECAST_GENERATED":
        return {"status":"HOLD","reason":"no admitted native forecast"}
    m = float(row["home_score"])-float(row["away_score"])
    t = float(row["home_score"])+float(row["away_score"])
    spread, total = -float(row["home_spread"]), float(row["market_total"])
    seats = {"control": {"ml":probability(row["home_win"]), "ats":probability(row["ats_win"]), "over":probability(row["total_win"])}}
    for name, center, scale in (("distribution",m,1),("uncertainty",m,1.3),("challenger",float(row["shadow_margin"]),1)):
        ml, mp = reconstruct(center,row["margin_p10"],row["margin_p90"],0,scale)
        ats,_ = reconstruct(center,row["margin_p10"],row["margin_p90"],spread,scale)
        over,tp = reconstruct(t,row["total_p10"],row["total_p90"],total,scale)
        seats[name] = dict(ml=probability(row["shadow_home_win"]) if name=="challenger" else ml,ats=ats,over=over,margin_percentiles=mp,total_percentiles=tp)
    values = {k:[s[k] for s in seats.values()] for k in ("ml","ats","over")}
    return {"status":"RESEARCH_ONLY","fresh_inference":False,"independent":False,"market_overlay":"OFF","release":"RED_HOLD","action":"ACTION_OFF","official_units":0,"seats":seats,"median":{k:median(v) for k,v in values.items()},"disagreement":{k:max(v)-min(v) for k,v in values.items()}}
