# Cross-league research forecasts

Shared cards write `forecast_review.json` in start-time order. The daily CBB and NFL stages also publish the review for their pinned producers. The aggregate retains the frozen parent and its review and displays exact contract comparisons. A historical replay bears its actual creation time and cannot enter the pregame grading cohort.

| Sport | Numerical path in the default review |
|---|---|
| CBB | Verified native margin and total probability masses |
| NBA, NHL, MLS | Retained October research parents evaluated on current package features using the training prior, followed by the parent-specific empirical margin and total laws |
| CFB | Retained FBS week 2+ margin parent and residual law. A total requires a separately fitted head |
| WNBA | Regular-season selected parent plus the two retained August walk-forward error banks. The new empirical products are diagnostic |
| NFL | A complete selected-QB pregame bundle can execute the registered regular-season margin child. Unsupported parent modes and unavailable totals carry an explicit reason |
| MLB | Winner output. Run line and total remain unavailable until the final-score law models extra innings |

The NBA possession challenger runs an additional 150,000 paths when supplied a matching fitted state, pregame ratings, pace and availability impacts. Its one-point tie resolution and unvalidated personnel inputs limit interpretation. Raw scouting or player statistics stay external until a fitted transform explicitly consumes them. Alternative scoring assumptions, live observations and price snapshots have separate identities from the native forecast. The scheduled workflow covers five leagues. Other shared-card producers emit their review when invoked.

## Reproduce and grade

Run the usual shared card command. Add `--forecast-review-input packet.json` for timestamped external forecasts, research projections, scouting observations or exact prices. The daily NBA, NHL and CBB paths also extract available spread, total and winner quotes from retained pre-start ESPN board bytes. Receipt-only quote timestamps are labeled explicitly. Hypothetical alternate thresholds are displayed separately for each supported law. No price is assumed at a hypothetical threshold.

A packet carries `league`, `phase` and an `events` mapping keyed by native event ID. Each item carries `home`, `away`, `event_start`, `provider`, `source_sha256`, `observed`, and `retrieved`. A contract adds `kind=contract`, `product`, `settlement`, `side`, and `line`. Handicaps are signed from the displayed team's perspective. An NBA scenario adds `kind=nba_possession_scenario`, the existing v1.1 engine's `snapshot` and `fit`, canonical JSON `fit_sha256`, and `fit_available`. External forecast, matchup statistics, and research projection records use the respective kinds `external_forecast`, `matchup_statistics`, and `research_projection`. The caller retains source bytes for independently verifying packet provenance.

```sh
python scripts/review_frozen_card.py diagnostic_card.json review.json --context packet.json
python scripts/settle_forecast_review.py review.json finals.json grades.json
python scripts/rolling_external_review.py data/research/external_review/*.json
```

The finals JSON carries a league and a results array. Every result identifies the event ID, settlement, home and away teams, start, observed time, source SHA-256, FINAL status and integer home and away scores. The grader retains signed and absolute point errors once per model and event, and Brier/log loss per decisive named contract. Alternate thresholds and separate prices remain correlated observations. Official registration, settlement and wagering are separate.

For head-to-head rolling comparisons supply a common decision cutoff, phase, settlement and evidence scope on both frozen records. The scorer matches oriented thresholds and aggregates by model pair. Price and external benchmark comparisons retain their own denominators. Missing cutoffs on legacy snapshots prevent retrospective promotion into the paired-model comparison. Shrink-grid calibration and statistical qualification use prior slates and future holdouts.
