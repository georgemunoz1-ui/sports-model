# Council experiments, version 1

Design frozen before calculating challenger results on 22 December 2026. This is retrospective, untimed discovery. Prior baseline scores were known. No result is a confirmation sample.

## Completion experiment

Compare an evidence-based planner with the best fixed order of six fallback routes, a common prerequisite and five attempts. Enumerate 128 possible receipt patterns, then reverse the reliability of the chart provider. The design is deliberately favorable to learning about a common outage. Run real artifact recovery separately. A task succeeds only when every requested output passes its own check. No retries of the same route, voting to overrule missing evidence or early stopping after one failed product.

## Forecast experiment

Use NFL 2019–22 regular season archive to initialize the scores-only team model and freeze the QB residual reference. Compare 2023–25 NFL regular seasons as one development replay. Group by season and week, sort event IDs, predict a whole week before updating any state. Assume prior weeks have resolved. Exclude ties or pushes only from binary scores for their own product. Orient home win, home cover and over. Measure event-matched Brier and natural-log loss, accuracy on non-neutral calls and disagreement. Compare to paired proportional no-vig prices after forecasts freeze. Resample whole weeks 2,000 times for descriptive 95% intervals. No optional exclusions. No CLV without paired opening and closing clocks.

* Reference uses archived out-of-fold QB home probability. For ATS and total use QB means plus the frozen empirical residual distribution from 2019–22, rounded to the nearest integer before settlement. These are new diagnostic conversions. The historical QB model is a proxy for the incumbent.
* Switch v1 on ML only uses eight fixed-share maps, hazard 1/48 and likelihood power 0.7. It tests whether reliability drifts. It shares the QB signal.
* Independent v1 uses only team identities and prior final margins and totals. Predict home margin 1.5 + home strength minus away strength. Predict total 45 + both team tempo effects. For each team update strength by ±0.08 times margin surprise clipped to ±21, and tempo by 0.055 times total surprise clipped to ±24. Retain 60% across seasons. Use this model's own 2019–22 errors for all three products.
* Pool v1 combines 65% reference and 35% independent probability mass before conditioning on decisive results. Fixed weights test diversification without tuning. No model can see a price or the current outcome. The total and spread line enter only through settlement.
* A >90% side agreement flag triggers redundancy review. No winner selection, automatic promotion, registration or wagering. No version changes after seeing these results.
