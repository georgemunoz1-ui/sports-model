"""NFL target-aligned ensemble and PR36 archived out-of-sample controls.

The study uses the ensemble's 2023–24 evaluation cohort, training the new
adjustments on 2023 games and evaluating on 2024. The schedule from 2021–22
supplies earlier team history. The three PR36 arms had no fitted total heads.
"""
import csv
from datetime import datetime
import gzip
from hashlib import sha256
import io
import json
import math
from pathlib import Path
from zipfile import ZipFile

from pipelines.cards import nfl_historical_benchmark as archive
from research import form_matchup_nfl as nfl
from research.nfl_fusion.ensemble import CANDIDATE_MAP

ROOT = archive.ROOT
HISTORY = "data/nfl/source/2026-09-03_nflverse_regular_games.csv"
PR36 = "data/research/candidate_methods_v1/verified_20260916/predictions.csv"
FUSION = "data/research/form_matchup/nfl_fusion_oos.csv.gz"
ZIP_SHA = "0b6ca579775632ffdb84c847b17c52b5420fcd8af65967e24dbc105916a2d983"
MEMBER_SHA = "5b69e111c508b9ce3581e12e3c84dc4a52900c1022ed3f8d4855d6acb72a6c08"
PACKED = "data/nfl/fusion_v1/ensemble_packed.json"
FITTED_SHA = "895713bf221737fbb6ab87ce62289bad672b9e2773aecd634aacb423d75038af"
BASELINE_ID = "nfl.target_aligned_ensemble.v1.research"
EVAL_SEASONS = ("2024",)
ALTERNATE_IDS = (*CANDIDATE_MAP.values(), "UNIFORM_AVAILABLE_COMPATIBLE_ARMS", "LEARNED_RAW")
SOURCES = {
    PACKED: "0472c57838f564c26c652fa1194c0e684c255180be97f21d9e3a6a4fea2f5636",
    HISTORY: "7ae62f72bd671365baeb214d06a4fc26353f10efc3e406544328660a8febf388",
    PR36: "211f41e14a6dc6f633fa4c49b262f00388b959700dccd1bba432a9fb3693a5e7",
    FUSION: "733d3fabea72f815d42f32f3a3de4ee61b6a35df2a8d4eb4f11fc2fa3a551c47",
    archive.SCHEDULE.relative_to(ROOT).as_posix(): archive.SCHEDULE_SHA,
}
RATE_DESCRIPTION = (nfl.RATE_DESCRIPTION + " The retained September 18 ensemble and PR36 controls are OOS, "
                    "calibrated through 2022 for the ensemble. Two earlier seasons supply L15 warm-up. The "
                    "unplayed 2022 Buffalo–Cincinnati game contributes no history.")
PRICE_DESCRIPTION = nfl.PRICE_DESCRIPTION


def rebuild(zip_path, output):
    """Exact archived output from hosted run 35382612110, artifact 10562806842."""
    raw = Path(zip_path).read_bytes()
    if sha256(raw).hexdigest() != ZIP_SHA:
        raise ValueError("unreviewed historical ensemble archive")
    with ZipFile(io.BytesIO(raw)) as z:
        contents = z.read("results/evaluation_predictions.csv")
        if (sha256(z.read("results/ensemble_model.json")).hexdigest() != FITTED_SHA or
                sha256(contents).hexdigest() != MEMBER_SHA or
                json.loads(z.read("results/result_manifest.json"))["evaluation_predictions.csv"] != MEMBER_SHA):
            raise ValueError("ensemble output member digest mismatch")
    Path(output).write_bytes(gzip.compress(contents, mtime=0))


def _records(path):
    raw = (ROOT/path).read_bytes()
    if sha256(raw).hexdigest() != SOURCES[path]:
        raise ValueError("unreviewed NFL input: " + str(path))
    if path.endswith(".gz"):
        raw = gzip.decompress(raw)
    return list(csv.DictReader(io.StringIO(raw.decode())))


def _prob(value):
    p = float(value)
    if not 0 < p < 1:
        raise ValueError("invalid NFL control probability")
    return p


def _warmup(row):
    away, home = row["away_team"], row["home_team"]
    kickoff = datetime.strptime(row["gameday"] + " " + row["gametime"], "%Y-%m-%d %H:%M")
    hs, vs = int(row["home_score"]), int(row["away_score"])
    return dict(event_id=row["game_id"], season=row["season"],
                date=kickoff.replace(tzinfo=archive.ET).astimezone(archive.PT).date().isoformat(),
                home=home, away=away, home_score=hs, away_score=vs, home_rate=hs, away_rate=vs,
                base_p=None, base_margin=None, base_total=None, models={},
                home_ml=None, away_ml=None, home_spread=None, total_line=None)


def load():
    raw = (ROOT/PACKED).read_bytes()
    binding = json.loads(raw)
    if (sha256(raw).hexdigest() != SOURCES[PACKED] or binding["model_id"] != BASELINE_ID
            or binding["parent_fitted_artifact_sha256"] != FITTED_SHA):
        raise ValueError("ensemble model identity drift")
    warmup = [_warmup(r) for r in _records(HISTORY) if r["season"] in ("2021","2022") and r["game_type"] == "REG"]
    records = [r for r in _records(archive.SCHEDULE.relative_to(ROOT).as_posix()) if r["season"] in ("2023","2024")]
    games = nfl._adapt(records, [])
    indexed = {r["event_id"]:r for r in games}
    if len(warmup) != 543 or len(indexed) != 544 or len({r["event_id"] for r in warmup}) != len(warmup):
        raise ValueError("NFL fusion study census mismatch")
    for row in _records(FUSION):
        g = indexed[row["game_id"]]
        m, t = g["home_score"]-g["away_score"], g["home_score"]+g["away_score"]
        if ("models" in g or g["home"] != row["home_team"] or g["away"] != row["away_team"]
                or row["season"] != g["season"] or int(row["week"]) != int(g["event_id"].split("_")[1])
                or m != float(row["home_margin"]) or t!=float(row["total_points"]) or m==0
                or float(row["home_win"])!=int(m>0)):
            raise ValueError("NFL fusion identity or outcome mismatch")
        margin,total = float(row["ensemble_margin"]),float(row["ensemble_total"])
        if not all(math.isfinite(v) for v in (margin,total)):
            raise ValueError("invalid ensemble point control")
        g.update(base_p=_prob(row["LEARNED_CALIBRATED"]),base_margin=margin,base_total=total,
                 models={label:{"p":_prob(row[label]),"margin":None,"total":None}
                         for label in ("UNIFORM_AVAILABLE_COMPATIBLE_ARMS","LEARNED_RAW")})
    for row in _records(PR36):
        if row["season"] not in ("2023","2024"):
            continue
        g = indexed[row["game_id"]]
        arm = CANDIDATE_MAP[row["arm"]]
        if (g["season"] != row["season"] or g["date"] != row["date"]
                or g["home_score"]-g["away_score"] != float(row["target_margin"]) or arm in g["models"]):
            raise ValueError("PR36 game/link/score identity mismatch")
        margin = float(row["predicted_margin"])
        if not math.isfinite(margin):
            raise ValueError("invalid PR36 margin")
        g["models"][arm] = {"p":_prob(row["p_home_calibrated"]),"margin":margin,"total":None}
    if any(set(g.get("models", {})) != set(ALTERNATE_IDS) for g in games):
        raise ValueError("unmatched historical ensemble or candidate control")
    return sorted(warmup + games,key=lambda g:(g["date"],g["event_id"]))
