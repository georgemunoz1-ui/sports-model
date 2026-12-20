# Daily execution anti-regression: independent readback (increment 1)

This is a research-only, fail-closed audit, separate from the native producer and PR #134's product-admission writer. It never changes forecasts, defaults, registration, archive, or action authority.

The readback workflow runs on completed main-branch scheduled/manual Daily Card Generation attempts. It checks the exact run/attempt artifact names, manifest file census and bytes, stage identity, native card copies, event counts, product coverage and producer-attested draw counts. It reports registration counts separately. A missing artifact, stale attempt, incomplete stage, or winner-only product does not qualify as a complete card. The audit intentionally returns a nonzero status and persists a receipt while required completion admission adapters are missing.

Important limits: product presence is a coverage observation, not semantic PMF verification; draw counts are producer attestations, not fresh replay; independent full-slate schedule reconciliation, remote per-identity canonical registration, durable archive readback and independent simulation replay remain required. No COMPLETE status is implemented in this increment; do not use this audit alone to grant publication, grading or wagering authority. The 90-day audit artifact is temporary storage, not a durable archive.

Next integration: reconcile #134 with the current eight-league finalizer, verify typed distribution/admission records, add independent source-bound schedule census and exact identity readback, then implement the positive completion path with negative controls. Preserve all original forecast bytes. Track SAVED, MERGED, DEPLOYED, EXECUTED and VERIFIED independently; no promotion or authority changes.

Offline test command: `python -m unittest discover -s tests -p test_verify_daily_execution.py -v`. These synthetic controls are not a live producer run.
