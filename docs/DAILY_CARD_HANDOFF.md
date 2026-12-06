# Read back an existing production card

After independently locating a production run on `georgemunoz1-ui/sports-model` main, retain the GitHub run record, complete run-scoped artifact listing, and the ZIP of the exact `daily-card-{Pacific_date}-{run_id}-{attempt}` artifact. Use this offline reader to bind them:

```sh
python scripts/daily_card_handoff.py --date 2026-12-05 \
  --run run.json --artifacts artifacts.json --zip aggregate.zip
```

The inputs must come from trusted read-only GitHub lookups/downloads. The reader does not authenticate a caller-created metadata file, search for other runs, fetch files, or invoke Actions. A single candidate cannot establish absence or resolve competing runs. A queued/in-progress record does not prove its slate or continuing progress.

Exit 0 means the archive was verified, including verified **partial** output; use its JSON status for coverage. Exit 2 reports an unreadable artifact, incomplete lookup, active run or other lack of an internally bound result. The output separates GitHub's workflow conclusion from the archive identity and intended recipient's delivery (unknown). Native fixture/stage verification does not certify score simulations, three-market completion, official publication, grading, or a recipient receipt. A null legacy CBB review date can be linked only by its immutable dated native parent and the matching event-level hashes.
