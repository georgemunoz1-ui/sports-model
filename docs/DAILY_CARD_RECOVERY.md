# Daily card recovery and chat handoff

The native producer is `.github/workflows/daily-card.yml` on `main`. Its primary schedule is 12:17 UTC. The recovery workflow checks at :47 during the configured hours. Both use the Pacific slate date. A check running outside GitHub’s scheduler can use the same reconciler with a separately authorized identity. If GitHub delays all scheduled events, the secondary cron can be delayed as well.

## Reading a card

From the repository checkout, run the read-only check for the current Pacific date.

```sh
python -m scripts.daily_card_recovery --observe-only --output handoff/receipt.json
```

The default mode is read-only even if a token is available. A previous slate may also be read after midnight. Public run discovery can work without a token. Artifact downloads use authenticated GitHub Actions read access. For an active run, the receipt identifies the native run and attempt. For a completed run, it binds the slate, run, attempt, artifact ID, SHA-256, board-row count, verified pregame count and failing stages. The dated artifact name is `daily-card-{slate}-{run_id}-{attempt}`. An aggregate can legitimately report partial coverage or zero forecasts.

The chat review reads this receipt and the corresponding dated board. Its own task ID and its research simulations retain separate identities. A missing expected run configuration remains an input-policy issue for the task that requires it. The handoff receipt describes observed production output. It supplies no forecast budget, product authorization, simulation count assumption or historical pregame timestamp.

## Recovering a missing run

Automatic recovery requires a separate deployment decision. With the repository variable `DAILY_CARD_AUTORECOVERY` unset, the workflow only reads and reports. The native producer uses its existing admission rules. Explicitly enabling the variable with the value `enabled` activates both bounded recovery and date ownership. In that mode the recovery job can request the existing same-day native workflow with its date input. A scheduled or manually requested native run competes for one date-specific ownership tag. The selected GitHub run ID alone proceeds to main-branch production. Its later attempts keep the same ID. Each native producer retains its own event cutoff checks.

The recovery workflow needs Actions write for the dated workflow request and contents write for creating coordination tags. GitHub must allow the workflow token to create these refs. Keep GitHub’s branch protections, forecast eligibility, ledger checks and wagering settings in place. The chat task can perform the read-only check under its existing dispatch restriction. Giving an external clock write authority is a separate deployment decision.

Suppression of a repeated alert does not close a recovery incident. An observable run is followed through to its actual artifact. A missed run can trigger a bounded recovery request. A known first-attempt regression-fixture download failure before any producer starts can receive a bounded retry of the same run. Partial artifacts expose their coverage for review. Preserve exhausted or ambiguous recovery attempts and their receipts for investigation.

## Acceptance

Verify a genuine main-branch scheduled or recovery run, its date claim and the independently downloaded aggregate. Confirm that concurrent requests admit one native run and classify verified forecasts, held games and failed products separately. An offline test or a pull-request run covers software behavior only.
