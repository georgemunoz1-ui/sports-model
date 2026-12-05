# December 5 CBB research release candidate

The tag identifies the integrated revision after hosted validation. The complete tracked input tree before migration is available at commit `772b6ea6562a1e8b2a9cf06d218b5731678a409b`. A standalone bundle of its history was cloned and verified before applying the migration. The [receipt](validation.json) records its digest and restored tree.

The [result ledger](result-successor.json) is the authoritative retrospective successor for these cohorts. It binds 126 unique MLB finals and corrects Angels 4, Marlins 3. Game 1 and game 2 of the Atlanta–New York doubleheader use MLB IDs 823596 and 823598. Both legacy row labels are retired as a pair. Joining a historical forecast by either retired label is ineligible. The correction carries no earlier information date. The August 24–27 migration preserves frozen forecasts and produces six-field result identities for 47 MLB and seven WNBA rows. Dates use each provider's official slate convention. August 26 WNBA uses the two-game successor board.

The MLB source is the archived [official MLB schedule](../2026-12-05-archive/README.md). The WNBA schedule was retrieved from sportsdataverse/wehoop-wnba-raw at revision 8ffb87b, path wnba/schedules/parquet/wnba_schedule_2026.parquet. Its bytes match the independently recorded August 28 archive-grading digest. These finals establish results, not historical personnel availability.

Run from the repository root.

~~~sh
python -m scripts.migrate_historical_results --output /tmp/identity-successor.json
python -m scripts.migrate_historical_results --output /tmp/identity-successor.json
cmp /tmp/identity-successor.json docs/releases/2026-12-05-cbb-rc/result-successor.json
python harness/recovery_jobs.py --report
python harness/healthcheck.py --profile cbb-collection
~~~

The default candidate check replays December 5. For a later daily assessment, supply `--date`, `--pregame`, `--graded`, `--pregame-sha256` and `--receipt-sha256` from the externally retained dated commits. The daily mode requires a date-matched receipt and the exact model, board, quote and grading inputs. It supports verified empty slates. Retain the previous-day postgame assessment separately from the current pregame one.

The [disposition register](recovery-dispositions.json) contains the six quarantined WNBA availability obligations and the missing NFL run lineage. The general health report retains these obligations. September 3 remains historically blocked. This candidate covers CBB research collection only. On December 19 the then-current evidence and the preceding collection receipts determine launch readiness. Official publication is ineligible and wagering authority is off.
