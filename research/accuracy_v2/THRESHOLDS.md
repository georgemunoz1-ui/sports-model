# NFL location and dispersion screens

RED/HOLD · NO_PICK · ACTION_OFF · 0 units · Market overlay OFF

Hosted research discovery runs `research.accuracy_v2.test_threshold_study`.
Read the pinned hashes and tie ID in `NFL_THRESHOLD_SOURCE` and five
`NFL_THRESHOLDS` entries for 2023, 2024, 2025, all 815 decisions and the
158 decisions with at least 12 percentage points of ML disagreement.
These cohorts overlap. The tie remains in source history and is excluded
from both ML arms. All scores cover the full game including overtime.

The QB score law uses earlier seasons for paired residuals and tie mass.
Compute the weighted native away margin and SD before joining any lines.
The recorded spread implies an away margin equal to negative raw spread.
The market SD proxy divides that margin by the standard normal quantile
of the power-de-vigged away probability. Zero and inconsistent signs
leave scale unidentified and exclude the game from both scale groups.

* `mu35` and `mu40` use inclusive absolute margin differences in points.
  Inspect `mu35_to_lt40` to see which games change classification.
* `wide` means native SD divided by proxy SD is at least 1.20. `narrow`
  tests the reciprocal independently. Near-even prices make the proxy unstable.
* `db` is native minus recorded ML Brier. `dae` is native minus spread-proxy
  mean absolute margin error. Positive values favor the historical reference.
  `rms_z` is root mean squared native margin error in native SDs.
  Values above one can also reflect location bias and conditioning on decisions.
* `db95` and `contrast95` are pointwise percentile intervals on the Brier
  gap and flagged minus remaining gap. Resample entire weeks within each
  season 5,000 times with seed 207, sharing draws across groups. Suppress
  intervals for fewer than two represented weeks or any empty resample.

No cutoff was optimized. An elevated loss in flagged rows alone cannot
justify a boundary. Check the contrast, incremental band, season stability
and sample support. Multiple comparisons, reused seasons, untimed prices
and the Gaussian proxy preclude adoption. Require independent prospective
validation and approval before changing any gate. The 12 pp quarantine stands.
