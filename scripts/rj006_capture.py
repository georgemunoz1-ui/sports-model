"""Acquire public nflverse inputs for the isolated 2026 paper policy."""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

BASE = "https://github.com/nflverse/nflverse-data/releases/download/"
SOURCES = {
    "nfl_games.csv": BASE + "schedules/games.csv",
    "play_by_play_2026.csv.gz": BASE + "pbp/play_by_play_2026.csv.gz",
}


def capture(folder):
    folder.mkdir(exist_ok=False)
    files = []
    for name, url in SOURCES.items():
        with urlopen(url, timeout=90) as response:
            if response.status != 200 or not response.url.startswith("https://"):
                raise ValueError("Invalid NFL source response")
            data = response.read(100_000_001)
        if not data or len(data) > 100_000_000:
            raise ValueError("Invalid NFL source length")
        (folder / name).write_bytes(data)
        files.append(dict(role="games" if name.endswith(".csv") else "pbp",
                          filename=name, sha256=hashlib.sha256(data).hexdigest(),
                          source_method="WebFetch", evidence=url,
                          retrieved_utc=datetime.now(timezone.utc).isoformat().replace("+00:00","Z")))
    (folder / "SOURCE_MANIFEST.json").write_text(json.dumps({"files":files}, indent=2)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    capture(parser.parse_args().folder)
