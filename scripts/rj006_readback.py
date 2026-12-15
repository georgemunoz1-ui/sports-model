"""Check the recovered RJ-006 subset before archival and on a separate ZIP readback.

Run via python -m scripts.rj006_readback. This does no uploads or registry writes.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path

from scripts import ci_evidence_archive as archive
from scripts.recover_rj006 import require

RECEIPT = Path(__file__).resolve().parents[1] / "docs/releases/2026-12-14-rj006/receipt.json"
PIN = "68f30425e61f65f78361bccea4f180081d32aa234edcfd0a5515ab375ac6ca54"


def expected():
    raw = RECEIPT.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == PIN, "RJ-006 reference receipt changed")
    return {"receipt.json": PIN, **{
        "evidence/" + name: sha for name, sha in archive.decode(raw)["sha256"].items()
    }}


def sources(root):
    """Only the fixed original 46-file set and its checked receipt may be packaged."""
    require(root.is_dir() and not root.is_symlink(), "invalid staging directory")
    wanted = expected()
    found = set()
    for path in root.rglob("*"):
        require(not path.is_symlink(), "linked staging member")
        if not path.is_dir():
            require(path.is_file(), "unexpected file type")
            found.add(path.relative_to(root).as_posix())
    require(found == set(wanted), "staging file census")
    for name, sha in wanted.items():
        require(archive.digest(root / name) == sha, "staging bytes differ: " + name)
    return [f"{name}={root / name}" for name in sorted(wanted)]


def check_zip(path, sha256, identity):
    """Bind a read-only file comparison to independent pins, never infer storage origin."""
    require(path.is_file() and not path.is_symlink(), "invalid archive path")
    require(archive.digest(path) == sha256, "archive SHA-256 mismatch")
    manifest = archive.verify_bundle(path)
    require(manifest["schema"] == "ci-evidence-manifest-v1" and
            manifest["identity"] == identity and
            manifest["publication_allowed"] is False and manifest["wagering_status"] == "OFF",
            "CI identity or authority mismatch")
    wanted = expected()
    rows = manifest["files"]
    require(len(rows) == len(wanted) and all(r["required"] is True for r in rows)
            and not manifest["missing_optional_files"]
            and {r["path"]: r["sha256"] for r in rows} == wanted,
            "archive differs from the RJ-006 receipt")
    require(archive.digest(path) == sha256, "archive changed during readback")
    return {"status": "RJ006_BYTES_MATCH_ONLY", "evidence_files": len(wanted) - 1,
            "archive_sha256": sha256, "reference_sha256": PIN, "identity": identity,
            "durable_archive_verified": False, "registry_changed": False,
            "release_eligible": False, "action_authority": False, "official_units": 0}


def prepare(staging, output, identity):
    members = sources(staging)
    require(not output.resolve().is_relative_to(staging.resolve()), "output inside staging")
    bundle = archive.build_bundle(output, identity, members, [])
    return check_zip(Path(bundle["archive_path"]), bundle["archive_sha256"], identity)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    pack = modes.add_parser("prepare")
    pack.add_argument("staging", type=Path)
    pack.add_argument("output", type=Path)
    read = modes.add_parser("verify")
    read.add_argument("download", type=Path)
    read.add_argument("sha256", help="Trusted pre-upload SHA-256, independent of downloaded bytes")
    args = parser.parse_args()
    identity = archive.identity_from_environment(os.environ)
    if args.mode == "prepare":
        result = prepare(args.staging, args.output, identity)
    else:
        result = check_zip(args.download, args.sha256, identity)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
