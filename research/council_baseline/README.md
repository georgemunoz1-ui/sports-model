# NFL disagreement audit · historical only

The 104 games have absolute native minus no-vig market moneyline gaps from 9 percentage points inclusive to 12 exclusive. The paired difference is (native probability − outcome)² minus (market probability − outcome)², with positive values indicating higher native loss. The direction column is that difference less the squared probability gap. Use the away side once per game. The archive covers 2023–25 regular-season games and is untimed discovery evidence. It supplies zero certified forward observations.

## Evidence

- [GitHub Actions run 50767495085](https://github.com/georgemunoz1-ui/sports-model/actions/runs/50767495085), attempt 1, artifact 17423592101. Retrieved ZIP SHA-256 0db87bf758ffffa519c6747d2719f7071eea32f1f05de9e6f9407c0537cee297 matched GitHub. The discovery readback records checkout deececd0962aa15feab1e990fd891ca9fec208d3.
- The 815-row discovery JSONL matches the readback SHA-256 7e282d76e58453440b58d29951714e54f0f633306f672063ef3c94f4ea7bca5f. The [schedule source](https://github.com/georgemunoz1-ui/sports-model/blob/deececd0962aa15feab1e990fd891ca9fec208d3/data/research/cross_sport/sources/nflverse_reg_2023_2025.csv) matches the readback SHA-256 fa0dd06dee3d1397b33bc5986827a47658e54d1775a12165e44ca5b2e926400d.
- A short-rest flag means either team's previous same-season regular game was fewer than seven calendar days earlier. Openers are unflagged. The historical walk-forward subset is reconstructed as 2023 week 8 onward. This reproduces the supplied 93-game figures and both nested rest cohorts. It is distinct from the hosted broader 4–<12 pp fitted adjustment. No timestamp certification or preregistration is inferred.

## Intervals

Run python nfl_bootstrap.py with NumPy 2.3.5. Inputs are nflverse.csv, discovery/nfl-ml-readback.json and discovery/nfl-ml-discovery.jsonl. The script writes nfl_events.csv and nfl.csv. In each cohort resample either complete games or complete season-week clusters with replacement, using as many draws as observed clusters. Preserve paired differences within each cluster and divide each replicate's sum by its resampled game count. Use 50,000 replicates per scheme, NumPy default_rng seed 20261221, and the 2.5th and 97.5th percentiles. Width is upper minus lower. These are newly calculated, unadjusted, descriptive intervals across overlapping cohorts. They are not simultaneous tests or qualification checks.

Both intervals exclude zero on the positive side in three groups, the full 104 games and the neither-short cohorts of 75 and 85 games. The 93-game walk-forward interval crosses zero under week clustering. Both short-rest estimates cross zero under both schemes. The 19 short-rest games span 17 season-weeks and the 18 walk-forward short-rest games span 16. Their week widths are about 2.68 and 2.82 times the audited 75-game week width. Direction changes sign in sample, with insufficient evidence to promote a short-rest adjustment.

The Dec 20, 2026 totals.csv is the supplied PR207-Dec20-Totals-Audit export. forward-qualification.json is the archived PR #207 test, artifact 17423592101. Both are references only. Supply optional, newer files of the same name in the run directory to supersede a reference. No projections, gates, coefficients or actions are altered.
