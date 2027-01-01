"""Uncertified CBB fixture snapshots only. Never registers forecasts or prices.

Run docker run -d --name ncaa-api -p 127.0.0.1:3000:3000 henrygd/ncaa-api
then python scripts/pull_forward_census.py --date YYYY-MM-DD (Eastern, repeatable).
The monthly schedule lists dates. The scoreboard identifies individual fixtures.
"""
import argparse
from contextlib import ExitStack
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import time
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
JAIL = Path("data/forward/schedules")
DEMO = "https://ncaa-api.henrygd.me"
ET = ZoneInfo("America/New_York")
PROVIDER = "ncaa-api"


def destination(path):
    target = ROOT / path
    resolved = target.resolve()
    for candidate in (target, resolved):
        if candidate.is_relative_to(ROOT / "data/training"):
            raise ValueError("PATH_REFUSED_TRAINING_LANE")
    if target != resolved or not resolved.is_relative_to(ROOT / JAIL):
        raise ValueError("PATH_REFUSED_OUTSIDE_CENSUS")
    return target


def save(path, rows, manifest):
    # Open each component relative to its checked parent, including on concurrent runs.
    # Publish manifest last. Never follow links, truncate or replace another snapshot.
    base = destination(path)
    stamp = datetime.fromisoformat(manifest["retrieved_utc"]).strftime("%Y%m%dT%H%M%S%fZ")
    folder = base / date.fromisoformat(manifest["date_et"]).isoformat() / stamp
    body = b"".join((json.dumps(row, sort_keys=True) + "\n").encode() for row in rows)
    metadata = dict(manifest, rows_sha256=sha256(body).hexdigest(), row_count=len(rows))
    with ExitStack() as stack:
        flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
        fd = os.open(ROOT, flags)
        stack.callback(os.close, fd)
        for part in folder.relative_to(ROOT).parts:
            try:
                os.mkdir(part, dir_fd=fd)
            except FileExistsError:
                if part == stamp:
                    raise
            fd = os.open(part, flags, dir_fd=fd)
            stack.callback(os.close, fd)
        for name, data in (("fixtures.jsonl", body),
                           ("manifest.json", json.dumps(metadata, indent=2).encode())):
            file_fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, dir_fd=fd)
            with os.fdopen(file_fd, "wb") as f:
                f.write(data)
    return folder


def local_mirror(container):
    """Bind the image ID to the actual running container and its published port."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", container):
        raise ValueError("INVALID_CONTAINER")
    fmt = '{{.State.Running}} {{.Image}} {{.Config.Image}} {{json (index .NetworkSettings.Ports "3000/tcp")}}'
    try:
        proc = subprocess.run(["docker", "--host", "unix:///var/run/docker.sock", "container",
                               "inspect", "--format", fmt, container],
                              capture_output=True, timeout=4, check=True, text=True)
        running, image, ref, ports = proc.stdout.strip().split(" ", 3)
        if (running == "true" and re.fullmatch("sha256:[0-9a-f]{64}", image)
                and re.fullmatch(r"(?:docker\.io/)?henrygd/ncaa-api(?:[:@].+)?", ref)):
            for binding in json.loads(ports) or []:
                port = int(binding["HostPort"])
                if binding["HostIp"] in {"127.0.0.1", "0.0.0.0"} and 0 < port <= 65535:
                    return f"http://127.0.0.1:{port}", image
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        return None


def fetch(url):
    proc = subprocess.run(["curl", "-q", "--silent", "--show-error", "--noproxy", "127.0.0.1",
                           "--connect-timeout", "4", "--max-time", "12", "--max-filesize", "16000000",
                           "--write-out", "\n%{http_code}", url],
                          capture_output=True, timeout=14, check=True)
    raw, status = proc.stdout.rsplit(b"\n", 1)
    if status != b"200" or not 0 < len(raw) <= 16_000_000:
        raise ValueError("INVALID_RESPONSE")
    return raw


def unique(items):
    obj = dict(items)
    if len(items) != len(obj):
        raise ValueError("AMBIGUOUS_JSON")
    return obj


def fixtures(raw, day, now):
    doc = json.loads(raw, object_pairs_hook=unique)
    if not doc["updated_at"] or not doc["inputMD5Sum"] or not isinstance(doc["games"], list):
        raise ValueError("INVALID_SCOREBOARD")
    rows, ids, pairs = [], set(), set()
    for item in doc["games"]:
        game = item["game"]
        key = game["gameID"]
        start = datetime.fromtimestamp(int(game["startTimeEpoch"]), timezone.utc)
        teams = [game[side]["names"]["seo"] for side in ("home", "away")]
        if (not re.fullmatch("[0-9]+", key) or key in ids or teams[0] == teams[1]
                or not all(re.fullmatch("[a-z0-9-]+", t) for t in teams)
                or start.astimezone(ET).date() != day or game["startDate"] != day.strftime("%m/%d/%Y")
                or (start, frozenset(teams)) in pairs):
            raise ValueError("INVALID_FIXTURE")
        ids.add(key)
        pairs.add((start, frozenset(teams)))
        if game["gameState"] != "pre" or start <= now:
            raise ValueError("NOT_PREGAME")
        rows.append(dict(league="CBB", provider=PROVIDER, provider_game_id=key,
                         provider_home_id=teams[0], provider_away_id=teams[1], start_utc=start.isoformat()))
    if not rows:
        raise ValueError("UNVERIFIED_EMPTY")
    return rows, doc["updated_at"]


def capture(day, container="ncaa-api"):
    path = f"/scoreboard/basketball-men/d1/{day:%Y/%m/%d}"
    mirror = local_mirror(container)
    fallback = "LOCAL_UNAVAILABLE"
    for base, version in ([mirror] if mirror else []) + [(DEMO, None)]:
        if base == DEMO:
            time.sleep(0.4)
        try:
            raw = fetch(base + path)
            now = datetime.now(timezone.utc)
            rows, updated = fixtures(raw, day, now)
            if version and local_mirror(container) != mirror:
                raise ValueError("MIRROR_CHANGED")
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, OverflowError) as exc:
            if base == DEMO:
                raise
            fallback = "LOCAL_FAILED_" + type(exc).__name__
            continue
        return rows, dict(lane="FORWARD_FIXTURE_CENSUS", certified_forward_eligible=False,
                          date_et=str(day), provider=PROVIDER, mirror_version=version,
                          endpoint="public-demo" if base == DEMO else "local-docker",
                          fallback=fallback if base == DEMO else None, retrieved_utc=now.isoformat(),
                          url=base + path, source_sha256=sha256(raw).hexdigest(), source_updated_at=updated)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--date", type=date.fromisoformat, action="append")
    parser.add_argument("--container", default="ncaa-api")
    parser.add_argument("--out-dir", type=Path, default=JAIL)
    args = parser.parse_args()
    if args.selftest:
        try:
            destination("data/training/native")
        except ValueError as exc:
            if str(exc) != "PATH_REFUSED_TRAINING_LANE":
                raise
            print("PASS", exc)
            return
        raise AssertionError("training write accepted")
    if not args.date:
        parser.error("--date required")
    try:
        target = destination(args.out_dir)
        for day in dict.fromkeys(args.date):
            rows, meta = capture(day, args.container)
            print(save(target, rows, meta), meta["endpoint"], len(rows))
    except (ValueError, OSError, KeyError, TypeError, OverflowError, subprocess.SubprocessError) as exc:
        parser.error(f"CENSUS_HOLD {exc}")


if __name__ == "__main__":
    main()
