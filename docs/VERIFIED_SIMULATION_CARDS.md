# Reading the daily simulation card

Open the simulation link in the downloaded board, or read `simulation-view.json`. Each native fixture has a disposition. All eight leagues use the same gate. A missing product does not erase a supported point estimate. The display does not authorize wagering or certify calibration.

| Evidence | What the reader gets |
| --- | --- |
| Verified score arrays, count, seed, sampler/version, model/event binding, input cutoff and pre-start writer | Median and central 50%, 80% and 95% empirical outcome ranges. Margin is designated home score minus away score. Total is their sum. |
| Matching provider-observed cutoff line with supported full-game settlement | Line marker on the score axis and win/push/loss counts and rates for the quoted side. Adjacent half-points are unpriced hypothetical thresholds on the same draws. |
| Exact opposite prices, same book, source and vintage | Compare the model's decisive probability W/(W+L) with proportional no-vig. All pushes gives no decisive probability. |
| No compatible score artifact, only winner draws or only an analytical law | No score zones, simulation settlement bar or simulated ladder. The main board retains verified independent points and labeled research comparisons. |
| No verified pregame forecast | No forecast or simulation credited. |

The display currently reads the replay-verified CBB paired-score archive, regulation MLS semantic goal arrays, and the separately identified semantic combined NFL final-score kernel. The NFL selected-QB binary model does not inherit combined scores. NBA, NHL, CFB, WNBA and MLB do not acquire a score-settlement adapter just by having plausible numbers or another arm's fitted law. Extension requires a reviewed artifact format, exact model/event/clock and settlement bindings, orientation and integrity tests. A simulated winner frequency is not a score simulation. Prospectively qualified probabilities and actionable prices remain subject to their original gates.

Qualification for a marker is intentionally conservative: provider observation equals the input cutoff, retrieval is no later than cutoff, and the exact quote is independently attested. The gate rehashes both the original source file and a separately reviewed batch receipt. That receipt binds event, frozen forecast row, cutoff, every snapshot field, and source file/hash. Only a digest enrolled by independent source review in `scripts/card_cutoff_evidence.py` is trusted; the producer cannot attest itself. No batch is enrolled in this rollout, so cutoff bars remain off until that evidence exists. Projection zones do not depend on quotes. A capture timestamp alone is insufficient. Two sides are required for no-vig; a single admitted side can still show empirical settlement. Unsupported split/quarter lines are not rounded. The summaries are research outputs, not evidence an offer could be executed.

## Postgame comparison

`scripts/rolling_external_review.py` now emits a separate `price_vintage_scoreboard`. The daily benchmark uses the frozen probability against same-cutoff no-vig; the optional retrospective close requires a separately hash-pinned archive. A moved line, missing book/time, simulation scenario or unsupported settlement cannot backfill the original contract. Neither a morning point nor a closing price creates a historical forecast. Rows lacking the actual parent input/writer clocks remain ineligible. Existing snapshot diagnostics are separately labeled.

For closing evidence pass `--closing-evidence closing.json --closing-sha256 <independently retained SHA-256>`. The JSON is a list of records with `event_id` and a normal full contract `snapshot` containing both clocks, teams, source digest, product, period/settlement, side, line, price, provider and explicit `vintage: CLOSING`. Supply a record per side; include draw for regulation 1X2. An archive hash proves byte identity, not independent proof a provider's claim was true. Only a verified final is scoreable. Matched pushes are counted, and binary Brier/log loss use only decisive settlements. Keep each market, model, side, book and vintage separate.

The aggregate readback reconstructs the simulation outputs from the retained stage evidence and checks both companions, both links and the existing board. Schedule/native identity reconciliation for NBA, NHL and MLS reports missing, extra and duplicate IDs. A matched provider census is not an independent full-slate certification.
