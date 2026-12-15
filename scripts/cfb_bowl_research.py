"""Read-only hosted FBS research. Retain raw receipts, the default and separate research laws."""
import datetime as dt
import hashlib
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.capture_model_recovery import binary, save_json
from scripts.daily_card_workflow import verify_draws
from models.common.discrete_research import simulate
import numpy as np

OUT = Path("evidence")
SOURCE = OUT / "source"
PACKAGE = OUT / "packages/cfb/package.json"
CARD = OUT / "card/diagnostic_card.json"
DAY = "2026-12-15"
EVENT = "CFB:401874404"


def read(path):
    return json.loads(path.read_bytes())


def hashes(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def capture():
    now = dt.datetime.now(ZoneInfo("America/Los_Angeles"))
    if now.date().isoformat() != DAY:
        raise ValueError("LIVE_PACIFIC_DATE_REQUIRED")
    SOURCE.mkdir(parents=True, exist_ok=False)
    manifest = read(ROOT / "data/cfb/model/CFB_V2_ACQUISITION_MANIFEST.json")
    base = "https://raw.githubusercontent.com/sportsdataverse/cfbfastR-data/"
    specs = [(f["path"], base + manifest["source"]["commit"] + "/" + f["path"], f["sha256"])
             for f in manifest["files"]]
    specs.append(("cfb_current.parquet", base + "main/schedules/parquet/cfb_schedules_2026.parquet", None))
    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = list(pool.map(lambda spec: binary(SOURCE, spec), specs))
    save_json(SOURCE / "report.json", {"binary_sources": rows, "action_authority": False})
    save_json(SOURCE / "manifest.json", hashes(SOURCE))
    if any(row["status"] != "CAPTURED" for row in rows):
        raise ValueError("CFB_CAPTURE_INCOMPLETE")


def verify():
    package = read(PACKAGE)
    info = verify_draws(CARD, DAY, "cfb", package["model_id"])
    save_json(OUT / "native_verification.json", info)
    if EVENT not in info["verified_event_ids"]:
        raise ValueError("TARGET_PREGAME_FORECAST_REQUIRED")
    row, = [e for e in package["events"] if e["event_id"] == EVENT]
    if (row["home_team"], row["away_team"], row["neutral_site"], row["season_type"],
            row["provider_week"], row["start_time_utc"]) != (
            "North Texas", "Buffalo", True, "postseason", 1, "2026-12-16T02:00:00+00:00"):
        raise ValueError("CFB_TARGET_IDENTITY")
    print(info)


def margin():
    row, = [r for r in read(OUT / "card/forecast_review.json")["rows"] if r["event_id"] == EVENT]
    if row["timing"] != "PRE_START" or "margin" not in row["products"]:
        raise ValueError(row.get("distribution_unavailable", "NO_PREGAME_MARGIN"))
    values, meta = simulate(row["products"]["margin"], draws=150000)
    np.save(OUT / "margin_draws.npy", values, allow_pickle=False)
    save_json(OUT / "margin_simulation.json", dict(meta, event_id=EVENT))
    print(meta)


def seal():
    save_json(OUT / "run.json", {"run": os.environ["GITHUB_RUN_ID"], "attempt": os.environ["GITHUB_RUN_ATTEMPT"],
        "sha": os.environ["GITHUB_SHA"], "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "event": EVENT, "market_overlay": False, "official_units": 0, "action_authority": False,
        "publication_eligible": False, "registration_eligible": False, "qualification": "NO_PICK"})
    save_json(OUT / "manifest.json", hashes(OUT))


if __name__ == "__main__":
    {"capture": capture, "verify": verify, "margin": margin, "seal": seal}[sys.argv[1]]()
