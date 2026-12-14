"""Pass a dated CBB capture from a separate job to the offline native producer."""
import hashlib
import json
from pathlib import Path
from datetime import datetime, timedelta
import shutil
import re


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def restore(source, dest, day, expected, now):
    source = Path(source)
    if source.is_symlink() or any(p.is_symlink() or not p.is_file() for p in source.iterdir()):
        raise ValueError("CBB_SNAPSHOT_LAYOUT")
    manifest = source / "manifest.json"
    if not expected or digest(manifest) != expected:
        raise ValueError("CBB_SNAPSHOT_HASH")
    data = json.loads(manifest.read_bytes())
    captured = datetime.fromisoformat(data["captured_at_utc"])
    if data["date"] != day or not timedelta(0) <= now - captured <= timedelta(hours=6):
        raise ValueError("CBB_SNAPSHOT_DATE_OR_TTL")
    ref = json.loads((source / "history-ref.json").read_bytes())
    if (ref["source_manifest_sha256"] != expected or not re.fullmatch("[0-9a-f]{40}", ref["sha"])
            or ref.get("url") != "https://github.com/sportsdataverse/hoopR-mbb-data.git"
            or ref.get("ref") != "refs/heads/main"
            or not now - timedelta(hours=6) <= datetime.fromisoformat(ref["observed_at_utc"]) <= captured):
        raise ValueError("CBB_SNAPSHOT_REFERENCE")
    rows = data["entries"]
    files = {r["file"] for r in rows}
    if (not rows or len(files) != len(rows) or files & {"manifest.json", "history-ref.json"}
            or files | {"manifest.json", "history-ref.json"} != {p.name for p in source.iterdir()}):
        raise ValueError("CBB_SNAPSHOT_CENSUS")
    current = f"mbb_schedule_{data['season']}.parquet"
    if [r["url"] for r in rows if r["file"] == current and r["kind"] == "history"] != [
            f"https://raw.githubusercontent.com/sportsdataverse/hoopR-mbb-data/{ref['sha']}/mbb/schedules/parquet/{current}"]:
        raise ValueError("CBB_SNAPSHOT_HEAD")
    for row in rows:
        retrieved = datetime.fromisoformat(row["retrieved_at_utc"])
        if not now - timedelta(hours=6) <= retrieved <= captured or digest(source / row["file"]) != row["sha256"]:
            raise ValueError("CBB_SNAPSHOT_MEMBER")
    shutil.copytree(source, dest)
    if digest(dest / "manifest.json") != expected or any(digest(dest / r["file"]) != r["sha256"] for r in rows):
        raise ValueError("CBB_SNAPSHOT_COPY")
