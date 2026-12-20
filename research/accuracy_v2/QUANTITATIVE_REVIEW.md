# Distributional forecasting review

RED/HOLD · NO_PICK · ACTION_OFF · 0 units. These comparisons have no route to publish, approve, size or execute. No registry, card, live model, or approval threshold changes.

## Hosted evaluation

Run `python -m unittest discover -s research -p 'test_*.py'` in hosted research-tests. The archive checks use the SHA-pinned inputs in empirical.py.

* NFL_VALIDATION_V2 scores expanding prior-season joint QB forecasts from 2020 through 2025. The 2019 season initializes the residual pool. Compare with the discrete empirical distribution of earlier finals. Keep both teams' residuals paired. Grade the exact weighted score measure, including ties and pushes for distribution scores. Binary skill conditions on a decisive settlement. Spread and total thresholds come from 2023–25 untimed records. A second grading-only comparison uses Power de-vigged recorded home, home and over prices on matched decisions. The untimed reference is ineligible for gate or execution claims.
* NFL_EMOS uses a separate 2023–25 window. Train Gaussian location coefficients and nonnegative variance terms on earlier seasons only. Compare with separate QB and Kalman Gaussian marginals using prior residual SDs. Dynamic ratings update between weeks, using a synthetic weekly ordering and nominal home designation. Error correlation checks diversity. These marginals do not replace the integer settlement kernel.
* Both tests reuse historical data. Neither establishes point-in-time personnel availability. Retain held event IDs and report sample sizes. Require independent prospective evaluation before adoption.

## Interfaces and limitations

* oos_audit.run_oos_lambda_audit returns scores for the same retained per-game predictions used by the current gate. oos_bss compares deployed blends with paired fair prices. Optional weight applies to diagnostic metrics only. Game bootstrap intervals condition on the fitted histories. The approval bootstrap still resamples dates. No ratio for missing or zero reference loss. Inspect ten-bin frequencies and bin correction when individual probabilities are nearly unique.
* scoring.crps_discrete accepts unnormalized nonnegative masses. Sorting costs O(K log K), followed by a linear integral. For optional per-arm scores supply observed and distributions keyed by native, fair or blend with draws and optional weights in the same units and period. Missing distributions have explicit counts. MIS80 combines interval width with a tenfold penalty on miss distance.
* fundamentals provides score-only Kalman and Davidson models for all nine tracks. Priors are provisional. EB, basketball component and RAPM helpers require separate verified samples. counts and dependence compare pooled score laws within one league and period. Student t and Gaussian copulas hold empirical marginal ranks fixed. Discrete ties limit identification. Neither is a fitted matchup model.
* select_pick.calibration_diagnostic reports a Venn-Abers pair only. Width measures sensitivity to the hypothetical label. It is not a confidence interval. Compare postcal challengers on a later untouched cohort. Split-conformal coverage requires exchangeability.
* market_research consumes independently verified prices. Ladder inversion estimates marginal location and scale under a Gaussian assumption. Never infer joint correlation from those fits. Evaluate decision-time residuals separately from closes. Near-selection attribution, CUSUM, cross-venue lag and markouts are retrospective only. Calibrate drift thresholds before use.

## Evidence still needed

Require matched, dated cohorts for CFB-FBS, CFB-FCS, NBA, WNBA, CBB, NHL, MLB and MLS. Do not transfer the NFL results or WNBA residual-only sample. Retain QB and injury holds. Resolve missing recovery receipts independently of statistical work. Sparse ticks, absent real fills, and rare replacement starts cannot support flash-cascade attribution, live adverse-selection filters or individual causal effects. Reserve rest/travel for a separately designed overlap and cross-fitting study. Keep portfolio sizing disabled.

## Council follow-up on December 20

Research run 50679576349 at 42de3c6 replicated 815 ML, 797 ATS and 811 totals decisions.
Use the same hosted research suite for the paired estimates. For an independent
CSV readback on a hosted checkout, run

    python -m research.accuracy_v2.paired_calibration --csv paired.csv
    python -m research.accuracy_v2.brier_decomp_audit --csv paired.csv --bins 10

Rows are one home win, home cover or over per game and market, conditional on
decision. Keep the threshold, game ID, season and side. The input needs aligned
model_prob, market_prob, outcome and market columns. Pushes are excluded.
The raw Brier gap equals reliability gap minus resolution gap plus the difference
in within-bin corrections. The correction averages forecast variance minus twice
forecast-outcome covariance inside bins. Inspect five and twenty bins as sensitivity
checks. Attribution is descriptive and depends on binning.

| 2023–25 | Δ Brier | Δ reliability | Δ resolution | Δ correction |
|---|---:|---:|---:|---:|
| ML | .0116782 | −.0006184 | −.0122690 | .0000275 |
| ATS | .0083284 | .0117240 | .0040799 | .0006843 |
| Total | .0088124 | .0094878 | .0014312 | .0007559 |

The shadow slope minimizes prior-season log loss with unit ridge toward one,
constrained to [0,1]. It uses only the native probability and past binary results.
Train first on 2023, then expand through 2024 for 2025. Paired intervals resample
games conditional on fitted history. These are reused seasons with untimed prices.

| 2024–25 | n | Native | Shadow | Archive | Shadow skill vs archive, 95% interval |
|---|---:|---:|---:|---:|---:|
| ML | 543 | .218994 | .219494 | .205819 | −10.72% to −3.01% |
| ATS | 539 | .259234 | .250216 | .250358 | −0.68% to +0.79% |
| Total | 541 | .259951 | .250299 | .250105 | −0.73% to +0.61% |

Retain ML unchanged. Both attenuated spread and total scores exceed the constant
0.50 probability loss of .25. Neither establishes predictive lift over the archive.
Require prospective date-clustered validation before any promotion.

The separate track audit verifies the pinned historical snapshot and nine selector
responses. It counts exclusions and keeps missing cells null. Only 111 historical
ML pairs are available in that table. None is authenticated at the forecast cutoff.
Do not pool them with the NFL comparison. Weekly personnel receipts describe
source coverage only. An OUT contradiction remains a hold. The selected QB arm
does not consume these injuries or confirm starters.
