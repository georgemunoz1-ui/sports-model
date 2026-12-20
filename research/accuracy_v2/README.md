# Accuracy research v2 · December 20, 2026

RED/HOLD · NO_PICK · ACTION_OFF · 0 units · market overlay OFF. Opt-in
diagnostics only. No default or registration changes. Run from the root with
`python -m unittest research.accuracy_v2.test_accuracy`.

## Addendum 13 verification supplement

The available December 18 snapshot (6) ends at Addendum 8. This supplement
records the supplied Addendum 13 claims separately. The intervening ledger
and original live module were unavailable. The reconstruction uses full
precision and rounds only the display line. No live state is a new forecast.

JAX lead 6, 32 regulation minutes left, user-supplied live spread −6.5 and
74.3% ML. With +4.5 pregame the expected margin is 3.60 and the continuous
proxy is 64.25% (gap +10.05 pp). With the Dec20-Updated.csv 17:33:45Z DK
+3.5 quote these are 4.1333 and 66.25% (+8.05 pp). A spread treated as
the mean implies +0.9375 pregame margin. This is a diagnostic assumption.
The two prices need contemporaneous receipts. Other Q2 states unavailable.
The pregame sign guard requires matched implied probabilities. A missing
or inverted pair blocks comparison. MLB requires outs and an explicit SD.
MLS requires separate three-way settlement. No OT or SO projection.

## Frozen NFL audit

Dec20-113-NFL.json SHA256
2da3293d0557db5f558427b6780b451df6d4b5669e9cbead506b7b7de7dfd5b1.
Compare 1 minus qb_home_probability against Dec20-Gate.csv ML fair_prob
in away orientation by event ID. Quotes at 17:33:45Z for early games and
19:06:20Z for later games. Not closing lines. Positive gaps favor away.

| Away | Gap pp | Base to QB away pp | EPA matchup feature |
|---|---:|---:|---:|
| JAX | 22.18 | 0.61 | −0.090 |
| CLE | 15.88 | −11.76 | −0.086 |
| DET | 21.05 | 8.48 | −0.039 |
| DAL | 12.36 | 7.53 | 0.121 |
| ATL | −4.20 | 1.77 | 0.349 |
| NYJ | −6.76 | 6.12 | 0.073 |

Four of nine road dogs and zero of three road favorites cross the chosen
12 pp threshold. CIN −6.81, NYJ −6.76 and DEN +3.78 are the favorites.
Retain all 12 for grading, including all eight early games. Match closing
prices separately and report a 0.25 binary Brier baseline. No causal claim.
All 12 team-key pairs match. All QB confirmations are schedule only, reports
not acquired, final inactives pending. Zero unknown-QB counts do not prove
active starters. JAX and CLE have leading negative home logit contributions
from point differential and success rate. DET's largest is QB quality.
DAL's point differential favors home. Keep HCA unchanged. Require effective
play counts and earlier-date prior fitting before using shrinkage. Winner
draws cannot feed joint_settlement. Require paired final scores from one
separately approved joint arm.

## Calibration protocol

December 17 graded log, excluding Final/OT, sample SD of actual minus native
margin was NHL 3.38 (5), CBB 13.60 (11), NBA 10.00 (3), NFL undefined (1).
These are screening data only. No proof of regulation-target comparability.
Require regulation ledgers for all tracks before adopting a fit. Keep CBB
0.25 ATS slope experimental and no blanket total shift. Compare matched
fresh pregame pace/OT candidates against native using pace_ot_audit.
MAE is diagnostic only. Proper scores and fresh-date validation remain due.

Use evaluate_sides with explicit fee-adjusted probabilities and frozen
preferred flags. Supply quote arguments for compare on NFL fresh rows.
ROI is conditional on a decision. Multiply by 1 minus push for expected
return per amount risked. Retain the issued rows outside the game cap.
For run_oos_lambda_audit freeze first_test_date and use one decided side
per snapshot, fair_prob at issuance and actual resolved_on dates. Preserve
pushes/voids separately. Use all buckets together for BH. OOS counts only.
The reported lambda is a mean of deployed folds. The bootstrap resamples
whole dates jointly, weighting Brier by observations. Small date samples
and overlapping training histories limit interpretation. No real bucket
has been admitted by these synthetic tests.

## December 20 council integration

Both Daily Card NFL scopes attach nfl-personnel.json and nfl-joint.json
before sealing the stage. Research-only never invokes the ordinary contract
publisher. The frozen native winner and already issued receipts remain
available for uncensored grading. The original injury-unaware QB model
receives no imputed substitute. New ordinary contracts require linked team
IDs and a verified weekly report without a contradicted or unresolved QB.
Those checks establish eligibility for research evidence only. They do not
confirm a starter. The optional Sunday inactive edition can contradict an
assignment. Other days have no inactive edition adapter.

The NFL full-game challenger uses the selected QB prediction heads and
1,871 paired historical QB residuals, including OT. It rounds team scores
before settling all six sides, aligns decisive winner mass to the parent,
and estimates tie frequency with a Jeffreys prior. It requires one matching
DraftKings capture, checks the spread direction, and flags a 12 pp
absolute gap against Power fair probability. Retrieval-only prices and
an unconfirmed starter never authorize selection. The challenger has no
registered predictive qualification. No other arm receives its residuals.

The existing research coverage job retains accuracy-v2.json and links its
digest from research-coverage.json. It checks event coverage, side symmetry,
mass, authority and source identities separately from native winner counts.
It computes historical residual diagnostics from pinned sources. Legacy
grade receipts lack paired executable clocks, so the OOS gate stays held.
A new model, settlement contract, or later snapshot cannot multiply the
same event inside an OOS bucket. Whole-date resamples include unfitted
dates with zero weight and suppress admission if a date lacked a fit.

Run python -m unittest discover -s research -p 'test_*.py' and the NFL
personnel and scheduled contract tests. Verify the ordinary scheduled
artifact before claiming observed production coverage. No change to
registry, fitted defaults, scheduling, market overlay or wagering authority.
