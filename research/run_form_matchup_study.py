"""Run one hosted research fold and persist its fitted state, inputs and comparisons."""
import argparse
from collections import Counter
from hashlib import sha256
import importlib
import json
import os
from pathlib import Path
import subprocess

from research.form_matchup_study import evaluate
from research.form_matchup_reporting import summarize


def write_json(path, item):
    path.write_text(json.dumps(item, indent=2, sort_keys=True, allow_nan=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--league", choices=("nfl", "nba"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    adapter = importlib.import_module("research.form_matchup_" + args.league)
    games = adapter.load()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    for season in adapter.EVAL_SEASONS:
        dest = args.output / args.league / season
        dest.mkdir(exist_ok=False, parents=True)
        scored, held, info = evaluate(games, season)
        report = summarize(scored, args.league)
        info.update(league=args.league, season=season, code_sha=revision, inputs=adapter.SOURCES,
                    rates=adapter.RATE_DESCRIPTION, prices=adapter.PRICE_DESCRIPTION,
                    research_id="form_matchup_residual.v1", historical_original_asof_verified=False,
                    scope="historical research", action_authority=False, official_units=0,
                    feature_spec={"form": "Each side's attack relative to its past opponents' prior concession rate",
                                  "defense": "Opposing defense relative to its past opponents' prior scoring rate",
                                  "combined": "Both sets plus attack times opposing concession residual for each band",
                                  "lag_bands": [[1, 5], [6, 10], [11, 15]],
                                  "opponent_prior": "Mean of 5 to 15 preceding regular-season games",
                                  "fitting": "Training-only standardization, fixed ridge 32, no intercept; winner logit offset, margin and total point residuals"},
                    evaluation_spec={"controls": "retained model forecasts matched on all three heads",
                                     "winner": "binary Brier on decisive games, lower is better",
                                     "margin_and_total": "point MAE, lower is better",
                                     "price_bands": "post-forecast descriptive groups",
                                     "promotion": "diagnostic on reused historical seasons; later prospective evidence needed"},
                    history_policy="previous regular-season games, including prior seasons",
                    team_appearances_with_prior_season_history=sum(
                        any(s != season for s in p["seasons"])
                        for row in scored for p in row["profiles"].values()),
                    evaluation_exclusions_by_reason=dict(Counter(
                        reason for r in held if r["phase"] == "evaluation" for reason in r["reasons"])))
        write_json(dest / "fit-and-coverage.json", info)
        write_json(dest / "exclusions.json", held)
        with (dest / "event-comparisons.jsonl").open("w") as handle:
            for row in scored:
                print(json.dumps(row, sort_keys=True, allow_nan=False), file=handle)
        write_json(dest / "summary.json", report)
        write_json(dest / "hashes.json", {p.name: sha256(p.read_bytes()).hexdigest()
                                         for p in sorted(dest.iterdir())})
        print("RESEARCH_COVERAGE", json.dumps({k: info[k] for k in
              ("league", "season", "training_events", "evaluation_events", "evaluation_held", "paired_events")}))
        print("RESEARCH_METRICS", json.dumps(report["arms"], sort_keys=True, allow_nan=False))
        print("RESEARCH_PAIRED_CHANGE", json.dumps(report.get("paired_change_vs_baseline", {}), sort_keys=True))
        print("RESEARCH_PRICE_BANDS", json.dumps({
            "available": report["moneyline_price_bands"]["available"],
            "missing": report["moneyline_price_bands"]["missing_or_invalid"],
            "bands": {band: {"events": cell["events"], "decisive": cell["decisive"],
                              "baseline_brier": cell["arms"]["baseline"]["brier"],
                              "combined_brier": cell["arms"]["combined"]["brier"],
                              "market_brier": cell["no_vig_brier"]}
                      for band, cell in report["moneyline_price_bands"]["bands"].items()}
        }, sort_keys=True))
        with_summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if with_summary:
            with open(with_summary, "a") as f:
                print(f"### {args.league.upper()} {season} retrospective\n", file=f)
                print(f"Paired games {len(scored)} / {info['evaluation_events']}. "
                      f"Fit on {info['training_events']} earlier games.\n", file=f)
                print("| Arm | Winner Brier | Margin MAE | Total MAE |\n|---|---:|---:|---:|", file=f)
                for arm, measures in report["arms"].items():
                    print(f"| {arm} | {measures['brier']:.5f} | {measures['margin_mae']:.3f} | "
                          f"{measures['total_mae']:.3f} |", file=f)


if __name__ == "__main__":
    main()
