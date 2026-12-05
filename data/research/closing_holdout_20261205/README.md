# CBB closing lines and calibration

## December 4 retrospective

The same 17 games supply all four rows. All outcomes have public diagnostic final-score provenance. Lower Brier and log loss are better.

| Contract and evaluation point | Forecast | Brier | Log loss |
| --- | --- | ---: | ---: |
| Original spread | ATS challenger | 0.25325 | 0.69961 |
| Closing spread | ATS challenger | 0.25339 | 0.69988 |
| Closing spread | DraftKings paired no-vig | 0.24653 | 0.68620 |
| Either line | Constant 50% | 0.25000 | 0.69315 |

The challenger favored one side at 50–60% in every game. Nine of 17 favored sides covered at the original line. The slope estimate was −1.34, with a game-level profile likelihood interval of −8.26 to 4.60. One slate cannot support a slate-clustered interval or an assessment above 60%. The [reliability diagram](cbb_ats_reliability.png) shows the raw and recalibrated forecasts.

ESPN's DraftKings records include paired published closing sides for spreads and totals in all 17 games. Operator closing timestamps and independently verified overtime settlement terms are unavailable. Six spreads and thirteen totals moved from entry to close. The original total model's Brier at closing lines was 0.25984 and DraftKings' was 0.24902. The December 4 distribution challenger increased total CRPS from 8.8280 to 9.0121. See [paired scores](dec04_draftkings_paired_scores.json) and [total distribution diagnostics](cbb_total_distribution_diagnostic.json) for event and interval details.

From the repository root, verify the archived HTTPS responses, then regenerate the closing-line comparison locally.

```sh
python data/research/closing_holdout_20261205/verify_espn_closes.py
python data/research/closing_holdout_20261205/score_dec04_draftkings.py --output /tmp/dec04-closing-scores.json
```

## December 5–18 prospective window

The [protocol](protocol.json) fixes eligibility, exact-line selection, uncertainty and research thresholds. The ATS fit used 47 earlier games. A separate one-point downward translation of the total distribution was fitted on 66 development games through December 4. The December 4 totals result above belongs to the earlier challenger.

The [December 5 issuance receipt](cbb_native_issuance.json) covers 102 of 121 scheduled games. The first eligible tip was 17:00 UTC. The research panel was written at 07:09:43 UTC and independently replayed using 10.2 million paired draws. Eight games lacked a verified pair of Division I teams, ten had unresolved identities and one had a conflicting start time. The model used historical team results and excluded player and lineup adjustments.

The [opening grade](dec05_score.json) records coverage at issuance. The close adapter requires an entitled SportsGameOdds credential to acquire paired bookmaker closes. Later retrievals produce separate captures. At least two books must offer both sides of the same numeric line for a matched market comparison. Verified final scores alone suffice to evaluate the parent and shifted total distributions. Later slates require their own pretip panel. The December 5 receipt supplies no grades for the remaining dates.

To reproduce the opening window report, use a new output path. The command also accepts additional dated grade receipts as positional arguments, one version per date.

```sh
python -m research.cbb_holdout_summary data/research/closing_holdout_20261205/dec05_score.json --output /tmp/cbb-forward-summary.json
```
