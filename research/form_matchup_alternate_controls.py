"""Recover alternate October NBA and September NFL controls from the original archives."""
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

from pipelines.cards.close_benchmark_source import NBA_COMPONENTS, NBA_MODELS

ROOT = Path(__file__).resolve().parents[1]
DATA = Path("data/research/form_matchup")
COLS = ("event_id", "model", "home_score", "away_score", "p", "margin", "total")
NFL_ARMS = ("base", "availability", "travel", "combined")
NFL_IDS = tuple(f"nfl.integrated_context.{a}.v1.research" for a in NFL_ARMS)


def _pinned(raw, expected):
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("alternate control input digest mismatch")
    return raw


def rebuild(league, source, dest):
    records = []
    if league == "nfl":
        provenance = json.loads((ROOT / "data/nfl/qb_margin_v1/acquisition.json").read_bytes())
        raw = _pinned(source.read_bytes(), provenance["archive_sha256"])
        with ZipFile(io.BytesIO(raw)) as z:
            csv_bytes = _pinned(z.read("evaluation/oof_predictions.csv"), provenance["extracted"]["oof_predictions.csv"])
        for r in csv.DictReader(io.StringIO(csv_bytes.decode())):
            if r["season"] not in ("2023","2024","2025") or r["arm"] not in NFL_ARMS:
                continue
            m,t = float(r["home_margin"]),float(r["total_points"])
            records.append((r["game_id"], NFL_IDS[NFL_ARMS.index(r["arm"])], (t+m)/2, (t-m)/2,
                            r["p_home"],r["pred_margin"],r["pred_total"]))
    elif league == "nba":
        for stage, model_id in zip(("eff", "joint"), NBA_MODELS[1:]):
            name, digest = NBA_COMPONENTS[stage]
            for r in json.loads(_pinned((source/name).read_bytes(),digest)):
                c = r["challenger"]
                if (c["model_id"] != model_id or c["event_id"] != r["event_id"]
                        or c["market_features_used"] is not False):
                    raise ValueError("invalid NBA challenger or market identity")
                m,t = r["actual_home_margin"],r["actual_total"]
                records.append((r["event_id"], model_id, (t+m)/2,(t-m)/2,c["p_home"],c["home_margin"],c["total"]))
    else:
        raise ValueError("unsupported archive")
    buf = io.StringIO()
    writer = csv.writer(buf,lineterminator="\n")
    writer.writerow(COLS)
    writer.writerows(sorted(records))
    dest.write_bytes(gzip.compress(buf.getvalue().encode(),mtime=0))


def attach(games, source, digest, expected_models):
    by_id = {g["event_id"]:g for g in games}
    text = gzip.decompress(_pinned((ROOT/source).read_bytes(),digest)).decode()
    models = set()
    for r in csv.DictReader(io.StringIO(text)):
        g = by_id[r["event_id"]]
        mid = r["model"]
        if (mid not in expected_models or mid in g.setdefault("models",{})
                or (g["home_score"],g["away_score"]) != (float(r["home_score"]),float(r["away_score"]))):
            raise ValueError("alternate control failed exact event/score/model binding")
        models.add(mid)
        g["models"][mid] = {key:float(r[key]) for key in ("p","margin","total")}
    if models != set(expected_models):
        raise ValueError("alternate control population changed")
    return games
