"""Historical annual QB residual/integer laws and fitted combined-arm margin CDF.

The source extract retains original combined OOF controls, prior-year tie
frequencies, and archived diagnostics used only for replay verification.
The combined CDF's expectation is a distribution moment. Its scope is a
full-game margin overlay, so it supplies no independent NFL winner/total.
"""
import csv
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from models.nfl.contextual import qb_margin as qb, qb_margin_calibration as integer, spread_calibration as spread
from pipelines.cards import nfl_historical_benchmark as archive
from research import form_matchup_nfl as nfl, form_matchup_nfl_fusion as fusion

BASELINE_ID = qb.MODEL_ID
ALTERNATE_IDS = (integer.MODEL_ID,spread.MODEL_ID)
EVAL_SEASONS = ("2025",)
RATE_DESCRIPTION = (nfl.RATE_DESCRIPTION + " The two QB laws use prior-season residuals and preserve "
                    "the parent decisive winner mass. The combined-arm CDF supplies its own implied point margin only.")
PRICE_DESCRIPTION = nfl.PRICE_DESCRIPTION
SETTLEMENT_HELD = {"ats": "Diagnostic distribution moments, with historical integer-push calibration under hold.",
                   "total": "No total head on these margin laws."}
UNAVAILABLE_MODELS = {
    "nfl.margin.full_support.research.ad4017ccf0663e24": "Deployment fit used every 2019–2025 game. It cannot enter this earlier holdout. Individual 2026 examples have no comparable season-long outcome cohort.",
    "nfl.margin.full_support.research.96c5a8cb7e9970e7": "Distinct prior-through-2022 fit is identified, but its evaluated model bytes and per-event laws were absent from the recovered NFL artifacts.",
    "nfl.margin.empirical.research.a1dc272255961bd9": "Matched reference for the distinct full-support experiment has no recovered frozen fold law or per-game native control here."
}
ROOT = archive.ROOT
EXTRACT = "data/research/form_matchup/nfl_margin_replay.json.gz"
CAL = integer.DATA / "fit_01/evaluation.json"
CDF = ROOT/"data/nfl/spread_calibration_v1/fit_01/model.json"
SOURCES = {
    fusion.HISTORY: fusion.SOURCES[fusion.HISTORY],
    archive.SCHEDULE.relative_to(ROOT).as_posix():archive.SCHEDULE_SHA,
    archive.OOF.relative_to(ROOT).as_posix():archive.OOF_SHA,
    CAL.relative_to(ROOT).as_posix():"5b99b48b0307c1bdf897701891d3eaba4f33909bda532e6dcf6d5cda2f358ac1",
    CDF.relative_to(ROOT).as_posix():"ce5aec85713abe3f44004d9e7c8b9be24390af7624908c5d35d8ff548d8ed7c2",
    EXTRACT:"8b79edc49e168a8f585630dbb4aa6dac517e7d38e6e99d5230776bd190e5049f",
}


def rebuild(residual_zip, integer_zip, combined_zip, output):
    def member(z, name, h):
        raw=z.read(name)
        if sha256(raw).hexdigest()!=h: raise ValueError("unrecognized fitted-evidence source")
        return raw

    checks = {}
    for src, name, digest, tag in (
        (residual_zip,"training_evidence/evaluation_rows.json","ea56c08e0b0b96295dead562e1d71e331e75858cceb30579fbf74fd8ee678f56","residual"),
        (integer_zip,"detailed_evaluation/evaluation_rows.json","0ae5846524ac20f455f67a89b21aa39dfffb7b7042159af47fdbe6c508a0b502","integer"),
    ):
        with ZipFile(src) as z:
            for r in json.loads(member(z,name,digest)):
                if int(r["season"])>=2023:
                    if int(r.get("max_residual_season",r.get("max_history_season")))>=int(r["season"]):
                        raise ValueError("ineligible annual fit")
                    checks.setdefault(r["game_id"],{})[tag]=[r["mean_error"],r["p_tie"]]
    with ZipFile(combined_zip) as z:
        oof = member(z,"source_oof_predictions.csv","cb11bb530bb7d8149e0fbae8f6d6cc1775f6879ab157051e3c86dff525092510")
        before = member(z,"source_features.csv","4e85683269768322d50d00966d432c37d4179d95bac76cd41fa5933d94ff4e5b")
        audit = member(z,"evaluation_rows.csv","2ecd2f200999fb7dc804e4c283f23f1f991c41c0bfc9c3ce78579eee9cf3c7ce")
    reader = lambda raw: list(csv.DictReader(io.StringIO(raw.decode())))
    combined = [{k:r[k] for k in ("game_id","season","home_margin","total_points","p_home","pred_margin","pred_total")}
                for r in reader(oof) if r["arm"]=="combined"]
    histories = reader(before)
    tie = {}
    for year in (2023,2024,2025):
        prior=[r for r in histories if int(r["season"])<year and r["home_margin"]]
        tie[year]=(sum(float(r["home_margin"])==0 for r in prior)+.5)/(len(prior)+1)
    for r in reader(audit):
        s=int(r["season"])
        if int(r["residual_max_season"])>=s or abs(tie[s]-float(r["tie_rate_prior"]))>1e-12:
            raise ValueError("prior tie history disagrees with archived control")
        checks[r["game_id"]]["cdf"]=[float(r[k]) for k in ("home_handicap","cdf_below","cdf_at")]
    if len(checks)!=816 or any(set(c)!={"residual","integer","cdf"} for c in checks.values()):
        raise ValueError("incomplete NFL comparison census")
    material={"combined_oof":combined,"prior_tie_rate":tie,"verification_only":checks}
    Path(output).write_bytes(gzip.compress(json.dumps(material,separators=(",",":"),sort_keys=True).encode(),mtime=0))


def _read(path):
    raw=path.read_bytes()
    if sha256(raw).hexdigest()!=SOURCES[path.relative_to(ROOT).as_posix()]: raise ValueError("NFL input drift")
    return raw


def _point(margins,weights):
    decisive=float(weights[margins!=0].sum())
    return {"p":float(weights[margins>0].sum())/decisive,"margin":float(margins@weights),"total":None}


def load():
    # Native fold reconstruction runs only on a hosted research worker.
    games = nfl._adapt(archive._verified_csv(archive.SCHEDULE,archive.SCHEDULE_SHA), [])
    qrows=archive._verified_csv(archive.OOF,archive.OOF_SHA)
    evidence=json.loads(gzip.decompress(_read(ROOT/EXTRACT)))
    combined=evidence["combined_oof"]
    for rows in (qrows,combined):
        for r in rows:
            r["season"]=int(r["season"])
            for k in ("home_margin","total_points","pred_total","pred_margin","p_home"):
                r[k]=float(r[k])
    cal=json.loads(_read(CAL))["outer_calibrations"]
    cdf=json.loads(_read(CDF))
    if cdf["model_id"]!=spread.MODEL_ID or cdf["fit_seasons"]!=[2020,2021,2022]: raise ValueError("incorrect CDF source")
    results={}
    for year in (2023,2024,2025):
        qprior=sorted([r for r in qrows if r["season"]<year],key=lambda r:(r["season"],int(r["week"]),r["game_id"]))
        residual=qb.fit_residuals(qprior,before_season=year)
        history=integer.fit_integer_history(qprior,before_season=year)
        annual=cal[str(year)]
        if annual["max_season"]>=year or annual["before_season"]!=year: raise ValueError("future calibrated fit")
        prior=[r for r in combined if r["season"]<year]
        pairs=np.asarray([((r["home_margin"]+r["total_points"]-r["pred_margin"]-r["pred_total"])/2,
                           (r["total_points"]-r["home_margin"]-r["pred_total"]+r["pred_margin"])/2) for r in prior])
        qbset={r["game_id"]:r for r in qrows if r["season"]==year}
        for c in (r for r in combined if r["season"]==year):
            eid=c["game_id"]; q=qbset[eid]
            s0,w0=qb.kernel(q["pred_margin"],q["p_home"],residual)
            s1,w1,_=integer.integer_kernel(q["pred_margin"],q["p_home"],history)
            sb,wb=integer.blend(s0,w0,s1,w1,annual["alpha"])
            sc,wc=spread.exact_kernel_margin(c["pred_margin"],c["pred_total"],c["p_home"],pairs,evidence["prior_tie_rate"][str(year)])
            ss,ww=spread.calibrated_distribution(sc,wc,cdf["intercept"],cdf["slope"])
            primary=_point(s0,w0)
            blend=_point(sb,wb)
            fixed={"p":None,"margin":float(ss@ww),"total":None}
            # Readback diagnostics enter after all projections are fixed.
            check=evidence["verification_only"][eid]
            bounds=spread.cdf_bounds(sc,wc,check["cdf"][0])
            if not np.allclose(bounds,check["cdf"][1:],rtol=0,atol=1e-9):
                raise ValueError("historical combined kernel replay failure: "+eid)
            for tag,pred,x,w in (("residual",primary,s0,w0),("integer",blend,sb,wb)):
                if not np.allclose([pred["margin"]-q["home_margin"],float(w[x==0].sum())],check[tag],rtol=0,atol=1e-9):
                    raise ValueError("historical QB margin replay failure: "+eid)
            results[eid]=(q,primary,{integer.MODEL_ID:blend,spread.MODEL_ID:fixed})
    if len(results)!=len(games): raise ValueError("unmatched NFL margin event")
    for g in games:
        q,p,models=results[g["event_id"]]
        if q["home_margin"]!=g["home_score"]-g["away_score"] or q["total_points"]!=g["home_score"]+g["away_score"]:
            raise ValueError("NFL margin event identity mismatch")
        g.update(base_p=p["p"],base_margin=p["margin"],base_total=None,models=models)
    warmup = [fusion._warmup(row) for row in fusion._records(fusion.HISTORY)
              if row["season"] in ("2021", "2022") and row["game_type"] == "REG"]
    if len(warmup) != 543:
        raise ValueError("NFL margin warm-up census mismatch")
    return sorted(warmup + games, key=lambda g: (g["date"], g["event_id"]))
