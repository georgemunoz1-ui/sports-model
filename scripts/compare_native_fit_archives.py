"""Compare extracted NBA/NHL initial-score stages using the archived transform code checkout."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from models.nfl.contextual.recovered_inference import digest
from pipelines.cards.semantic_identity import _current_material, validate_numeric_parent


def native_stage(root, league):
    package_bytes = (root / "packages" / league / "package.json").read_bytes()
    package = json.loads(package_bytes)
    card_bytes = (root / "card/diagnostic_card.json").read_bytes()
    card = json.loads(card_bytes)
    if (league not in ("nba", "nhl") or package["league"] != league or card["league"].lower() != league
            or package["model_id"] != f"{league}.initial_causal_score.research.v1"):
        raise ValueError("INITIAL_SCORE_STAGE_IDENTITY")
    material = {"model": package["fitted_model"], "state": package["team_state"], "prior": package["prior"]}
    if digest(material) != package["model_sha256"]:
        raise ValueError("RETAINED_PACKAGE_FIT_HASH")
    rows = {}
    for row in card["forecasts"]:
        if row["forecast_status"] != "FORECAST_GENERATED":
            continue
        event = row["event_id"]
        if event in rows or row["model_id"] != package["model_id"]:
            raise ValueError("NATIVE_EVENT_OR_MODEL_IDENTITY")
        identity = validate_numeric_parent(row, league=league, cutoff=card["as_of_utc"])
        # Use the original hash material selector; this reads parameters and source code only.
        features, fitted, _ = _current_material(league, row, {"package": package}, row)
        if (row["diagnostics"]["package_sha256"] != sha256(package_bytes).hexdigest()
                or row["model_state_config_hash"] != package["model_sha256"]
                or row["input_snapshot_hash"] != digest(row["model_input_snapshot"])
                or identity["feature_sha256"] != digest(features)):
            raise ValueError("NATIVE_PACKAGE_OR_NUMERIC_BINDING")
        if identity["fitted_state_sha256"] != digest(fitted):
            raise ValueError("RETAINED_NUMERIC_FIT_OR_TRANSFORM_CODE_MISMATCH")
        binary = row["simulation"]["binary"]
        rows[event] = {"legacy_inputs": row["input_snapshot_hash"], "legacy_fit": row["model_state_config_hash"],
                       "numeric_inputs": identity["feature_sha256"], "numeric_fit": identity["fitted_state_sha256"],
                       "cutoff": identity["cutoff_utc"], "issued": card["generated_at_utc"],
                       "numpy": identity["numpy_version"], "semantic_runtime": identity["semantic_runtime_sha256"],
                       "seed": binary["seed"], "draw_hash": binary["sha256"],
                       "identity": identity["identity_sha256"], "winner": row["model_winner"],
                       "analytic_p": row["analytic_p"], "sim_p": row["sim_p"]}
    return {"card_sha256": sha256(card_bytes).hexdigest(), "package_sha256": sha256(package_bytes).hexdigest(),
            "card_date": card["card_date"], "rows": rows, "package": package}


def fit_changes(left, right, path=""):
    if isinstance(left, dict) and isinstance(right, dict) and left.keys() == right.keys():
        return [change for key in sorted(left) for change in fit_changes(left[key], right[key], f"{path}/{key}")]
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        return [change for i, (x, y) in enumerate(zip(left, right)) for change in fit_changes(x, y, f"{path}/{i}")]
    if digest(left) == digest(right):
        return []
    return [{"path": path, "left": left, "right": right}]


def compare(left, right):
    if left["card_date"] != right["card_date"] or left["package"]["model_id"] != right["package"]["model_id"]:
        raise ValueError("DIFFERENT_SLATE_OR_MODEL")
    lrows, rrows = left["rows"], right["rows"]
    paired = {event: {"equal": [k for k in lrows[event] if lrows[event][k] == rrows[event][k]],
                      "different": {k: [lrows[event][k], rrows[event][k]] for k in lrows[event]
                                    if lrows[event][k] != rrows[event][k]}}
              for event in sorted(lrows.keys() & rrows.keys())}
    if not paired:
        raise ValueError("NO_SHARED_NATIVE_EVENTS")
    lp, rp = left["package"], right["package"]
    return {"model": lp["model_id"], "card_date": left["card_date"], "paired_events": paired,
            "left_only": sorted(lrows.keys() - rrows.keys()), "right_only": sorted(rrows.keys() - lrows.keys()),
            "sources": [{k: s[k] for k in ("card_sha256", "package_sha256")} for s in (left, right)],
            "training_ids_count": [len(p["consumed_game_ids"]) for p in (lp, rp)],
            "package_fields_equal": {k: digest(lp[k]) == digest(rp[k]) for k in
                                    ("consumed_game_ids", "team_state", "prior", "feature_names", "code_pins")},
            "fitted_changes": fit_changes(lp["fitted_model"], rp["fitted_model"]),
            "cause_of_fit_differences": "UNVERIFIED"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--league", required=True, choices=("nba", "nhl"))
    parser.add_argument("left", type=Path)
    parser.add_argument("right", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(native_stage(args.left, args.league), native_stage(args.right, args.league)), indent=2))
