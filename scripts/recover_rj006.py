"""Offline RJ-006 evidence recovery. Only extract immutable data to a fresh staging directory."""
import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

BUNDLE = "97a9889fe2be3b5c4cd5c1c53e972f499e2426cb924da1146ddf768408d67997"
HEAD = "a411de6dc86666e4103b7037ee9dd8f5601eec53"
FIT = "f3cf5b1d53b4f54bb76c813055c3d79e49c1e9c0"
PRE = "1d089d45b9f6824e2c202c8151624f45138b2d2b"
MODEL = "data/nfl/model/"
SOURCE = "data/nfl/source/nflverse_2026-08-10T1930Z/"
V1 = MODEL + "runs/2026-08-10_nflverse_2015_2025_oof_v1/"
V2 = V1[:-2] + "2/"
OWNER = {
    MODEL + "STATUS.json": "6935de06e3f4d25e93880b2f29f29252aaf711260fbf35342c6b3bb6bd0469ef",
    MODEL + "NFL_V0_2_REPORTING_DISPOSITION_2026-08-11.json": "b4fbc2d66d81652bf0220efb1f6ec54901bdfc49a807126f8b45b8fb273a5989",
    V2 + "walk_forward_metrics.json": "9ae70459bf8762aba12ec9f52f7b611a2ab00e85c23ece0e1ee54bdae805a8aa",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify(root):
    def check(name, expected):
        path = root / name
        require(path.is_relative_to(root) and ".." not in path.parts and
                path.is_file() and not path.is_symlink() and digest(path) == expected, name)

    def read(name):
        return json.loads((root / name).read_bytes())

    key = MODEL + "FIREWALL_PINS_V3.json"
    check(key, "434690696943ddf9ed1f80ed57ad8017b0e67e92a5a272136029a8be04455083")
    pins = read(key)
    chain = pins
    for prior in ("FIREWALL_PINS_V2.json", "FIREWALL_PINS.json"):
        require(chain["supersedes"] == MODEL + prior, prior)
        check(MODEL + prior, chain["superseded_pins_sha256"])
        chain = read(MODEL + prior)
    for section in ("frozen_model_files", "superseded_v0_1_files", "accepted_run_files"):
        for name, sha in pins[section].items():
            if name.startswith("data/nfl/"):
                check(name, sha)
    for name, sha in OWNER.items():
        check(name, sha)
    accepted = pins["accepted_run_files"]
    require(len(accepted) == 9 and set(accepted) ==
            {V2 + p.name for p in (root / V2).iterdir()}, "v2 census")
    invalid = read(V1 + "INVALIDATION.json")
    require(invalid["disposition"] == "REJECTED_DO_NOT_USE", "v1 disposition")
    for name, sha in invalid["bound_original_hashes"].items():
        check(V1 + name, sha)
    status = read(V2 + "RUN_STATUS.json")
    require(status["promotion"] == "NO_PROMOTE" and status["live_forecast_authority"] == "NONE"
            and status["stake"] == "$0", "authority")
    rows = read(SOURCE + "SOURCE_MANIFEST.json")["files"]
    wanted = {"nfl_games.csv"} | {f"play_by_play_{n}.csv.gz" for n in range(2015, 2026)}
    require(len(rows) == 12 and {r["filename"] for r in rows} == wanted, "source census")
    for row in rows:
        check(SOURCE + row["filename"], row["sha256"])
    return {"bundle_sha256": BUNDLE, "bundle_head": HEAD, "fit": FIT, "predecessor": PRE,
            "v2_verified": len(accepted), "v1_disposition": invalid["disposition"],
            "source_files_verified": len(rows), "prior_evidence_matches": len(OWNER),
            "status": "OFFLINE_RECOVERY_ONLY", "registry_changed": False,
            "action_authority": False, "release_eligible": False, "official_units": 0,
            "sha256": {str(p.relative_to(root)): digest(p) for p in sorted(root.rglob("*")) if p.is_file()}}


def recover(bundle, output):
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        workspace = Path(work)
        source = workspace / "historical.bundle"
        shutil.copyfile(bundle, source)
        require(digest(source) == BUNDLE, "bundle SHA-256")
        repo = workspace / "objects.git"
        subprocess.run(["git", "init", "--quiet", "--bare", str(repo)], check=True)

        def git(*args):
            return subprocess.check_output(["git", "--no-replace-objects", "--git-dir",
                                            str(repo), *args])
        git("bundle", "unbundle", str(source))
        for parent, child in ((PRE, FIT), (FIT, HEAD)):
            git("merge-base", "--is-ancestor", parent, child)
        git("diff", "--quiet", FIT, HEAD, "--", MODEL + "runs", SOURCE)
        tree = workspace / "staged"
        records = git("ls-tree", "-r", "-z", HEAD, "--", MODEL, SOURCE)
        for row in records.rstrip(b"\0").split(b"\0"):
            meta, name = row.decode().split("\t", 1)
            mode, kind, oid = meta.split()
            require(mode == "100644" and kind == "blob" and name.startswith((MODEL, SOURCE))
                    and ".." not in Path(name).parts, "unexpected member")
            path = tree / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(git("cat-file", "blob", oid))
        receipt = verify(tree)
        output.mkdir()
        try:
            tree.rename(output / "evidence")
            with (output / "receipt.json").open("x") as f:
                json.dump(receipt, f, indent=2, sort_keys=True)
                f.write("\n")
        except Exception:
            shutil.rmtree(output)
            raise
        return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(recover(args.bundle, args.output), sort_keys=True))
