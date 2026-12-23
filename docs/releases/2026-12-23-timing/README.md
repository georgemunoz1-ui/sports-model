# December 23 producer and price reconciliation

[Four distinct captures](reconciliation.json) · [29 game decisions](game-dispositions.csv) · [41 unmatched complete records](cbb-unmatched.csv)

The [December 22 Pacific manual run](https://github.com/georgemunoz1-ui/sports-model/actions/runs/51242965503) used revision 6fad9b6. Its initial board had 4,070 records. The refresh had 4,171 reported openers from Sportsbook Review (3,879) and SportsLine (292). All were retrieved after their starts, by at least 36 minutes on the refresh. No earlier price or native comparison can be inferred. Do not combine the two passes.

On that slate NBA had two finals and one game in progress. NHL had nine finals and two games in progress. CBB had 74 missed windows, 12 outside verified D1 pairs and one unresolved Alabama State–Hawaii start. CFB originally reported a generic failure. A separate replay of the bound season inputs reached the postseason model veto after 36,901 historical rows. That replay leaves the original receipt unchanged.

| December 23 Pacific local research | Complete records | Compared | Games with comparisons | CFB held |
|---|---:|---:|---:|---:|
| First study | 491 | 361 | 17 | 130 |
| Expanded study | 1,070 | 807 | 23 | 222 |

Both studies covered 29 fixtures and simulated 24 with 150,000 draws each. The expanded comparison count gained 341 ScoresAndOdds rows and 105 SportsLine rows. BettingPros stayed at 145. The additional 92 bowl holds came from ScoresAndOdds (72) and SportsLine (20). No study was a scheduled or native run.

CBB contributed 209 comparisons on eight games. WVU Tech at Marshall had only ten qualifying history rows against a minimum of twenty and zero matched prices. The other 41 complete records were ScoresAndOdds pairs. Twenty-one reversed the designated New Mexico–Boise State sides. Twenty for Alabama State–Hawaii belonged to December 22 Pacific. These exclusions preserve the approved orientation and clock rules. NBA contributed 598 on 15. All four bowls remain outside the approved model scope.

The same retrieval-by-forecast-cutoff and strict prestart test applied. The local history models have their own cutoffs and cannot substitute for frozen native forecasts. Of 1,070 complete prices and 807 comparisons, retrieval times cover 100% and verified publication times cover 0%. All five publishers, including VegasInsider, are consumer aggregators. Of the comparisons, 156 reported openers remain separate from 651 other observations. No closing, execution or authenticated sportsbook claim.

NHL's December 23 [calendar](https://api-web.nhle.com/v1/score/2026-12-23) records zero games. MLB, WNBA and MLS also have empty verified day scopes. NFL has no slate that day. Football-Data has 538 historical MLS Bet365 closing triples, including five ambiguous wall times. No live feed is certified. The MLS [next season](https://www.mlssoccer.com/2027mlssprintseason/news/2027-mls-sprint-season-schedule-unveiled) starts February 19.

[PR 232](https://github.com/georgemunoz1-ui/sports-model/pull/232) had eight successful checks, eighteen skips and one [failed health enforcement](https://github.com/georgemunoz1-ui/sports-model/actions/runs/51243543631/job/158285511050). RJ-005 still lacks six original WNBA slot mappings and pre-tip evidence. No archival exception. No qualification, registration, promotion, overlay or action change.
