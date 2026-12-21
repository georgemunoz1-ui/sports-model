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

## Hosted results on December 20

[Research job 156407058508](https://github.com/georgemunoz1-ui/sports-model/actions/runs/50687563711/job/156407058508)
at 6e09f10. Positive excess Brier means the model did worse than the
historical reference. The interval compares flagged excess Brier with
the rest of the same cohort. Two missing scales are excluded only from
the full-cohort scale comparisons.

| Cohort | Screen | Flag / rest | Excess Brier, flag | Excess Brier, rest | Difference | 95% interval |
|---|---|---:|---:|---:|---:|---:|
| All | mu35 | 191 / 624 | 0.02981 | 0.00613 | 0.02368 | 0.00072 to 0.04513 |
| All | mu40 | 137 / 678 | 0.03814 | 0.00633 | 0.03180 | 0.00414 to 0.05841 |
| All | mu35_to_lt40 | 54 / 761 | 0.00868 | 0.01189 | -0.00321 | -0.03263 to 0.02680 |
| All | wide | 418 / 395 | 0.00430 | 0.01954 | -0.01524 | -0.02688 to -0.00320 |
| All | narrow | 117 / 696 | 0.00453 | 0.01292 | -0.00839 | -0.02483 to 0.00677 |
| ≥12 pp | mu35 | 135 / 23 | 0.03737 | 0.03951 | -0.00214 | -0.05744 to 0.05419 |
| ≥12 pp | mu40 | 112 / 46 | 0.03933 | 0.03368 | 0.00565 | -0.04289 to 0.05242 |
| ≥12 pp | mu35_to_lt40 | 23 / 135 | 0.02785 | 0.03936 | -0.01151 | -0.07176 to 0.04617 |
| ≥12 pp | wide | 75 / 83 | 0.02431 | 0.04976 | -0.02545 | -0.07247 to 0.02320 |
| ≥12 pp | narrow | 27 / 131 | 0.01612 | 0.04213 | -0.02601 | -0.08068 to 0.02351 |

The 4-point group had greater excess Brier in each year, though each
annual contrast interval includes zero. The 54 additional decisions
captured at 3.5 show no clear incremental signal. The wide scale group
had smaller excess Brier in all three years, opposite the proposed
risk interpretation. No screen separated risk reliably inside the
158 quarantined decisions. Keep 4 points as a candidate for prospective
testing only. Do not promote either location cutoff or the 1.20 ratio,
and do not clear any quarantine. These tests concern ML losses, with no
inference about ATS or totals qualification.

## Personnel and exclusions

See [team findings](TEAM_FINDINGS.md) for the three frozen sensitivity
checks. The open personnel ledger requires new evidence. Run 50683799818
was PR CI and skipped the weekly, NFL and readback jobs. The current
inactive-source adapter accepts only Sunday editions. A Monday observation
cannot qualify through this adapter. An approved same-day source and two
pregame starter bindings remain necessary. Successful shadow replay never
establishes native selected-QB injury consumption.

The seven excluded contracts reduce to two fixtures. Removing DAL–SEA
leaves zero of two over the disagreement screen. Removing the CBB fixture
leaves five of five. This range describes sensitivity to event composition.
It cannot identify selection bias. No grade or quote was reinstated.

