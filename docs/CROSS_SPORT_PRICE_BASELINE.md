# Weekly cross-sport price baseline

Use one contract table and one random-effects population estimate. Sport, market, model/version and evidence vintage are grouping keys. A source-only closing record belongs in coverage; it does not become a native forecast or acquire an entry price.

```sh
python scripts/cross_sport_evaluation.py --weekly-baseline \
  --from-table data/research/cross_sport/v1/evaluation.csv \
  data/research/external_review/*.json --output week-review-new
```

The command refuses to overwrite a previous report. It writes **evaluation.csv** (full long table with refusals and source IDs), **scorecard.csv** (groups and matched denominators), and **summary.json** (one fitted population CLV and standard error, filter status, coverage and hashes). Each new weekly output also includes **source-notes.md**: cite it alongside the two CSVs. Its counts and CSV digests come from that same replay; its digest is in the summary. Original v1 replay remains available without the flag. A weekly review should run a reviewed revision against current evidence; record the commit, source changes, receipt and artifact hash. A dated report on old source bytes is not new predictive evidence.

### What the numbers measure

Let all probabilities refer to the prospectively frozen **selected side** of the same bookmaker, line, period and settlement rule. Use the decisive probability where the book refunds a push. Percentages in this paragraph are **percentage points**, not relative changes.

| Field | Definition and interpretation |
|---|---|
| Model–cutoff disagreement | 100 × (model − cutoff no-vig); the cutoff market relative to itself is zero by definition. A positive gap is not a demonstrated economic edge. |
| Model–close disagreement | 100 × (model − closing no-vig). A consensus value can inform retrospective comparisons; it is not the price offered to a user. |
| Selected-side market movement | 100 × (closing no-vig − cutoff no-vig). Positive means the selected side shortened. This is the primary probability-point CLV measure. |
| Entry-price comparison | Compare the original offered decimal price with the actual closing price on the identical contract. The entry/close price ratio and entry price valued at a fair close measure different quantities; neither is realized profit. |
| Outcome quality | On identical decisive observations compare Brier and natural-log loss; report outcomes, ties, pushes and abstentions separately. MLS regulation 1X2 requires all three categories, including draws. A points-only forecast has no implied contract probability. |

Example: model 60%, cutoff fair price 52%, close fair price 55% gives a model–cutoff gap of **+8 pp**, a model–close gap of **+5 pp**, and selected-side market movement of **+3 pp**. The differences have separate inputs and denominators. A game need not have a final for verified price movement; a final alone supplies no price evidence. A move from −3 to −3½ is not a new price of −3. A last-observed pregame quote is a proxy; never promote it to a true close from polling frequency.

The naive binary forecast is 50/50; always-home is a direction-only sanity check. A training-period home win rate is scored only where separately sourced. The fair market is the anchor, not a forecast of positive price movement. Standalone sources, prior OOF forecasts, actual frozen cards, provider-declared book closes, consensus, proxies and exact operator observations remain separately labeled. The same game may occur in several arms, products and sources. **Do not sum source rows for a unique-game denominator.**

### Population estimate and testing

Use the Gaussian random-effects estimator in `pipelines/cards/cross_sport_clv_pool.py`. It gives each fixture a total of one unit across admitted arms/contracts when forming cells. It fits market means, sport random intercepts and nested model intercepts when identifiable, using restricted likelihood and generalized least squares. The population mean gives equal weight to the represented, overlapping markets. Report its target and observed market mix. Unrepresented markets/sports cannot be extrapolated. The raw event-weighted mean is a separate descriptive statistic. Sampling covariance keeps the observations on a Pacific slate together; the conditional SE does not account for every source of parameter, season or team uncertainty. Overlapping markets, replicated sports/slates and identifiable sampling covariance are prerequisites. One model per sport aliases those effects. A null estimate is not zero CLV.

Six taxonomy fields distinguish verified lineage from observations and missing state: opponent-adjusted strength, availability, schedule, environment, market structure and line location. No close or outcome is a feature available at cutoff. Steam requires predeclared, timestamped cross-book evidence; reverse line movement additionally needs the relevant pre-cutoff public betting split and direction. Do not declare an unobserved feature absent or run exploratory filters on the observed winners. The pooled filter review is descriptive until an independently reviewed preregistration and adequate support exist.

Keep source replay, software verification, predictive validation and wagering authority independent. A t statistic near two or 200 observations does not establish power or authorize promotion. Use development-only variance and dependency estimates, a declared cohort and contrast, appropriate uncertainty/multiple-comparison control, untouched evaluation and separately authorized prospective evidence for a decision. HOLD; no wagers, official selections or units.

In the first run the NBA/CFB control-only closing-consensus comparison covered 2,338 distinct games (NBA 2,068; CFB 270). The paired model and market Briers were 0.213655 and 0.199579. NBA collection was about 30 minutes before tip per the publisher; this is a retrospective pricing reference. The separately sourced native NFL OOF panel covered 816 games, with 815 decisive results and one tie. Its market prices have unknown vintage. Within the NBA point-only study, 857 matched DraftKings spreads and totals support point errors, not probability CLV. Zero rows satisfied the recorded admission requirements for a frozen selected side, an authenticated same-cutoff quote, and an authenticated same-book close on the identical contract. Population CLV and its SE therefore stayed null. This counts admitted pairs in the reviewed inputs; it does not imply that no raw odds existed. A published consensus, a single-book archive without the required clock, and the last pregame quote we observed are distinct research references. None fills the true-close column.

See the [source inventory](research/CROSS_SPORT_CLOSE_SOURCES.md), [historical NFL intake](../data/research/cross_sport/sources/nflverse_reg_2023_2025.md), and [original matched Brier contract](CROSS_SPORT_EVALUATION.md) for the preceding benchmark and limitations. Published data require attribution; see the data directories before redistribution.

### Read the paired Brier result

The [card reader playbook](CARD_READER_PLAYBOOK.md) explains a single game's display. The historical uncertainty calculation instead compares two probabilities **on the same game**, for the home side and the same observed binary outcome. Use only the named, reused NBA and CFB control model versions in the Bet Better published-consensus cohort, full-game winner including overtime, with a decisive final. Each native game and publisher reference may enter once. Alternate models, prices of a different vintage, duplicate references, ties, spreads and totals cannot enter this contrast.

The per-game difference is `(p_native − y)² − (p_consensus − y)²`. Positive favors the published consensus; it is a difference in Brier units, not probability points. The overall estimate is the equal-game mean. Its descriptive 95% interval uses a CR1 standard error clustered by Pacific slate (normal multiplier 1.96). A group with fewer than eight slates, no pairs or no between-slate variation receives no interval.

| Matched control cohort | Decisive games | Pacific slates | Native minus consensus Brier | Descriptive 95% interval |
|---|---:|---:|---:|---:|
| Both sports | 2,338 | 316 | +0.01408 | +0.00901 to +0.01914 |
| NBA | 2,068 | 296 | +0.01170 | +0.00678 to +0.01663 |
| CFB | 270 | 20 | +0.03225 | +0.01505 to +0.04945 |

The published consensus had lower Brier on these matched controls. The combined interval is descriptive, not a confirmatory test of market efficiency for these sports or other markets. It accounts for dependence within a Pacific slate. Reused folds, repeated teams, serial dependence, missing pairs and retrospective quote timing limit the inference; subgroup intervals are not adjusted for multiple comparisons. No result above establishes an executable cutoff price, CLV, a change in the model, or a prospective edge. The summary records the two control IDs, native runs and digest of exact pairs (`6d6516b30b3c803ceca356b73085786b1752010a58203eeb308d4a00117fd2a4`).

Keep the separate NFL 2023–25 denominators visible. The native QB OOF panel contains **816 games, 815 decisive winners and one tied game**. At recorded spreads, 19 actual margins landed on the number and 797 did not; at recorded totals, five landed on the number and 811 did not. These are retrospective arithmetic comparisons. Operator push/refund terms are unknown. The 19 spread equalities and five total equalities record arithmetic at the quoted numbers; without operator terms and original contract receipts they are not certified push/refund settlements. The 797 spread non-equalities do not identify 797 decisive moneylines. [RinkMath’s published NFL Elo replay](https://rinkmath.com/nfl/predictions/) also names 816 regular-season games, but neither the event membership of its scoring populations nor the reasons for any exclusions have been reconciled row by row to this native QB model.
