"""Retrieve exact archives from the December 8 scheduled run for read-only replay."""
import argparse
import json
from pathlib import Path
import subprocess
import zipfile

from scripts.forecast_control_audit import download


def fetch(name, manifest, output):
    pinned = manifest["artifacts"][name]
    endpoint = f"repos/{manifest['repository']}/actions/artifacts/{pinned['id']}"
    metadata = json.loads(subprocess.check_output(["gh", "api", endpoint]))
    if any(metadata.get(key) != pinned[key] for key in ("id", "name", "digest")):
        raise ValueError(f"Artifact metadata differs from original for {name}")
    run = metadata["workflow_run"]
    if metadata["expired"] or run["id"] != pinned.get("run_id", manifest["run_id"]) or run["head_sha"] != pinned.get("source_commit", manifest["source_commit"]):
        raise ValueError(f"Unexpected source run for {name}")
    archive = download(metadata, output / f"{name}.zip")
    dest = output / name
    dest.mkdir(exist_ok=False)
    with zipfile.ZipFile(archive) as zipped:
        paths = zipped.namelist()
        if len(paths) != len(set(paths)) or any(Path(p).is_absolute() or ".." in Path(p).parts for p in paths):
            raise ValueError(f"Unsafe archive path in {name}")
        zipped.extractall(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="+")
    args = parser.parse_args()
    manifest = json.loads(Path("research/dec08_recovery_inputs.json").read_text())
    output = Path("inputs")
    output.mkdir(exist_ok=True)
    for name in args.names:
        fetch(name, manifest, output)
