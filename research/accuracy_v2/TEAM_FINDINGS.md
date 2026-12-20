# December 20 NFL disagreement review

**Diagnostic only. Retain quarantine, all original grades and RED/HOLD.** The frozen
arithmetic identifies model drivers. Neither actual starter identity nor the reason a
book priced a team differently can be inferred from a coefficient.

## Away win probabilities and change in percentage points

| Fixture | Base % | QB model with QB terms centered % | Intact QB % | Fair snapshot % | Refit pp | Direct QB pp | Gap pp |
|---|---:|---:|---:|---:|---:|---:|---:|
| CLE at NYG | 72.1203 | 64.3791 | 60.3563 | 44.4720 | −7.7412 | −4.0228 | +15.8843 |
| DET at MIN | 50.6882 | 49.5265 | 59.1720 | 38.1213 | −1.1616 | +9.6455 | +21.0507 |
| DAL at LA | 39.4991 | 44.6496 | 47.0253 | 34.6619 | +5.1506 | +2.3757 | +12.3635 |

Reconstruct each fitted home logit from the intercept and centered contributions,
then compute away probability as 1/(1+exp(logit)). Move first to the QB fit
with all five qb_ contributions zeroed, then restore them. This ordering
attributes the shared-feature and intercept change to refitting. The split on
the probability scale depends on ordering. Centering is a sensitivity test,
not a replacement forecast or an assertion about the real starter.

- **CLE** already exceeds the screen in the base arm. Home point differential
  and success terms contribute −0.52637 and −0.26452 log odds. Centering just
  those two terms in the intact fit lowers CLE to 40.84%. The QB terms reduce
  the disagreement. Verify historical state shrinkage and opponent strength
  before considering any adjustment.
- **DET** crosses the screen when the direct QB block is restored. The centered
  gap is +11.4052 pp. QB quality difference alone contributes −0.35446 home
  log odds. Audit the consumed −0.101186 quality difference against both
  confirmed starters. The base gap itself is +12.5668 pp.
- **DAL** gains more through refitting than direct QB terms. Home point
  differential still favors LA (+0.26569 log odds), but its contribution is
  0.1121 smaller than in the base fit. The −6 rest differential contributes
  −0.13657. Centering rest alone drops DAL to 43.64%. The retained ESPN
  summaries support the rest signs and magnitudes for all three games.
  Centering only the missing-weather flag (−0.094405 in every game) takes
  DAL to 44.68%, a +10.02 pp gap. Temperature and wind remain imputed.
  These individual sensitivities overlap and must not be added.

## Estimator conflict

The Gate snapshot records CLE away 60.187%, DET away 59.255%, DAL **home**
53.385%. Against same-side fair probabilities, the away gaps are +15.7150,
+21.1337 and **+11.9531 pp**. DAL crosses 12 pp only under some estimators.
The #113 LA simulation was 53.089% and the #119 LA simulation was 53.116%.
Neither matches the Gate number. Both analytic LA estimates are 52.97469%.
Keep the frozen analytic comparison and separately label the Gate discrepancy.
Require a bound estimator and draw receipt before claiming a match. Never
reclassify or release a hold based on the more convenient estimate.

## Reproduction and source limits

Run `python research/accuracy_v2/team_replay.py Dec20-113-NFL.json`.
The script checks the README card digest, event, orientation and both logit
identities to 1e-12. The embedded comparison values are transcribed from the
12-row NFL ML Gate extract (gate.txt SHA256
0ac608ee714807bda525f2e72948480f75c0b70fdd0181cbe6f1835acc3b59bc),
rows 42, 189 and 123 respectively. The DraftKings snapshots were recorded
at 17:33:45Z for CLE and 19:06:20Z for DET and DAL, after the 10:43:33Z
model cutoff. These are neither authenticated closes nor synchronized quotes.

Secondary checks used Dec20-119-Research.zip member
nfl/card/diagnostic_card.json and December-20-2026-Council-Evidence.zip
members provider/NFL:401873130, 401873138 and 401873136. Each summary
matched its retained .receipt digest. Latest prior kickoff dates in US
Eastern time (home/away) were Dec 13/13, Dec 10/13 and Dec 13/7.
Summaries arrived around 13:33Z, after the forecast cutoff. They are
cross-checks only. All three #113 rows have empty starter adjudications,
pending final inactives and no roster bundle digest. Preserve the personnel
hold until a pregame source and exact inference binding exist.

CLE's Gate probability also matches the retained 100,000-draw binary
estimate from run 50612198526 attempt 1, card SHA256
0f80ecd2c3fa80c1f3cde831a0ce7f9c879155a8cf19fc2612e2118e67edec21.
The earlier card has the same CLE analytic probability as #113. A numerical
match alone cannot establish the Gate source. The replay leaves all three
Gate draw bindings unverified.
