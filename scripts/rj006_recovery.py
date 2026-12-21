"""Verify the recovered historical run without loading or executing model bytes."""
from hashlib import sha256
import json
from pathlib import Path

JOB = "RJ-006-NFL-MODEL-RESTORATION"
RECEIPT = "docs/releases/2026-12-20-rj006-recovery/originals.json"
PIN = "7b3bc092f74c1f15eb80fb8c8d3e0b12218f907459b6d373315080b627f19515"
V2 = "data/nfl/model/runs/2026-08-10_nflverse_2015_2025_oof_v2"
V1 = V2[:-1]+"1"
SOURCE = "data/nfl/source/nflverse_2026-08-10T1930Z/"


def require(condition, reason):
    if not condition:
        raise ValueError("RJ006_" + reason)


def verify(root, original_checkout=None):
    """Verify restored files and retained source receipt. Raw source replay is separate."""
    raw = (root/RECEIPT).read_bytes()
    require(sha256(raw).hexdigest() == PIN, "RECEIPT_CHANGED")
    record = json.loads(raw)
    files = record["files"]
    for name, expected in {**files, **record["prior_recovery_pins"]}.items():
        path = root/name
        require(path.resolve().is_relative_to(root.resolve()) and not path.is_symlink()
                and sha256(path.read_bytes()).hexdigest() == expected, "RESTORED_FILE:" + name)
    children = {p.name for p in (root/V2).iterdir()}
    require(len(children) == 9 and children == {Path(k).name for k in files if k.startswith(V2+"/")},
            "RUN_CENSUS")
    def read(name):
        require(name in files, "UNPINNED:" + name)
        return json.loads((root/name).read_bytes())
    invalid = read(V1+"/INVALIDATION.json")
    require(invalid["disposition"] == "REJECTED_DO_NOT_USE"
            and all(files[V1+"/"+k] == v for k,v in invalid["bound_original_hashes"].items()),
            "INVALIDATION")
    run = read(V2+"/RUN_STATUS.json")
    require(run["model_id"] == "nfl.rs.epa_logit_ridge.v0_2.shadow"
            and run["live_forecast_authority"] == "NONE" and run["promotion"] == "NO_PROMOTE"
            and run["stake"] == "$0", "AUTHORITY")
    require(files[V2+"/walk_forward_metrics.json"] ==
            sha256((root/"data/nfl/model/recovered/walk_forward_metrics.json").read_bytes()).hexdigest(),
            "PRIOR_METRICS")
    audit = read(V2+"/source_audit.json")
    require(audit["source_hashes"] == read(V2+"/final_shadow_metadata.json")["source_hashes"],
            "MODEL_INPUTS")
    pins = {r["filename"]:r["sha256"] for r in audit["source_hashes"]}
    manifest = read(SOURCE+"SOURCE_MANIFEST.json")
    require(len(pins) == 15 and len(manifest["files"]) == 12
            and record["source_pins"] == {SOURCE+r["filename"]:r["sha256"] for r in manifest["files"]}
            and pins["SOURCE_MANIFEST.json"] == files[SOURCE+"SOURCE_MANIFEST.json"]
            and all(pins[r["filename"]] == r["sha256"] for r in manifest["files"]),
            "MANIFEST")
    for name, digest in pins.items():
        path = name if name.startswith("data/") else SOURCE+name
        if path in files:
            require(files[path] == digest, "PIN:" + name)
        if original_checkout is not None:
            require(sha256((original_checkout/path).read_bytes()).hexdigest() == digest,
                    "SOURCE:" + name)
    return {"receipt_sha256":PIN, "v2_files":9, "v1_invalidation_verified":True,
            "source_pins":len(pins), "raw_input_replay":original_checkout is not None,
            "action_authority":False,"registry_activated":False,"official_units":0}
