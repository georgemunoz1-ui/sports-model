# One cross-sport baseline for winner probabilities

The question is whether a frozen model improves on the margin-free price available at its own cutoff, on the **same decisive games**. The unit is a fixture, the endpoint is a difference in Brier score, and the direction is always home. NFL, CFB, NBA, WNBA, NHL, MLB, MLS and men's CBB are coverage labels in one table; a missing league is unknown, not a zero. A sport's settlement contract still determines whether a fixture belongs in the analysis. In particular, regulation three-way soccer is not a binary moneyline.

Run from the repository root with a new output directory:

```sh
python scripts/cross_sport_evaluation.py --from-table data/research/cross_sport/v1/evaluation.csv \
  data/research/external_review/*.json --output cross-sport-evaluation
```

Use the CSV for candidate observations, provenance, eligibility, and refusals. The JSON identifies the selected population, file digests, denominators, group estimates and interval status. The default is `same-cutoff`. An explicit `--cohort historical-snapshot` selects the separate audit of retained prices; it does not authenticate a quote clock or score the close. The same inputs and book produce the same observation table whichever population is scored. No report falls back from an empty primary cohort to a looser one. Inputs are not chosen by the winning team, observed score or largest edge.

## Admission and meaning

* The primary comparison requires a reviewed row export, the exact native pregame parent, verified model and teams, an official final, and both original prices for the same bookmaker, market, settlement, fixture and cutoff. The paired implied probabilities are normalized to sum to one. The independently reviewed quote evidence has to bind both sides to the frozen parent and original source bytes. A local hash, matching retrieval time, closing line or public upload is insufficient.
* A single home result is scored per event and eligible model. Opposite sides, retries and repeated exports do not multiply the population. Keep conflicting orientations, multiple incompatible price vintages, held events, voids and pushes visible. An NFL tie under a refund contract is not a loss or half a binary win; the model probability must be conditional on a decisive result. The file census does not establish full schedule coverage.
* Form the **paired** loss on the normalized home side: `d = (p_model - home_won)^2 - (p_no_vig - home_won)^2`. Lower favors the model; zero means equal Brier on this population. An event contributes a combined weight of one, split equally among its admitted model versions. Quote availability can select an easier or harder population. The estimate applies to the observed eligible fixture mix, not a hypothetical equally weighted set of sports.
* Fit a shared intercept, sport deviations and model-within-sport deviations. The intercept is the mean paired loss for the observed event mix; it equals the event-weighted raw mean by design. Replicated sport contrasts are centered on their own event-weighted subset, with the analogous rule for replicated models within a sport. A sport seen on a single slate retains its population weight but receives no fitted sport effect. The hierarchical information is in the **shrunk deviations**. Their variance components subtract sampling noise estimated jointly across Pacific slates. A model seen only as a sport's sole arm cannot be separated from that sport. Unidentified effects are withheld rather than filled with zero.
* Resample whole Pacific slates, keeping the arms of a fixture and sports played on that date together. Group comparisons use simultaneous bands for **sport minus pooled** on unshrunk contrasts; a point above or below zero alone does not establish a difference. Eight dates is a minimum reporting floor, not proof of power, independence between dates or calibration. Repeated teams, season drift, book coverage, model mix and prior looks limit generalization. Do not turn these descriptive intervals into promotion tests.

This endpoint compares probability forecasts. It is not pick accuracy, expected profit, CLV, or a probability calibration test. No per-sport analysis can add a numerator or fill a missing market, and no result registers a forecast. Closing prices remain a separate retrospective benchmark. Nonbinary outcomes, ATS, totals and realized returns require their own predeclared contracts and losses before they can enter a comparable population; never append raw margin errors or moneyline returns to this Brier population.

## Source enrollment and reproducibility

Review a prospective export under the existing forecasting and quote controls before extending an allowlist. The export hashes bind the native card and final sources; independent cutoff receipts bind each original provider snapshot. Include the event/model, exact period, side and line, clocks and identity, record missing fixtures, and predeclare the book and model population. A rerun of the same frozen evidence should reproduce the table and estimate. A new source or corrected input creates a new receipt. A successful CI job verifies behavior, not the existence of a populated authenticated cohort.

## Archived quote review (December 6 correction)

The [immutable first table](../data/research/cross_sport/v1/evaluation.csv) contains 226 source rows for 158 distinct fixtures. Of these, 68 November 30 rolling-export rows overlap the fixture inventory. The earlier review treated 111 sporting outcomes with displayed DraftKings prices as matched moneyline contracts. That classification and its paired Brier difference are superseded. No independent book-period, overtime/shootout or refund terms were verified for those offers. A decisive final does not prove what the book sold.

| Pacific slate | Sporting winner with a displayed pair | Verified contract matches | Source limitation |
|---|---:|---:|---|
| November 27 | 67 | 0 | Archive explicitly says house rules were unverified. |
| November 30 | 22 | 0 | The archived probability basis describes the model, not the book's terms. |
| December 4 | 22 | 0 | The review copied a league convention into each snapshot; the quote feed did not establish it. |

The 111 rows comprise CBB 54, NHL 25, NBA 20 and CFB 12. The successor retains each native sporting-winner probability, home result and model-only Brier (mean 0.196910 on this selected sample), and the two displayed prices and their normalized home share. It withholds the paired Brier/log loss and the operator's settlement, including for all 25 NHL games. Zero authenticated comparisons means no pooled difference, not zero difference. The other 47 fixture rows retain their original exclusions: 26 held/unsupported forecasts, seven final/identity holds, six missing prices, six ambiguous/missing pairs, and two NFL tie/refund holds. The separate 2,338-game published-consensus probability study and the true-CLV eligibility rules remain unchanged.

To produce the current classification from the pinned first table:

```sh
python scripts/cross_sport_evaluation.py --from-table data/research/cross_sport/v1/evaluation.csv \
  --cohort historical-snapshot --output historical-snapshot-replay
```

The retained CSV is a derived dataset, pinned to SHA-256 `87b6a4219d3a24ad9736705b45349688a91f5d6e16adf2d6522c0bbfb774da21`. New reports verify that input pin and emit a successor table using the current evidence rules; they do not rewrite the original or re-fetch primary evidence on this path. When the current rolling export contains the same source row, the harness rereads that original for strict checks instead of appending another observation.

For a source-level replay, supply the November 27 and November 30 end-of-night evidence archives, the exact Dec 4 daily-card aggregate from [run 47422956336](https://github.com/georgemunoz1-ui/sports-model/actions/runs/47422956336), the Dec 5 pregame/Dec 4 postgame evidence archive containing the final score payloads, and the tracked November 30 JSON export together. Only the explicitly pinned input archives are accepted. These are retrospective observations; neither the frozen table nor its checksum grants fresh cutoff-quote admission.

The [combined weekly price scorecard](CROSS_SPORT_PRICE_BASELINE.md) extends this table with independently classified closing evidence and a separate population estimate of selected-side price movement.
