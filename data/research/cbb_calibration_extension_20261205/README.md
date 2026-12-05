# CBB totals and prospective calibration

## What happened to totals

On three exposed development slates the frozen native full-game mean minus the final score averaged +1.02 points. The direction changed by date. These are retrospective observations.

| Pacific slate | Games | Bias | CRPS change with −1 | CRPS change with −6 |
| --- | ---: | ---: | ---: | ---: |
| November 23 | 27 | +3.39 | −0.118 | −0.144 |
| December 3 | 22 | −5.37 | +0.220 | +1.874 |
| December 4 | 17 | +5.53 | −0.190 | −0.596 |
| All three | 66 | +1.02 | −0.024 | +0.412 |

On December 4 the 16 regulation games had a mean error of +7.64. Their teams averaged an estimated 68.39 possessions against a trailing-five-game reference of 68.13. Relative to that reference, the symmetric point decomposition gives −0.40 from pace, +8.94 from combined scoring efficiency, and −0.90 from the difference between the native and reference expected scores. Using three previous games gives −0.87, +9.39, and −0.88. The remaining December 4 game had 36 overtime points. Overtime scoring raised the observed total. There is no retained player-availability input for causal attribution.

The published native model updates team total ratings from prior final scores. It does not independently forecast possessions or points per possession. The diagnostic compares the archive to each team's previous five Division I games using the combined score per possession and pace per 40 minutes. Both estimates are averaged across the two teams. Games with overtime or insufficient history retain their forecast score and CRPS but are excluded from this decomposition. Per-slate coverage and the three-game sensitivity are in [the event ledger](total-attribution.json).

The retrospective reconstruction uses the pinned hoopR schedule and paired boxes named in the ledger, plus the [retained ESPN final-box observations](historical_final_boxes.json). Prior reference games had to occur on earlier Pacific dates. Historic box snapshots were retrieved after those games. The reference did not enter the original forecasts. Possessions use both teams' average of field-goal attempts, minus offensive rebounds, plus turnovers and 0.475 times free-throw attempts. [Ken Pomeroy’s statistical definitions](https://kenpom.com/blog/stats-explained/)

~~~sh
python -m research.cbb_total_attribution --schedule /path/to/mbb_schedule_2027.parquet --boxes /path/to/team_box_2027.parquet
~~~

## Six-week calibration study

The [protocol](protocol.json) fixes December 19, 2026 through January 29, 2027. The earlier December 5–18 experiment keeps its own protocol. The extension withholds reliability bins and slope until its full window is accounted for and at least 500 unique decisive games across 28 Pacific slates qualify in the particular cohort. The two cohorts have independent counts. The first uses paired, authenticated, provider-designated closing prices from at least two books at the identical spread. The second uses paired DraftKings prices captured by ESPN before tip. Missing access to a paid feed leaves the first count at zero. No result confers wagering authority.

### Daily collection

Run from the research checkout. The native checkout must be at commit 7efcddbba8d7b5fcc410cb6c4120be1fce44c522. The issue command uses the original market-blind CBB capture, 100,000 paired draws per eligible game, and the offline verifier. It then binds a secondary ESPN/DraftKings price snapshot to the issued card. Preserve the five pregame files and witness the SHA-256 of pregame.json in a pretip remote commit. Retain raw research inputs and the native verification output with the issuance. A verified empty date retains its source census.

~~~sh
python scripts/cbb_calibration_study.py issue --date YYYY-MM-DD --native /path/to/native --work /new/native-run --out /new/pregame
python scripts/cbb_calibration_study.py grade --pregame /path/to/pregame --pregame-sha256 WITNESSED_PREGAME_SHA256 --native /path/to/native --out /new/grade
python scripts/cbb_calibration_study.py summarize /path/to/extension/day1/study-day.json /path/to/extension/day2/study-day.json --out /new/window.json
~~~

Grade takes a fresh capture of the ESPN summary, ESPN scoreboard, and NCAA scoreboard. It scores totals at every confirmed final. Where there are authenticated quotes, the existing verifier checks paired operator-designated closes. The public cohort uses the signed pretip spread and its own two-side prices. Preserve each grade attempt under a fresh name. Supply one version per date for window evaluation. A missing date or conflicting final remains visible. For the December 5–18 totals window use the existing research.cbb_holdout_summary module with the daily grade.json files.

For December 5 the [pregame receipt](../cbb_study_receipts/2026-12-05/pregame/pregame.json) binds the original 102 forecasts to 102 paired pretip public spreads. The opening receipt contains zero final results.
