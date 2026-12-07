"""Verbatim native stage members, with no fitting, generation, sampling or grading."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from scripts.compare_native_fit_archives import compare, native_stage


@pytest.fixture
def archives(tmp_path):
    # Local December-06-2026-Research-Evidence.zip > replay/NBA-NHL-CBB.zip >
    # fresh-pro/nhl_parallel. Hosted Actions run 47698217559, artifact 16007832890.
    archive = Path(__file__).with_name("fixtures") / "dec06_nhl_native_fits.zip"
    assert sha256(archive.read_bytes()).hexdigest() == "bf07000cd3b7a4bbfbe920d3928045811a4f12e31ea8d6e6523f9f5f0d8d291f"
    with ZipFile(archive) as src:
        src.extractall(tmp_path)
    return tmp_path / "local", tmp_path / "hosted"


def test_equal_winner_probabilities_with_different_numeric_fit(archives):
    left, right = (native_stage(p, "nhl") for p in archives)
    report = compare(left, right)
    assert report["left_only"] == ["NHL:401892871"] and report["right_only"] == []
    assert report["training_ids_count"] == [7887, 7887] and all(report["package_fields_equal"].values())
    assert len(report["paired_events"]) == 5
    for event in report["paired_events"].values():
        assert {"analytic_p", "legacy_inputs", "numeric_inputs", "winner", "numpy"} <= set(event["equal"])
        assert {"legacy_fit", "numeric_fit", "cutoff", "issued", "seed", "draw_hash", "sim_p"} <= event["different"].keys()
    changes = report["fitted_changes"]
    assert Counter(c["path"].rsplit("/", 1)[0] for c in changes) == {
        "/winner/coefficient": 7, "/margin/coefficient": 8, "/total/coefficient": 9}
    assert max(abs(c["left"] - c["right"]) for c in changes) == 2.1788126858268697e-15
    assert report["cause_of_fit_differences"] == "UNVERIFIED"


def test_tampered_package_binding_fails(archives):
    _, right = archives
    path = right / "packages/nhl/package.json"
    package = json.loads(path.read_bytes())
    package["fitted_model"]["winner"]["intercept"] += 0.5
    path.write_text(json.dumps(package))
    with pytest.raises(ValueError, match="RETAINED_PACKAGE_FIT_HASH"):
        native_stage(right, "nhl")
