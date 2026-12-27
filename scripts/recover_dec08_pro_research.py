"""Reconstruct the held December 8 baseline as a post-start, unregistered experiment."""
import argparse
import hashlib
import os
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from models.common import discrete_research as D
from pipelines.cards import forecast_review as review
from pipelines.cards.semantic_identity import SEMANTIC, forecast_with_identity, validate_numeric_parent
from pipelines.cards.selected import apply_default
from scripts import daily_card_workflow as daily
from scripts.generate_card_force import attach_state_receipt, load_adapter
from scripts.source_attestation import attest_sources

DATE = "2026-12-08"
SOURCE_RUN = "48187922976"
COMMIT = "7c9f77230dbba918a644168c8ebd59e1f5e0c631"
STAGES = {
    "nba": (16231005450, "e7b72d9049ae3c64a96cce964df54e93dc6ef61e2588b316109bcfe00a21ba0a"),
    "nhl": (16231471072, "db94d018e9766ffd3aaa144b4384378371de90af74f85fe8be8a45c88ca65352"),
    "raw-operational": (16229409698, "77c4300345c3d4bf6364fb8117c273513cfa425ae3d41683d6be6a48d579ea66"),
}
SAMPLER_COUNT = daily.DRAWS
STATUS = "RETROSPECTIVE_DIAGNOSTIC"


def original_stage(path, name):
    if daily.digest(path / "stage_manifest.json") != STAGES[name][1]:
        raise ValueError("ORIGINAL_ARCHIVE_MANIFEST_REQUIRED")
    daily.verify_manifest(path, "stage_manifest.json")
    r = daily.read(path / "stage_receipt.json")
    if (r["stage"], r["date"], r["code_sha"], str(r["run_id"]), str(r["run_attempt"])) != (
            name, DATE, COMMIT, SOURCE_RUN, "1"):
        raise ValueError("ORIGINAL_RUN_IDENTITY")
    return r


def product_samples(law, directory, output):
    # The empirical laws have their own fixed October parent and exact law hash.
    values, receipt = D.simulate(law, draws=SAMPLER_COUNT)
    if hashlib.sha256(values.tobytes()).hexdigest() != receipt["draw_sha256"]:
        raise ValueError("CHILD_DRAW_HASH")
    path = directory / (law["product"] + ".npy")
    np.save(path, values, allow_pickle=False)
    receipt["draw_file"] = str(path.relative_to(output))
    support, mass = D.validate(law)
    quantiles = support[np.searchsorted(np.cumsum(mass), [0.05, 0.50, 0.95])]
    product = dict(model_id=law["model_id"], settlement=law["settlement"], law=law,
                   mean=float(np.dot(support, mass)), q05=int(quantiles[0]), median=int(quantiles[1]),
                   q95=int(quantiles[2]), simulation=receipt)
    return product, values


def contracts(records, native, winner_draws, laws, samples, cutoff):
    results = []
    for record in records:
        side, product, line = record["side"], record["product"], record["line"]
        if D.stamp(record["retrieved"]) > D.stamp(cutoff):
            raise ValueError("LATE_ARCHIVED_QUOTE")
        if product == "moneyline":
            p = native["diagnostics"]["home_win"]
            yes = winner_draws if side == "HOME" else 1 - winner_draws
            if side == "AWAY":
                p = 1 - p
            prob = dict(win=p, push=0.0, loss=1-p)
            counts = dict(win=int(yes.sum()), push=0, loss=int(len(yes)-yes.sum()))
        else:
            law = laws[product]
            prob = review.score_contract(law, record)
            values = samples[product]
            support, frequencies = np.unique(values, return_counts=True)
            counts = {outcome: 0 for outcome in D.STATES}
            for value, n in zip(support, frequencies):
                outcome = D.outcome(int(value), league=law["league"], product=product, settlement=law["settlement"],
                                    line=-line if side == "AWAY" else line, side=side)
                counts[outcome] += int(n)
        if sum(counts.values()) != SAMPLER_COUNT or abs(sum(prob.values()) - 1.0) > 1e-8:
            raise ValueError("CONTRACT_SETTLEMENT_MASS")
        results.append(dict(**record, probabilities=prob, simulation_counts=counts,
                            source_field="ESPN_CLOSE_IN_CAPTURED_PREGAME_RESPONSE",
                            operator_terms_verified=False, action_authority=False))
    return results


def reconstruct(league, stage, operational, output):
    original = original_stage(stage, league)
    original_stage(operational, "raw-operational")
    book = operational / DATE / "operational"
    cutoff = original["finished_at_utc"]
    if original["native_forecast_count"] != 0 or original["status"] != "AVAILABILITY_FIT_UNENROLLED":
        raise ValueError("EXPECTED_ORIGINAL_AVAILABILITY_HOLD")
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise ValueError("HOSTED_RECONSTRUCTION_REQUIRED")
    output.mkdir(parents=True, exist_ok=False)
    os.environ.update(SPORTS_INITIAL_BASELINES="1", SPORTS_RESEARCH_PACKAGE_DIR=str(stage / "packages"),
                      SPORTS_RESEARCH_DRAW_OUTPUT=str(output / "draws"))
    adapter = load_adapter(league)
    events = adapter.load_schedule(DATE, cutoff)
    ctx = adapter.build_context(events, cutoff)
    pkg = ctx["package"]
    inventory = daily.read(stage / "fixture_inventory.json")["fixtures"]
    holds = {r["event_id"]: r for r in daily.read(stage / "availability-holds.json")}
    event_ids = {e["event_id"] for e in events}
    if len(event_ids) != len(events) or event_ids != set(holds) or event_ids != {e["event_id"] for e in inventory}:
        raise ValueError("ARCHIVED_FIXTURE_CENSUS")
    if any(D.stamp(e["start_time_utc"]) <= D.stamp(cutoff) or D.stamp(e["start_time_utc"]) > daily.now() for e in events):
        raise ValueError("POST_START_RECONSTRUCTION_ONLY")
    sources = attest_sources(pkg["source_fetches"], [stage / "history", book if league == "nba" else stage / "current"], cutoff)
    daily.write(output / "model-input-receipt.json", sources)
    fixed_fits = daily.read(review.FITS / "manifest.json")
    rows = []
    # All estimates are frozen before opening the archived price packet.
    row_samples = {}
    for event in events:
        raw = forecast_with_identity(adapter, event, ctx, SAMPLER_COUNT, semantics=SEMANTIC)
        raw = attach_state_receipt(apply_default(league, event, raw), event, ctx, league)
        native = {**raw, **{k: event[k] for k in ("event_id", "home_team", "away_team", "start_time_utc")}}
        validate_numeric_parent(native, league=league, cutoff=cutoff)
        binary = raw["simulation"]["binary"]
        directory = Path(raw["simulation"]["draw_directory"])
        win_file = directory / "winner_draws.npy"
        winners = np.load(win_file, allow_pickle=False)
        if (winners.shape != (SAMPLER_COUNT,) or not np.isin(winners, [0, 1]).all()
                or hashlib.sha256(winners.tobytes()).hexdigest() != binary["sha256"]):
            raise ValueError("WINNER_DRAW_VERIFICATION")
        laws = review.fitted_products(league, native, {"as_of_utc": cutoff}, (pkg, ctx["package_sha256"]), fixed_fits)
        if set(laws) != {"margin", "total"}:
            raise ValueError("MARGINAL_LAWS_REQUIRED")
        products, samples = {}, {}
        for key, law in laws.items():
            child_dir = output / "marginals" / event["event_id"].replace(":", "_")
            child_dir.mkdir(parents=True, exist_ok=True)
            products[key], samples[key] = product_samples(law, child_dir, output)
        # Save reconstruction separately from the original source artifacts and the live grader schema.
        uid = event["event_id"]
        row_samples[uid] = native, winners, laws, samples
        rows.append(dict(event_id=uid, home_team=event["home_team"], away_team=event["away_team"],
                         start_time_utc=event["start_time_utc"], model_id=raw["model_id"], model_winner=raw["model_winner"],
                         model_p=raw["model_p"], sim_p=raw["sim_p"], home_win_probability=raw["diagnostics"]["home_win"],
                         sim_home_win_probability=binary["home_win_probability"], projected_home_margin=raw["diagnostics"]["home_margin"],
                         projected_total=raw["diagnostics"]["total"], winner_simulation=dict(**binary, home_wins=int(winners.sum()),
                         away_wins=int(len(winners)-winners.sum()), draw_file=str(win_file.relative_to(output))),
                         products=products, availability_hold=holds[uid], availability_used=False, status=STATUS,
                         settlement=review.BINARY_SETTLEMENT[league], canonical_registration=False, joint_scores_available=False,
                         action_authority=False, feature_values=raw["model_input_snapshot"], feature_hash=raw["input_snapshot_hash"],
                         state_hash=raw["model_state_config_hash"], numerical_identity=raw["numerical_identity"],
                         state_freshness=raw["diagnostics"].get("state_freshness_receipt"),
                         state_freshness_error=raw["diagnostics"].get("state_freshness_receipt_error")))
    _, captured = daily.captured_schedule(book, league, DATE, daily.instant(cutoff))
    quotes = review.scoreboard_context(league, captured, events)["events"]
    for row in rows:
        uid = row["event_id"]
        row["contracts"] = contracts(quotes.get(uid, []), *row_samples[uid], cutoff)
    daily.write(output / "replay.json", dict(schema="sports.dec08_baseline_reconstruction.v1", league=league, date=DATE,
                status=STATUS, generated_at_utc=daily.now().isoformat(), feature_cutoff_utc=cutoff, source_run_id=SOURCE_RUN,
                source_commit=COMMIT, original_native_forecasts=0, official_units=0, canonical_registration=False,
                publication_eligibility="INELIGIBLE", wagering_authority="OFF", action_authority=False, market_overlay=False,
                replay_run_id=os.environ["GITHUB_RUN_ID"], replay_source_sha=os.environ["GITHUB_SHA"],
                source_artifacts={key: dict(id=STAGES[key][0], stage_manifest_sha256=STAGES[key][1]) for key in (league,"raw-operational")},
                input_package_sha256=ctx["package_sha256"], player_availability_used=False,
                note="Independent team-history baseline; winner draws and fixed-parent margin/total laws are separate. No joint score paths.",
                rows=rows))
    daily.write(output / "manifest.json", daily.manifest(output))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--league", choices=("nba", "nhl"), required=True)
    for arg in ("stage", "operational", "output"):
        parser.add_argument("--" + arg, required=True, type=Path)
    args = parser.parse_args()
    reconstruct(args.league, args.stage.resolve(), args.operational.resolve(), args.output.resolve())
