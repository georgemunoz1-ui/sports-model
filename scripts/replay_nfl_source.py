"""Compare immutable NFLverse source to historical features without fitting or prediction.

python -m scripts.replay_nfl_source --original-checkout PATH
Use the original checkout containing all 12 files in the dated source directory.
"""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

from scripts import rj006_recovery as recovery

ROOT = Path(__file__).resolve().parents[1]
PARAMS = "data/nfl/contextual_v1/recovered_parameters.json"
TRANSFORM = "models/nfl/contextual/base_features.py"
REPLAY = "docs/releases/2026-12-20-rj006-recovery/source-restore.json"


def checked_metadata(root=ROOT):
    """Only compare retained evidence in CI. Source recreation is an explicit local command."""
    v2 = root/recovery.V2
    params = json.loads((root/PARAMS).read_bytes())
    audit = json.loads((v2/"source_audit.json").read_bytes())
    metadata = json.loads((v2/"final_shadow_metadata.json").read_bytes())
    recovery.require(params["feature_names"] == metadata["feature_names"]
                     and params["training_rows"] == metadata["training_rows"]
                     and params["artifact_sha256"] == sha256((v2/"final_shadow.joblib").read_bytes()).hexdigest(),
                     "PARAMETERS")
    with (v2/"standardized_coefficients.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    expected = {(k,name):v for k,head in params["heads"].items()
                for name,v in zip(params["feature_names"],head["coefficient"],strict=True)}
    recovery.require(len(expected) == len(rows) == 54 and
                     {(r["target"],r["feature"]):float(r["standardized_coefficient"]) for r in rows}
                     == expected, "COEFFICIENTS")
    return dict(original_commit=params["source_commit"],
                transform_sha256=sha256((root/TRANSFORM).read_bytes()).hexdigest(),
                feature_audit=audit["feature_audit"],load_audit=audit["load_audit"],
                feature_sha256=sha256((v2/"features.csv").read_bytes()).hexdigest(),
                parameters_sha256=sha256((root/PARAMS).read_bytes()).hexdigest(),
                artifact_sha256=params["artifact_sha256"],matched_coefficients=len(rows),
                transform_heads=list(params["heads"]),authority=False,official_units=0)


def replay(original):
    import numpy as np
    from models.nfl.contextual import base_features as b
    recovery.verify(ROOT,original)
    result = checked_metadata()
    src = original/recovery.SOURCE
    schedule = src/"nfl_games.csv"
    paths = sorted(src.glob("play_by_play*.csv.gz"))
    b.validate_source_manifest(src/"SOURCE_MANIFEST.json",schedule,paths)
    games,pbp,audit = b.load_local_inputs(schedule,paths)
    frame,features = b.build_weekly_features(games,pbp)
    recovery.require(audit == result["load_audit"] and features == result["feature_audit"]
                     and sha256(frame.to_csv(index=False).encode()).hexdigest() == result["feature_sha256"],
                     "FEATURE_REPLAY")
    params = json.loads((ROOT/PARAMS).read_bytes())
    f = frame.dropna(subset=b.TARGET_COLUMNS)[params["feature_names"]]
    data = f.fillna(f.median())
    for head in params["heads"].values():
        np.testing.assert_allclose(f.median(),head["impute"],atol=1e-11,rtol=1e-7)
        np.testing.assert_allclose(data.mean(),head["center"],atol=1e-11,rtol=1e-7)
        np.testing.assert_allclose(data.std(ddof=0).replace(0,1),head["scale"],atol=1e-11,rtol=1e-7)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original-checkout",type=Path,required=True)
    print(json.dumps(replay(parser.parse_args().original_checkout),indent=2,sort_keys=True))
