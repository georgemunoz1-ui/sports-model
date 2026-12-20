"""Replay an independently pinned NBA/NHL fit and stage a reviewable enrollment tree.

Hosted research only. Pass --archive pointing at the output of fit_availability_candidate,
--league, --expected-sha256 from independent review and a new --output directory.
No registry changes in the checkout. Review the staged data/model_selection diff
and the original archive before merging. Replay checks reproducibility only.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from models.current import availability as A
from models.common.discrete_research import stamp, writer_clock


def stage(archive, league, digest, output):
    A.need(league in A.IDS and re.fullmatch("[a-f0-9]{64}", digest), "FIT_PIN")
    data = A.raw(archive, {"path": f"availability/evidence/{digest}", "sha256": digest})
    model = json.loads(data)
    history = json.loads((archive / "training-history.json").read_bytes())
    A.need(model["league"] == league and model["model_id"] == A.IDS[league], "FIT_LEAGUE")
    A.need(stamp(model["fitted_at"]) <= stamp(writer_clock()), "FIT_FUTURE")
    A.need(isinstance(history, list) and history and A.D.digest(history) == model["history_sha256"],
           "FIT_HISTORY")
    replay = A.fit(archive, history, league, model["fitted_at"])
    expected = json.dumps(replay, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    A.need(expected == data, "FIT_REPLAY_MISMATCH")
    registry_path = Path("data/model_selection/availability_research_fits.json")
    raw = (ROOT / registry_path).read_bytes()
    registry = json.loads(raw)
    A.need(registry == A.ENROLLED_FITS and set(registry) == set(A.IDS), "FIT_REGISTRY_DRIFT")
    for pins in registry.values():
        A.need(isinstance(pins, list) and all(re.fullmatch("[a-f0-9]{64}", p) for p in pins)
               and len(set(pins)) == len(pins) and digest not in pins, "FIT_REGISTRY_CONFLICT")
    registry[league].append(digest)
    output.mkdir(parents=True, exist_ok=False)
    A.write_once(output / registry_path.parent / "availability_fits" / (digest + ".json"), data)
    A.write_once(output / registry_path, registry)
    return {"status": "REVIEW_REQUIRED", "league": league, "fit_sha256": digest,
            "registry_parent_sha256": hashlib.sha256(raw).hexdigest(),
            "training_count": len(history), "history_sha256": model["history_sha256"],
            "enrolled": False, "action_authority": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--league", choices=sorted(A.IDS), required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(stage(args.archive, args.league, args.expected_sha256, args.output), sort_keys=True))
