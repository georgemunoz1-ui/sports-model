# Independent council diagnostics

The hosted readback lists every league, retained event and known gap. Missing controls stay held. An ML draw cannot establish ATS or total probabilities. Run the comparison downstream of frozen independent reviews, outside training, native selection and the blind packet. This change supplies tools for that separate comparison. It does not schedule new jobs, activate model fits or write to the registry.

## Pregame

Use an independently checked complete schedule and a fresh frozen export. Reconcile the event census including holds against independent dated provider IDs. Verify source capture clocks, provider identity, model and evidence hashes and chronology before signing the export. Retain the original reviewed packet, independent digest and private source bytes. The digest protects a specific version and does not prove credibility or completeness by itself.

```sh
python -m scripts.council_postfreeze review.json --sha256 "$REVIEW_PIN" --epm private/receipt.json --output new-review.json
```

The input format is council.frozen.v1. The executable fixture in tests/test_p0p1_council_postfreeze.py demonstrates a full record. The export carries date_pt, cutoff_utc, frozen_utc and events. Each event includes league, event_id, home, away, start_utc, status, contracts and arms. Keep held and missing games with empty maps. Use exact provider abbreviations for NBA. Contracts have an observation time observed_utc, settlement rules and a line for each of ML (null), ATS (home handicap), TOTAL (points). NBA uses NBA_FULL_GAME_OT. Include the original quote ID, prices, book and capture digest with a contract. Compare only like periods and rules. Independent quotes and verified settlement remain mandatory for formal market evidence.

Each separately identified arm repeats the event identity, issued_utc and a products map. Product entries repeat the contract line and rules, with optional points (home margin or game total) and/or wpl (home or over win, push, loss). Retain source IDs, input clocks and independent receipts in the original archive. Use this export for two-way W/P/L only. Hold regulation three-way, split lines and unsupported products here and report their native evidence separately. A point-only opinion is restricted to a diagnostic direction. No majority selection or conversion from winner probability to a margin is performed.

### EPM

Use an authorized, dated Dunks & Threes snapshot. The optional private receipt JSON refers to local files relative to the receipt. Its keys are source, source_sha256, snapshot and schedule. Schedule is the independently verified raw ESPN NBA scoreboard. Source and snapshot can name the same normalized JSON export. For an image or other original, include transcript_sha256 in the trusted receipt and source_sha256 inside the reviewed transcript. See scripts/epm_snapshot.py for canonical hashing and tests/test_epm_snapshot.py for examples. Check the provider, publication and actual capture clocks and transcription separately. Never commit private material. Do not use a later observation to replace missing pregame evidence.

Use separate authenticated receipts for distinct captures. The verifier checks the complete source, including all event clocks. If any game in a mixed snapshot has started, obtain a separate still-pregame receipt for remaining games. Preserve the prior sealed observations. Omit --epm if no authorized evidence exists. Missing, conflicting, post-start or unverified observations cannot be consensus. Use the precise home margin even when rounded scores suggest another spread direction. A sum of rounded scores carries uncertainty near the total. Minnesota and the Lakers on December 14 illustrate why means, settlement frequencies and 50 percent abstentions require separate records.

## Paired outcome review

Run only after final results have independently verified settlement and the pregame identities were locked before start. Never create a reviewed probability from an agreement count. Use the full schedule as denominator and a separate export for each version and settlement convention.

```sh
python -m scripts.council_paired_evaluation frozen-probabilities.json finals.json --pregame-sha256 "$CANONICAL_DIGEST" --output new-results.json
```

The probability and final schemas are documented in that module and its tests. Archive the original canonical probability digest at freeze. Keep discretionary flags on evaluable controls separate from mandatory holds and missing evidence. Report binary Brier on non-push probability models, the sum over classes for W/P/L, log loss and reliability by bin, paired score errors, precision and recall of flags, correct calls flagged and retention. Compare results on identical IDs, start, cutoff and line. Preserve nulls and exact counts. Report signed home and away errors separately, including cases where a correct direction hides a large point error. Never tune from a single slate. Use subsequent untouched chronological periods for validation. This procedure grants no release, registration, publication or wagering authority.
