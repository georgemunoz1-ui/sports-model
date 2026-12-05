"""Restore immutable CFB snapshots from trusted Actions runs for one Pacific slate."""

import argparse
from datetime import date, timedelta
import json
import hashlib
import gzip
from pathlib import PurePosixPath
import os
from pathlib import Path
import subprocess
from zipfile import ZipFile
from tempfile import TemporaryFile


def pages(route, key):
    raw = subprocess.check_output(["gh", "api", "--paginate", "--slurp", route])
    return [row for page in json.loads(raw) for row in page[key]]


def restore(day, root):
    repo = os.environ["GITHUB_REPOSITORY"]
    branch = os.environ["DEFAULT_BRANCH"]
    root.mkdir(parents=True, exist_ok=False)
    for workflow in ("daily-card.yml", "cfb-full-slate.yml"):
        route = f"repos/{repo}/actions/workflows/{workflow}/runs"
        window = f"{day - timedelta(days=2)}..{day + timedelta(days=2)}"
        for run in pages(f"{route}?per_page=100&created={window}", "workflow_runs"):
            if (
                run["head_branch"] != branch
                or run["head_repository"]["full_name"] != repo
                or run["event"] not in {"workflow_dispatch", "schedule"}
            ):
                continue
            for art in pages(
                f"repos/{repo}/actions/runs/{run['id']}/artifacts?per_page=100",
                "artifacts",
            ):
                prefix = f"evidence-cfb-full-{day}-{run['id']}-"
                native_prefix = f"evidence-cfb-{day}-{run['id']}-"
                is_native = art["name"].startswith(native_prefix)
                if is_native:
                    prefix = native_prefix
                if (
                    not art["name"].startswith(prefix)
                    or not art["name"][len(prefix) :].isdigit()
                ):
                    continue
                if art["expired"]:
                    raise ValueError("Expired original archive: " + art["name"])
                with TemporaryFile() as tmp:
                    subprocess.run(
                        [
                            "gh",
                            "api",
                            f"repos/{repo}/actions/artifacts/{art['id']}/zip",
                        ],
                        stdout=tmp,
                        check=True,
                    )
                    with ZipFile(tmp) as archive:
                        dest = root / str(art["id"])
                        dest.mkdir()
                        if not is_native:
                            data = archive.read("snapshot.json.gz")
                            receipt = json.loads(gzip.decompress(data))
                            if (
                                receipt["date"] != day.isoformat()
                                or str(receipt["run_id"]) != str(run["id"])
                                or str(receipt["attempt"]) != art["name"][len(prefix) :]
                            ):
                                raise ValueError("Invalid prior full-slate receipt")
                            (dest / "snapshot.json.gz").write_bytes(data)
                            continue
                        meta = json.loads(archive.read("stage_receipt.json"))
                        if (
                            meta["date"] != day.isoformat()
                            or str(meta["run_id"]) != str(run["id"])
                            or meta["stage"] != "cfb"
                            or meta["action_authority"] is not False
                            or str(meta["run_attempt"]) != art["name"][len(prefix) :]
                        ):
                            raise ValueError("Invalid prior native receipt")
                        if not meta.get("card"):
                            continue
                        manifest = json.loads(archive.read("stage_manifest.json"))
                        for name, sha in manifest.items():
                            path = PurePosixPath(name)
                            if path.is_absolute() or ".." in path.parts:
                                raise ValueError("Invalid archive path")
                            if name.startswith("card/draws/") or name in {
                                "card/diagnostic_card.json",
                                "card/forecast_review.json",
                                "packages/cfb/package.json",
                            }:
                                data = archive.read(name)
                                if hashlib.sha256(data).hexdigest() != sha:
                                    raise ValueError("Native artifact hash mismatch")
                                target = dest / name
                                target.parent.mkdir(parents=True, exist_ok=True)
                                target.write_bytes(data)
                        if not (dest / "card/diagnostic_card.json").is_file():
                            raise ValueError("Archived native card missing")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("day", type=date.fromisoformat)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    restore(args.day, args.output)
