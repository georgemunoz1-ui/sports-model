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
FIXTURES = {
    "CFB:401874403": ("Tulsa", "Kennesaw State", "2026-12-15T22:30:00+00:00"),
    "CFB:401874404": ("North Texas", "Buffalo", "2026-12-16T02:00:00+00:00"),
}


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
    if set(info["verified_event_ids"]) != set(FIXTURES):
        raise ValueError("BOTH_PREGAME_FORECASTS_REQUIRED")
    for event, (home, away, start) in FIXTURES.items():
        row, = [e for e in package["events"] if e["event_id"] == event]
        if (row["home_team"], row["away_team"], row["neutral_site"], row["season_type"],
                row["provider_week"], row["start_time_utc"]) != (
                home, away, True, "postseason", 1, start):
            raise ValueError("CFB_TARGET_IDENTITY:" + event)
    print(info)


def margin():
    review = read(OUT / "card/forecast_review.json")
    for event, (_, _, start) in FIXTURES.items():
        row, = [r for r in review["rows"] if r["event_id"] == event]
        if row["timing"] != "PRE_START" or "margin" not in row["products"]:
            raise ValueError(row.get("distribution_unavailable", "NO_PREGAME_MARGIN"))
        law = row["products"]["margin"]
        if law["provenance"]["event_id"] != event or law["settlement"] != "FULL_GAME_OT":
            raise ValueError("MARGIN_EVENT_OR_SETTLEMENT:" + event)
        values, meta = simulate(law, draws=150000)
        issued = dt.datetime.now(dt.timezone.utc)
        if issued >= dt.datetime.fromisoformat(start):
            raise ValueError("POST_START:" + event)
        folder = OUT / "margins" / event.replace(":", "_")
        folder.mkdir(parents=True, exist_ok=False)
        np.save(folder / "margin_draws.npy", values, allow_pickle=False)
        save_json(folder / "margin_simulation.json", dict(meta, event_id=event,
                  issued_at_utc=issued.isoformat(), distribution_sha256=law["distribution_sha256"]))
        print(event, meta)


def seal():
    save_json(OUT / "run.json", {"run": os.environ["GITHUB_RUN_ID"], "attempt": os.environ["GITHUB_RUN_ATTEMPT"],
        "sha": os.environ["GITHUB_SHA"], "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "events": list(FIXTURES), "market_overlay": False, "official_units": 0, "action_authority": False,
        "publication_eligible": False, "registration_eligible": False, "qualification": "NO_PICK"})
    save_json(OUT / "manifest.json", hashes(OUT))


if __name__ == "__main__":
    {"capture": capture, "verify": verify, "margin": margin, "seal": seal}[sys.argv[1]]()
