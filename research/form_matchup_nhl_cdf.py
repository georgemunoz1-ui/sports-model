"""NHL frozen margin CDF, February-break retrospective within its first OOS season."""
import csv
from datetime import datetime, timedelta
import gzip
import io
import json
from zoneinfo import ZoneInfo

from research import form_matchup_goal_sports as source
from research import form_matchup_nhl as initial

BASELINE_ID = "nhl.margin.empirical.research.ce191ef893a5dd16.cdf.971cd24841edf05d"
EVAL_SEASONS = ("2026-after-February-break",)
EVAL_WINDOWS = {EVAL_SEASONS[0]: ("2026-02-15", "2026-06-30")}
RATE_DESCRIPTION = initial.RATE_DESCRIPTION + (" The CDF calibration froze at the first 2025–26 game. "
    "Only that season supplies original calibrated pregame laws. Adjustments fit on games before the February break "
    "and are evaluated on games after the break. The cutoff falls in the league schedule break.")
PRICE_DESCRIPTION = initial.PRICE_DESCRIPTION
SOURCES = {k:v for k,v in initial.SOURCES.items()
           if "total_" not in k and not k.endswith(("margin_conditional_scale.json", "parent.json"))}
CDF_FILE = source.REPLAY / "nhl/margin_cdf.json"
SOURCES[CDF_FILE.relative_to(source.ROOT).as_posix()] = json.loads(
    source.read_pinned(source.REPLAY / "manifest.json",source.MANIFEST_SHA))["nhl/margin_cdf.json"]


def load():
    def pinned(p):
        return source.read_pinned(p,SOURCES[p.relative_to(source.ROOT).as_posix()])

    base = source.REPLAY / "nhl"
    groups = json.loads(gzip.decompress(pinned(base/"margin_frozen_distributions.json.gz")))
    native = source.cohort(pinned(base/"margin_cohort.json.gz"),initial.BASELINE_ID,"nhl","margin")
    reference = {r["distribution"]["provenance"]["event_id"]:r["distribution"]["distribution_sha256"] for r in groups[0]}
    calibration = json.loads(pinned(CDF_FILE))
    if calibration["model_id"] != BASELINE_ID or calibration["status"] != "FITTED_RESEARCH_NOT_VALIDATED":
        raise ValueError("unavailable NHL CDF calibrator")
    forecast = {}
    for r in groups[2]:
        law = r["distribution"]
        proof = law["provenance"]
        eid = proof["event_id"]
        stage, original = native[eid]
        if (eid in forecast or stage != "evaluation" or law["model_id"] != BASELINE_ID
                or law["settlement"] != source.SETTLEMENT["nhl"] or law["product"] != "margin"
                or proof["calibration_artifact_sha256"] != calibration["artifact_sha256"]
                or proof["uncalibrated_distribution_sha256"] != reference[eid]
                or proof["parent_forecast_sha256"] != original["forecast_sha256"]
                or proof["cutoff"] != original["forecast_cutoff"] or r["start_time_utc"] != original["start_time_utc"]
                or r["observed"] != original["observed"]):
            raise ValueError("mismatched calibrated distribution or native cohort")
        support, mass = source.discrete.validate(law)
        if float(mass[support==0].sum()) != 0.0:
            raise ValueError("final-game NHL margin law gave positive mass to a tie")
        forecast[eid] = (float(mass[support>0].sum()), float(support@mass))
    schedule = source.schedule(pinned(source.SOURCE/"nhl_oct07_history.csv.gz"))
    if set(forecast) != {r["event_id"] for r in schedule if r["season"] == 2026}:
        raise ValueError("missing CDF controls on expected 2025–26 games")
    market = {r["event_id"]:r for r in csv.DictReader(io.StringIO(gzip.decompress(
        pinned(source.SOURCE/"nhl_quoted_events.csv.gz")).decode()))}
    games = []
    for r in schedule:
        eid = r["event_id"]
        start = datetime.fromisoformat(r["start_time_utc"])
        bound = min(start.replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=1), start-timedelta(hours=49))
        p, margin = forecast.get(eid,(None,None))
        out = dict(event_id=eid,season=str(r["season"]),date=start.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat(),
                   home=r["home_id"],away=r["away_id"],home_score=r["home_score"],away_score=r["away_score"],
                   home_rate=r["home_score"],away_rate=r["away_score"],start_utc=start.isoformat(),history_before_utc=bound.isoformat(),
                   base_p=p,base_margin=margin,base_total=None,home_ml=None,away_ml=None,home_spread=None,total_line=None)
        out.update({k:float(v) for k,v in market.get(eid,{}).items() if k!="event_id" and v})
        games.append(out)
    return games
