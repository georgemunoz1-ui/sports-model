# P0-A: daily writer and manifest enforcement

Implemented for review on November 29, 2026. This is a software admission contract,
not model qualification, a new forecast run, canonical registration, or action authority.

## Production path

`scripts/daily_card_workflow.py:finalize()` loads producer evidence through
`scripts/daily_product_source.py`, admits every record through
`scripts/card_product_gate.py:admit_record()`, and renders only admitted typed
records. Independent JSON/CSV/HTML readback and typed manifest validation happen
before the isolated staging directory is renamed to the immutable final path.

The source adapter resolves the actual Actions run/attempt and checkout commit,
checks the server archive digest and exact downloaded file census, verifies stage
identity and authority, and rechecks native retained draws. H1 research receipts
bind the native model, event, original writer clock, numerical values, source row,
inputs and stage. They do not assert provider authenticity, prospective
registration, calibration, or wagering eligibility.

Forecasts, betting evaluation, and external diagnostics use separate identities
and denominator keys: product × market × model × cohort × evaluation window.
Expected-only and rejected slots remain in coverage. An unreconciled source
census leaves the relevant denominator unknown. Point margin/total outputs remain
`POINT_FORECAST_ONLY`; missing heads remain visible. A complete forecasting
population cannot make the betting population complete. Both status axes and
their own expected/available counts are persisted.

## Persisted edition

| Artifact | Purpose |
|---|---|
| `products.json`, `.csv`, `.html` | Admitted records, coverage and labeled diagnostics; sanitized rejection display |
| `decisions.json` | Exact admission/refusal audit, including raw rejected inputs and their digests |
| `board.json`, `.csv`, `.html` | Compatibility forecast view derived from the same admitted records |
| `product_manifest.json` | Actual producer provenance, admission receipts, expected-census hash, metric registries and rendered file hashes |
| `manifest.json` | Existing raw-file SHA-256 inventory, preserved as a separate format |
| `report.json`, `expected_census.json`, `source_evidence.json`, `native/` | Scope, source evidence and preserved native research bytes; not additional eligible observations |

Manifest failure returns a nonzero exit, retains `<output>.failure.json` and
`<output>.failed`, and leaves no publishable `<output>` directory. Partial but
integrity-valid research editions retain the existing nonzero partial exit and
may be archived explicitly as partial. Retries cannot overwrite an edition.
The workflow uploads failure audits under a distinct NON-PUBLISHABLE artifact
name; a success-shaped upload requires the published typed manifest.

## Regression and CI

The exact supplied fixture packet is retained at
`tests/fixtures/product-gate-fixtures-v2.json` (SHA-256
`65d30108d8ddc2c95b2378ff25912e10760410e8004f3abd85898b297f97cd72`).
All 34 normative cases are exercised by `tests/test_card_product_enforcement.py`.
A8 is deliberately the original archive's nine-file hash/count replay, not a new
H1 admission. Every other normative case invokes the actual finalizer and checks
persisted outputs or an explicit non-publishable failure audit.

Additional controls test changed H1 values/clocks/models, malformed/nonfinite
inputs, missing renderers, interrupted writes, semantic tampering, immutable
retries, and evidence trust restrictions. Existing daily-card tests additionally
exercise the native stage adapter, substituting only external Actions I/O and
the native process fixture. No parallel test classifier decides acceptance.

Run from the repository root:

```bash
python -m unittest discover -s tests -p 'test_card_product_enforcement.py' -v
python -m unittest discover -s tests -p 'test_daily_card_workflow.py' -v
python -m unittest discover -s tests -p 'test_register_daily_card.py' -v
python -m unittest discover -s tests -p 'test_nhl_atomic_capture.py' -v
```

Daily Card CI runs the P0-A suite as a required step and retains case-level
writer/readback artifacts for 14 days. `P0A_EVIDENCE_DIR` changes only the test
artifact destination; it cannot enable fixture evidence in production.

The two new helpers live beside the daily writer in `scripts/`. The existing
`harness/` module registry and every other protected original under `data/` remain
byte-for-byte unchanged. The source-preservation and module audits remain active.

## Explicit remaining boundaries

The production settlement-law registry is empty until P0-B supplies reviewed laws
and authentic quote adapters. The synthetic NFL law is injected only at the test
I/O boundary; the production CLI has no fixture or permissive mode. This change
does not execute a missing native margin model (NFL-S1/S8), train a model, modify
selected defaults, or retroactively register the November 29 archive.

All admitted records require `NO_PICK`, `action_authority: OFF`, and zero official
units. Positive CLV never changes authority. Hosted CI, merge, and the first real
scheduled/manual producer readback are separate evidence milestones; local tests
do not establish any of those milestones or clear repository-wide release debt.
