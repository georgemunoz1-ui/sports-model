"""Exact October 7 fixed-parent inputs and control bindings for NHL and MLS.

The four Sports-Model-History-2026-10-07 ZIPs contain archived ESPN season
schedules. Each raw member used here is pinned by its pre-existing parent
receipt. Rebuild with rebuild_history(league, archive_paths, output_path).
"""
from collections import Counter
import csv
from datetime import datetime, timedelta
import gzip
from hashlib import sha256
import io
import json
import math
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from models.common import discrete_research as discrete
from models.common.discrete_research import digest
from models.current.baseline import probabilities
from models.current.linear import predict

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data/research/form_matchup"
REPLAY = ROOT / "data/research/distribution_replay_20261007"
MANIFEST_SHA = "01488d586367af565e278ca11dcc6d81f182563b55d6de6cdd5a692f9a58e5b2"
HISTORY_FIELDS = ("event_id", "season", "start_time_utc", "neutral_site", "home_id", "away_id",
                  "home_team", "away_team", "home_score", "away_score")
SETTLEMENT = {"cfb": "FULL_GAME_OT", "nba": "FULL_GAME_OT", "nhl": "FULL_GAME_OT_SO_PLUS_ONE", "mls": "REGULATION_90_STOPPAGE"}


def read_pinned(path, checksum):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != checksum:
        raise ValueError(f"source digest mismatch: {path.name}")
    return raw


def source_pins(league, history_hash, price_hash=None):
    manifest_path = REPLAY / "manifest.json"
    manifest = json.loads(read_pinned(manifest_path, MANIFEST_SHA))
    portable_path = REPLAY / "portable_replay_manifest.json"
    portable_hash = "5b2749f86815584c714141dbca364c4214f3b001143bcf4bce398eff4a6fe8c9"
    portable = json.loads(read_pinned(portable_path, portable_hash))
    manifest.update(portable["files"])
    files = ["parent.json"]
    for head in ("margin", "total"):
        files.extend(head + suffix for suffix in ("_cohort.json.gz", "_empirical.json", "_conditional_scale.json",
                                                  "_frozen_distributions.json.gz"))
    paths = {REPLAY / f"{league}/{filename}": manifest[f"{league}/{filename}"] for filename in files}
    paths.update({SOURCE / f"{league}_oct07_history.csv.gz": history_hash,
                  manifest_path: MANIFEST_SHA, portable_path: portable_hash})
    if price_hash is not None:
        paths[SOURCE / f"{league}_quoted_events.csv.gz"] = price_hash
    return {path.relative_to(ROOT).as_posix(): hash_ for path, hash_ in paths.items()}


def rebuild_history(league, archives, output):
    from scripts.prepare_initial_baselines import parse
    parent = json.loads((REPLAY / league / "parent.json").read_bytes())
    source = parent["source"]
    receipts = {r["raw_sha256"]: r for r in source["source_receipts"]}
    missing = set(receipts)
    games, copies = {}, Counter()
    for archive in archives:
        with ZipFile(archive) as z:
            for name in z.namelist():
                raw = z.read(name)
                hash_ = sha256(raw).hexdigest()
                if hash_ not in missing:
                    continue
                missing.remove(hash_)
                for event in json.loads(raw)["events"]:
                    game = parse(event, league, historical=True)
                    if game is None or not game["final"]:
                        continue
                    eid = game["event_id"]
                    if eid in games and games[eid] != game:
                        raise ValueError(f"conflicting provider copies: {eid}")
                    games[eid] = game
                    copies[eid] += 1
    counts = {str(k): v for k, v in Counter(copies.values()).items()}
    if missing or counts != source["provider_copy_counts"]:
        raise ValueError("incomplete or mismatched source receipt census")
    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=HISTORY_FIELDS, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(sorted(games.values(), key=lambda g: (g["start_time_utc"], g["event_id"])))
    output.write_bytes(gzip.compress(stream.getvalue().encode(), mtime=0))


def schedule(raw):
    rows = list(csv.DictReader(io.StringIO(gzip.decompress(raw).decode())))
    if len({r["event_id"] for r in rows}) != len(rows):
        raise ValueError("duplicate native game")
    for r in rows:
        for key in ("season", "home_score", "away_score"):
            r[key] = int(r[key])
        if r["neutral_site"] not in ("True", "False"):
            raise ValueError("invalid venue flag")
        r["neutral_site"] = r["neutral_site"] == "True"
    return rows


def cohort(raw, model_id, league, product):
    groups = json.loads(gzip.decompress(raw))
    result = {}
    if set(groups) != {"residual", "calibration", "evaluation"}:
        raise ValueError("missing archived cohort")
    for group, rows in groups.items():
        for row in rows:
            eid = row["event_id"]
            if (eid in result or row["product"] != product or row["league"] != league
                    or row["settlement"] != SETTLEMENT[league] or row["parent_model_id"] != model_id
                    or row["market_input"] is not False or row["prediction_kind"] != "CHRONOLOGICAL_OUT_OF_TIME"
                    or row["historical_availability_proven"] is not False):
                raise ValueError("archived cohort identity conflict")
            result[eid] = (group, row)
    return result


def distribution_controls(league, heads, pinned):
    """Fit period is the native residual season; only later rows may enter.

    The latest season consumes the actual frozen law. Earlier calibration
    cases use the existing already-fitted artifact and original inference.
    """
    by_event = {}
    for head in heads:
        base = REPLAY / league
        frozen = json.loads(gzip.decompress(pinned(base / (head + "_frozen_distributions.json.gz"))))
        for variant, saved_group in zip(("empirical", "conditional_scale"), frozen[:2], strict=True):
            fitted = json.loads(pinned(base / (head + "_" + variant + ".json")))
            saved = {r["distribution"]["provenance"]["event_id"]: r for r in saved_group}
            expected = {eid for eid, (phase, _) in heads[head].items() if phase == "evaluation"}
            if set(saved) != expected or len(saved) != len(saved_group):
                raise ValueError("frozen distribution census mismatch")
            for eid, (phase, row) in heads[head].items():
                if phase == "residual":
                    continue
                if phase == "evaluation":
                    law = saved[eid]["distribution"]
                    if (saved[eid]["observed"] != row["observed"] or saved[eid]["start_time_utc"] != row["start_time_utc"]
                            or law["provenance"]["parent_forecast_sha256"] != row["forecast_sha256"]
                            or law["provenance"]["cutoff"] != row["forecast_cutoff"]):
                        raise ValueError("unbound frozen distribution")
                else:
                    law = discrete.predict(fitted, mean=row["predicted_mean"], event_id=eid,
                                           cutoff=row["forecast_cutoff"], parent_model_id=row["parent_model_id"],
                                           information_set=row["information_set"], parent_forecast_sha256=row["forecast_sha256"],
                                           scale_features=row["scale_features"])
                if (law["model_id"] != fitted["model_id"] or law["settlement"] != SETTLEMENT[league]
                        or law["provenance"]["fitted_artifact_sha256"] != fitted["artifact_sha256"]):
                    raise ValueError("distribution identity mismatch")
                x, mass = discrete.validate(law)
                control = {"p": None, "draw_p": None, "margin": None, "total": None}
                control[head] = float(x @ mass)
                if head == "margin":
                    draw = float(mass[x == 0].sum())
                    if league == "mls" or (league != "cfb" and draw == 0):
                        control["p"] = float(mass[x > 0].sum())
                    if league == "mls":
                        control["draw_p"] = draw
                by_event.setdefault(eid, {})[fitted["model_id"]] = control
    return by_event


def load(league, model_id, pins):
    # This function runs numeric inference; invoke only in the hosted research job.
    from scripts.prepare_initial_baselines import causal_rows

    def pinned(path):
        return read_pinned(path, pins[path.relative_to(ROOT).as_posix()])

    parent = json.loads(pinned(REPLAY / league / "parent.json"))
    history = schedule(pinned(SOURCE / f"{league}_oct07_history.csv.gz"))
    quote_path = SOURCE / f"{league}_quoted_events.csv.gz"
    quotes = (list(csv.DictReader(io.StringIO(gzip.decompress(pinned(quote_path)).decode())))
              if quote_path.relative_to(ROOT).as_posix() in pins else [])
    market = {r["event_id"]: r for r in quotes}
    if len(market) != len(quotes):
        raise ValueError("duplicate price record")
    heads = {head: cohort(pinned(REPLAY / league / (head + "_cohort.json.gz")), model_id, league, head)
             for head in ("margin", "total")}
    if parent["model_id"] != model_id or heads["margin"].keys() != heads["total"].keys():
        raise ValueError("mismatched archived parent identity")
    children = distribution_controls(league, heads, pinned)
    controls = set(heads["margin"])
    if controls - {g["event_id"] for g in history} or set(market) - controls:
        raise ValueError("unmatched native identity")
    features, _, _ = causal_rows(history, parent["source"]["prior"], history[-1]["start_time_utc"])
    result = []
    for g, vector in features:
        eid = g["event_id"]
        start = datetime.fromisoformat(g["start_time_utc"])
        # Parent state excludes the previous UTC day. The research archive also
        # declares a 48h assumed result lag and a cutoff one hour before start.
        cutoff = min(start.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1),
                     start - timedelta(hours=49))
        out = dict(event_id=eid, season=str(g["season"]), date=start.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat(),
                   home=g["home_id"], away=g["away_id"], home_team=g["home_team"], away_team=g["away_team"],
                   home_score=g["home_score"], away_score=g["away_score"], home_rate=g["home_score"], away_rate=g["away_score"],
                   start_utc=start.isoformat(), history_before_utc=cutoff.isoformat(),
                   base_p=None, base_draw_p=None, base_margin=None, base_total=None, models=children.get(eid, {}),
                   home_ml=None, away_ml=None, home_spread=None, total_line=None)
        if eid in controls:
            fitted = parent["fitted"]
            for head in heads:
                split, row = heads[head][eid]
                truth = g["home_score"] + (1 if head == "total" else -1) * g["away_score"]
                normalized = [float(v) if math.isfinite(v) else None for v in vector]
                bound = digest(dict(game=eid, features=normalized, parent=fitted, predicted_mean=row["predicted_mean"]))
                if (row["forecast_sha256"] != bound or truth != row["observed"]
                        or row["start_time_utc"] != g["start_time_utc"]
                        or {"residual": 2024, "calibration": 2025, "evaluation": 2026}[split] != g["season"]):
                    raise ValueError(f"frozen history, inputs or result mismatch: {eid}/{head}")
                out["base_" + head] = row["predicted_mean"]
            probs = probabilities(fitted, vector, league)
            out["base_p"] = probs[-1]
            if league == "mls":
                out["base_draw_p"] = probs[1]
            elif abs(predict(fitted["margin"], vector) - out["base_margin"]) > 1e-10:
                raise ValueError("native point head readback drift")
        q = market.get(eid, {})
        for field, value in q.items():
            if field != "event_id" and value:
                out[field] = float(value)
        result.append(out)
    return result
