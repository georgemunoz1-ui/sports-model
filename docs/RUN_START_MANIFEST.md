# Daily run-start manifest binding

This proposed input contract transports the operator's original file as opaque bytes. Its raw SHA-256 identifies those bytes. The product policy schema, supported model versions, draw budgets and release authority each need separate validation. A stage or artifact inventory cannot supply the run-start policy.

## Provisioning before merge

Place the authoritative bytes under `data/run_start_manifests/YYYY-MM-DD.manifest` at the reviewed run revision, where the date is the Pacific slate date. Supply its SHA-256 as `status_manifest_sha256` on manual dispatch or `DAILY_STATUS_MANIFEST_SHA256` in repository variables for the scheduler. The path is a proposed transport convention. Verify the original file's provenance, source revision and effective slate separately. Provision the source and pin before enabling this change on the default branch. Scheduled runs with either item missing stop before native execution.

The validation step archives an attempt-scoped receipt and a byte-for-byte copy on successful binding. Each stage re-reads the dated file from the same run checkout, verifies the pinned digest before calling the producer, and records the binding with the retained bytes. The finalizer and canonical registration reader compare retrieved stage bytes to the independently verified run-start digest. Pre-start registration and its independent writer checks still apply. This increment leaves schema validation false and cannot certify draw-policy compliance or full-slate completion.

A manual dispatch with `diagnostic_only=true` and no pin runs the existing research producers, records `DIAGNOSTIC_UNBOUND` and skips canonical registration. A failed required binding never falls back to this lane. No legacy count is promoted into a manifest-authorized target.

Missing bytes or a missing pin return `MANIFEST_REQUIRED`. A malformed pin, symlinked path or digest mismatch returns `MANIFEST_INVALID`. No historical card or registration is backfilled.

The typed product writer reads each stage’s binding before creating native admission evidence, writes the original bytes into its temporary edition, and independently verifies the binding before publication. The registration job requires schema validation from the run validator, and the canonical writer enforces it again before any ledger access. The present transport only attests byte identity, so a bound run can produce research outputs while canonical registration stays closed.
