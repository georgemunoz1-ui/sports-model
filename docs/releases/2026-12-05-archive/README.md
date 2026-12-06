# July–August MLB source recovery

The newer public archive contains all 788 distinct completed regular-season game IDs on MLB's official July 1–August 31 schedule. The September recovery candidate contained 776 across 58 files. The additional file carries the 12 August 31 games. Seven official game IDs occur under multiple archive filenames. One terminal event was unrecognized by the existing parser. These findings limit claims about game-date partitioning and pitch-level completeness.

The [official schedule capture](mlb-schedule.json.gz) was retrieved on December 5, 2026 at 08:03:33 UTC. The [MLB team directory](mlb-teams.json.gz) was retrieved at 08:09:23 UTC. The [successor](current-coverage.json) and [prior candidate](september-candidate-coverage.json) inventories give the Git object and SHA-256 for each file. Both are retrospective recoveries. The previous source remains archived under its original identity.

~~~sh
export SPORTSMODEL_LANCEBROZ_ROOT="$PWD/../verified-pitch-window"
export SPORTSMODEL_LANCEBROZ_COMMIT=ca4a5216f58cd9c28eee478f2d85c3966c98a963
bash scripts/restore_mlb_pitch_archive.sh "$SPORTSMODEL_LANCEBROZ_ROOT"
python scripts/verify_mlb_archive_window.py --output /tmp/published-window.json
python -m scripts.audit_mlb_provisional_scores
python harness/healthcheck.py
~~~

Of the 126 historical tier-2/3 provisional score records, 123 match a unique official final. The two Atlanta–New York rows for July 29 join to the same two candidate IDs. The Angels–Marlins row for August 7 records 4–2. The official final was 4–3. The [event ledger](provisional-scores.json) retains all three exceptions. Canonical grading requires a separate correction and independently bound doubleheader identities. The date/team join never uses a candidate's score to resolve its identity.

The configured health run on the PR #147 checkout reported three failures and six warnings. The recovery queue, the historical September 3 release decision, and the standing-health escalation register remain red. The health and intake workflows load the pinned archive on this branch. Activation on the default branch requires integration.

The [December 5 escalation review](escalation-review.json) records all 11 dispositions. Four overdue recovery jobs still need source evidence, and the historical September 3 release remains blocked. The [dated session](escalation-session.jsonl) continues the existing triage ledger hash chain. Concatenate the original ledger at this revision and the dated session to replay the chain with `scripts.standing_health_triage.read_sessions`. The [doubleheader evidence](doubleheader-lineage.json) identifies both official game numbers and records the missing row-level keys.
