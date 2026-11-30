# ATS earn-or-die agent evaluation — implementation contract

Status: **research execution ON · adaptive ATS weighting proposed · MARKET_OVERLAY_OFF · 0.0 official units**

This document is the contract for the `ats/` package: an adaptive model-selection
research system with separate competitions for moneyline, spread and totals. Its
purpose is to maximize forecasting capability, allocate ensemble influence by
verified product-specific performance, and retire underperforming configurations
without suppressing valuable research. It extends the existing settlement,
scoring, CLV and score-admission infrastructure rather than replacing it.

Wagering authority is OFF. Every artifact is `research_only` with
`official_units: 0.0`.

## Architecture

| Module | Responsibility | Extends |
| --- | --- | --- |
| `ats/identity.py` | `ats_claim.v1` immutable claim schema, timing gates, duplicate identity | `margin_contract` bound pattern, `discrete_research.digest` |
| `ats/quotes.py` | `ats_quote.v1`, frozen quote lineage (opening/decision/closing), separately logged execution prices | `margin_contract.validate_quote` reseal-detection |
| `ats/settlement.py` | Selected-side adjusted margin `A`, COVER/PUSH/LOSS (+HALF_*), paper returns | `discrete_research.outcome`, NFL contextual `settle_contract` |
| `ats/scoring.py` | Unconditional three-state Brier, conditional ex-push binary Brier/log loss, CRPS, matched-benchmark rewards, pilot composite | `docs/MARGIN_INTEGRATION_20261021.md` basis rule |
| `ats/coverage.py` | Every eligible fixture has a disposition; silent-withholding detection | accountability layer over claim streams |
| `ats/ledger.py` | Append-only `ats_agent_ledger.v1`, W-L-P, Wilson intervals, composite with explicit renormalization disclosure | JSONL ledger conventions |
| `ats/clv.py` | Price CLV and handicap CLV as distinct quantities; key-number weighting; cross-line CLV only at comparable contracts | `sportsim.core.market` odds math |
| `ats/weights.py` | Chronological blocked folds, matched-population restriction, per-product softmax weights, separate market overlay layer | — (net new) |
| `ats/gates.py` | Survival states, retirement on demonstrated out-of-sample underperformance, integrity quarantine pathway | gate/verdict conventions |
| `ats/pipeline.py` | Ordered gate chain: validate → timing → verified-score admission → settle → score → ledger | `docs/AGENT_SCORE_CONTRACT.md` |

## Binding rules

1. **Push is its own outcome.** Push refunds the stake (net 0). It is never
   scored as half win/half loss, and it is never silently dropped. Conditional
   (push-excluded) scoring is permitted only with an explicit named basis and
   denominator; unconditional settlement scoring always includes pushes. The
   ledger must never reproduce the `docs/MARGIN_INTEGRATION_20261021.md`
   defect of scoring unconditional probabilities on push-excluded survivors.
2. **Log-loss benchmark.** The correct reference for a binary 50% forecast is
   `ln 2 = 0.693147` (natural log), not 0.5 (`scoring.LOG_LOSS_50`).
3. **Submission timing.** A claim must follow quote observation and precede
   quote expiration and kickoff (`identity.check_timing`). Claims committed
   after kickoff or bound to later-observed quotes are REFUSED.
4. **Verified scores only.** A claim settles only against a terminal,
   verified score record (`pipeline._admitted`); anything else is PENDING
   (`UNVERIFIED_FINAL_SCORE`). Pregame forecasts are never reconstructed from
   postgame state (AGENTS.md R2/R3).
5. **Duplicate identity.** `(event_id, agent_id, model_id, model_version,
   pick, spread_line, settlement_period, settlement_contract_version)` is the
   duplicate-identity contract (`identity.identity_key`).
6. **CLV comparability.** Price CLV is valid only at the same handicap
   contract. When the closing main line differs and no closing alternative-line
   price exists at the entry handicap, CLV is `CLV_UNAVAILABLE` — never
   compare prices across different handicap contracts. Handicap CLV is
   reported in points, optionally key-number weighted (provisional heuristic,
   labeled `MARKET_IMPILED_APPROXIMATE`).
7. **No silent weight redistribution.** Missing components (ineligible margin
   distribution, unavailable comparable closing quote) yield explicit `None` +
   named reason. Composite renormalization happens only with full disclosure
   (`composite_basis`).
8. **Integrity ≠ performance.** Fabricated quotes, altered forecast hashes,
   leakage and confirmed timestamp manipulation trigger QUARANTINE regardless
   of predictive performance. Ordinary forecasting errors and insufficient
   evidence never quarantine an agent.
9. **Retirement requires out-of-sample evidence.** In-sample or raw win-rate
   arguments never retire an agent; frozen criteria + `out_of_sample: true` do.
   Retired and quarantined agents continue research-only shadow execution with
   `official_units: 0.0`.
10. **Append-only ledgers.** Records and gate decisions are sealed with
    `discrete_research.digest` self-hashes and appended, never edited;
    `verify_ledger` / `verify_decisions` detect tampering.

## Scoring dimensions (pilot weights — NOT validated)

| Metric | Weight |
| --- | --- |
| Settlement Brier (unconditional three-state) | 35% |
| Settlement log loss (conditional ex-push) | 30% |
| Margin CRPS | 20% |
| Closing line value | 15% |
| Simulated ROI | tracked separately |

Product-specific ensemble weights are learned from chronological,
matched-population predictive losses (`weights.py`). Market performance is
confined to a separate capped overlay layer so CLV-based weighting never
injects market information into the market-blind native forecast.

## Evaluation sample bands (provisional)

0–99 learning · 100–249 provisional · 250–499 degradation review ·
500–999 retirement/promotion review · 1000+ stability/subgroup assessment.
Retirement eligibility depends on power analysis and dependence-adjusted
uncertainty, not fixed counts alone.

## Acceptance checklist mapping

`tests/test_ats_acceptance.py` implements the 12-item regression checklist:
settlement orientation and push handling (items 1–5), unconditional vs
conditional Brier (6), timing/duplicate REFUSE gates (7–9), unverified-score
PENDING (10), cross-line CLV unavailability (11), and research-only
continuation for retired/quarantined agents (12), plus one full end-to-end
adjudication with ledger append and verification.

## Known limitations / deferred

- Wilson intervals assume independent binomial outcomes; correlated fixtures,
  repeated teams, selection effects and multiple comparisons require
  dependence-adjusted inference before any retirement decision.
- Key-number masses are approximate market-implied values, not calibrated.
- Cross-sport settlement law tables (NFL/CFB/NBA/WNBA/CBB/NHL puck line/MLB
  run line/MLS Asian handicap) exist in the design; per-sport regression and
  replay suites beyond NFL/MLS five-state coverage are deferred to the P2
  rollout.
- Harness healthcheck wiring for the `ats` modules is deferred; the package is
  currently exercised through pytest (`tests/test_ats_*.py`).
