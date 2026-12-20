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
