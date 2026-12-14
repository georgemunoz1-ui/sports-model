"""Synthetic only. Stream fingerprints captured from the unmodified engines at 49a22f1."""
import hashlib
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import numpy as np
import pytest

from models.nba import efficiency_monte_carlo_v1 as original
from models.nba import efficiency_monte_carlo_shadow_v1_1 as shadow
from models.nba.discrete_quantiles import score_quantiles
from scripts.nba_reference_ranges import reference_ranges


def sha(array):
    return hashlib.sha256(array.tobytes()).hexdigest()


@pytest.mark.parametrize("engine,version,seed_version,seed,margin_sha,total_sha", [
    (original, "1.0.2", "1.0.1", 15068653934321957026,
     "1beb5da672e36f7b0bc83918a2e8c6c45fe334b62e2f8f58511cf0bd3e459134",
     "a632ecd1916b0e51936f448e814b1a404ef1df4c8144b7a65b1c22fe34f64a99"),
    (shadow, "1.1.1", "1.1.0", 5080284617114784488,
     "427948db350f2b40f0d6e4009f24511a721ec3f6aea8cb62e4dfeff88ec465df",
     "0d7f09d1cd792c886f029a461f4b4820c27e0f9cc43a03c5b7a2b524f4a9f68c"),
])
def test_frozen_stream(engine, version, seed_version, seed, margin_sha, total_sha):
    # DirectionContract inputs with a distinct event id. Numeric types affect the seed.
    snapshot = dict(event_id="QUANTILE-CONTRACT", home_team="H", away_team="A",
                    home_adj_ortg=100., away_adj_ortg=100., home_adj_drtg=100., away_adj_drtg=100.,
                    home_pace=100., away_pace=100., home_availability_epm_per100=0.,
                    away_availability_epm_per100=0.,
                    defensive_rating_semantics="POINTS_ALLOWED_PER_100_POSSESSIONS")
    config = dict(fit_required=False, parameters=dict(
        league_ortg=100., home_court_points_per100=0., pace_sd=1.,
        shared_eff_sd=1., team_eff_sd=1., margin_logistic_scale=10.))
    with patch.object(engine, "score_quantiles", wraps=score_quantiles) as observed:
        out = engine.run(snapshot, config, 50000)
    assert out == engine.run(snapshot, config, 50000)
    sim = out["simulation"]
    assert out["model_version"] == sim["version"] == version
    assert sim["seed_version"] == seed_version and sim["seed"] == seed
    assert sim["quantile_method"] == "inverted_cdf"
    assert out["output_hash"] == engine._hash({k: v for k, v in out.items() if k != "output_hash"})
    assert not out["provenance"]["action_authority"]
    margin, total = [call.args[0] for call in observed.call_args_list]
    for values, digest, field in [(margin, margin_sha, "margin"), (total, total_sha, "total")]:
        assert sha(values.astype("<i8")) == digest
        quantiles = sim[field + "_quantiles"]
        assert list(quantiles) == ["0.1", "0.25", "0.5", "0.75", "0.9"]
        endpoints = list(quantiles.values())
        assert endpoints == sorted(endpoints)
        assert all(type(value) is int and value in values for value in endpoints)
        expected = np.quantile(values, [.1, .25, .5, .75, .9], method="inverted_cdf")
        np.testing.assert_array_equal(endpoints, expected)
        assert out["projected_" + field] == values.mean()
    assert out["model_p"] == .5 and out["sim_p"] == (margin > 0).mean()
    assert out["home_score_mean"] == ((total + margin) / 2).mean()
    assert out["away_score_mean"] == ((total - margin) / 2).mean()


def test_lower_median_is_attained_on_integer_lattice():
    a = np.array([7, -3, 7, -3])
    assert score_quantiles(a)["0.5"] == -3
    assert a.tolist() == [7, -3, 7, -3]


def test_exact_count_boundary_and_one_observation_short():
    # 171/180 reaches .95 exactly. Incremental float accumulation can fall short.
    x = np.arange(1, 181, dtype="<i4")
    pairs = np.column_stack((x + 100, np.full(180, 100, dtype="<i4")))
    assert reference_ranges(pairs, sha(pairs)) == {"M90": [9, 171], "T90": [209, 371]}
    pairs[:171] = [125, 120]
    pairs[171:] = [130, 125]
    assert reference_ranges(pairs, sha(pairs))["T90"] == [245, 245]
    old = sha(pairs)
    pairs[170] = [130, 125]
    assert reference_ranges(pairs, sha(pairs))["T90"] == [245, 255]
    with pytest.raises(ValueError, match="hash mismatch"):
        reference_ranges(pairs, old)


def test_signed_margin_and_nondivisible_sample():
    pairs = np.array([[90, 100], [79, 100], [105, 100]], dtype="<i4")
    assert reference_ranges(pairs, sha(pairs)) == {"M90": [-21, 5], "T90": [179, 205]}


@pytest.mark.parametrize("bad", [[], [1.5], [True], [np.nan], [np.inf], [[2]]])
def test_invalid_empirical_support(bad):
    with pytest.raises(ValueError):
        score_quantiles(bad)


def test_successor_uses_pairs_preserves_original_and_verifies_identity(tmp_path):
    import json
    from scripts.nba_reference_ranges import main

    pairs = np.array([[125, 120]] * 171 + [[130, 125]] * 9, dtype="<i4")
    draws = np.repeat(pairs[-1:], 100000, axis=0)
    np.savez(tmp_path / "demo.npz", pairs=pairs, draws=draws)
    base = dict(id="demo", home="H", away="A", issued="2026-01-01T00:00:00Z", seed=42)
    row = dict(base, arm="nba.window.reference.v1", n=len(draws), proof=sha(draws), M90=[5, 5], T90=[245, 255])
    run = dict(base, file="demo.npz", model=row["arm"], draw_hash=sha(draws), support_hash=sha(pairs))
    board, runs, out = [tmp_path / name for name in ("parent.json", "runs.json", "new.json")]
    parent = json.dumps([row, {"arm": "other"}])
    board.write_text(parent)
    runs.write_text(json.dumps([run]))
    args = [str(board), str(runs), str(out)]
    main(args)
    report = json.loads(out.read_bytes())
    assert report["rows"] == [dict(row, T90=[245, 245]), {"arm": "other"}]
    assert report["parent_sha256"] == hashlib.sha256(parent.encode()).hexdigest()
    assert board.read_text() == parent and not report["action_authority"]
    with pytest.raises(FileExistsError):
        main(args)
    for invalid in ([run, run], [], [dict(run, home="A")], [dict(run, draw_hash="0"*64)]):
        runs.write_text(json.dumps(invalid))
        with pytest.raises(ValueError):
            main(args)

    runs.write_text(json.dumps([run]))
    for bad in (draws.view(">i4"), draws.reshape(2, -1), draws.view("<i2")):
        np.savez(tmp_path / "demo.npz", pairs=pairs, draws=bad)
        with pytest.raises(ValueError, match="draw array"):
            main(args)


def test_identical_bytes_cannot_be_reinterpreted():
    pairs = np.array([[125, 120], [130, 125]], dtype="<i4")
    for bad in (pairs.view(">i4"), pairs.view("u1").reshape(-1, 2), pairs.reshape(-1)):
        assert sha(bad) == sha(pairs)
        with pytest.raises(ValueError, match="score pairs"):
            reference_ranges(bad, sha(pairs))


def test_direct_cli_import(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts" / "nba_reference_ranges.py"
    subprocess.run([sys.executable, "-B", str(script), "--help"], check=True, cwd=tmp_path)
