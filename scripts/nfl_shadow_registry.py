"""Active identity lookup for the historical NFL offline role, never inference.

The original integration health check used an NFL-specific registry. Restore
its record without importing historical code, executing a joblib, rewriting
shared MLB pins, or making this model eligible for production selection.
"""
import ast
import json
from hashlib import sha256
from pathlib import Path

from scripts import rj006_recovery as recovery

MODEL_ID = "nfl.rs.epa_logit_ridge.v0_2.shadow"
PATH = "data/nfl/model/registry_v4.json"
PIN = "2efa3b4ee8e998c4e13323f89c3c01bf0e15de1c2bb870cb72483bd2ae5b50e7"


def _field(raw, name):
    nodes = [n.value for n in ast.parse(raw).body if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
    recovery.require(len(nodes) == 1, "REGISTRY_FIELD:" + name)
    return nodes[0]


def lookup(root, model_id=MODEL_ID):
    """Resolve one registered model only after independently checking the original bytes."""
    root = Path(root)

    def read(path, pin=None):
        p = root / path
        recovery.require(not p.is_symlink() and p.resolve().is_relative_to(root.resolve()), "PATH")
        raw = p.read_bytes()
        recovery.require(pin is None or sha256(raw).hexdigest() == pin, "REGISTRY_PIN:" + path)
        return raw

    registry = json.loads(read(PATH, PIN))
    if model_id not in registry["models"]:
        raise KeyError(model_id)
    proof = recovery.verify(root)
    recovery.require(proof["receipt_sha256"] == registry["rj006_receipt_sha256"], "PARENT")
    entry = registry["models"][model_id]
    archived = {k: read(v["path"], v["sha256"]) for k, v in registry["sources"].items()}
    original = archived[registry["parent"]]
    mapping = _field(original, "REGISTRY")
    recovery.require(ast.literal_eval(_field(original, "MODEL_ID")) == model_id
                     and len(mapping.keys) == 1 and mapping.keys[0].id == "MODEL_ID"
                     and all(entry[k] == v for k, v in ast.literal_eval(mapping.values[0]).items()),
                     "ORIGINAL_REGISTRY")
    pins = json.loads(archived["data/nfl/model/FIREWALL_PINS_V3.json"])
    for k in ("source", "feature_source", "validation_source"):
        name = entry[k]
        recovery.require(sha256(archived[name]).hexdigest() == pins["frozen_model_files"][name], "SOURCE")
    for name, digest in pins["accepted_run_files"].items():
        read(name, digest)
    spec = json.loads(read(entry["preregistration"]))
    run = json.loads(read(entry["accepted_run"] + "/final_shadow_metadata.json"))
    state = json.loads(read("data/nfl/model/recovered/STATUS.json"))
    recovery.require(run["model_id"] == state["model_id"] == spec["model_id"] == model_id
                     and spec["status"] == "FROZEN_SPEC_BEFORE_DATA_FIT"
                     and entry["accepted_run"] == state["regular_season"]["accepted_run"]
                     and entry["fit_status"] == state["regular_season"]["historical_fit"]
                     and entry["forecast_authority"] == state["regular_season"]["forecast_authority"] == "NONE"
                     and entry["targets"] == spec["scope"]["targets"]
                     and run["feature_names"] == spec["frozen_features"] == ast.literal_eval(
                         _field(archived[entry["feature_source"]], "MODEL_FEATURES")), "MODEL_BINDING")
    shared = _field(read("harness/model_registry.py"), "REGISTRY")
    defaults = json.loads(read("data/model_selection/defaults_v1.json"))["profiles"]
    recovery.require(model_id not in [ast.literal_eval(k) for k in shared.keys]
                     and all(v["default_model_id"] != model_id for v in defaults.values()),
                     "REGISTRY_COLLISION")
    return dict(entry, model_id=model_id, registry_sha256=PIN,
                resolved_sources={k: registry["sources"][entry[k]]["path"]
                                  for k in ("source", "feature_source", "validation_source")})


if __name__ == "__main__":
    print(json.dumps(lookup(Path(__file__).resolve().parents[1]), sort_keys=True))
