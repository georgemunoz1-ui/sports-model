# Recovery isolation review, December 21

This branch isolates the original NFL recovery evidence, offline lookup and related readback tests from ea3c30d16e2b82724e9a4d824f2e464ee971e514. It leaves the original recovery registry, source dispositions, deadlines, dashboard and workflows unchanged. Do not import the entire research branch to obtain this recovery.

* RJ-006 remains overdue at 5/6. The archived run, invalidation, source pins and offline registry are now verifiable. The original raw input replay was performed in the source environment. This checkout verifies its metadata only. The pinned offline registry explicitly disallows prospective paper activation. Completing that unit requires a separately authorized prospective policy with distinct identity, source replay and acceptance evidence. Never execute archived scripts or deserialize the historical estimator for this check.
* RJ-005 remains overdue at 11/17. The August 25 system failure names three games. The August 26 relay asks for a different slate and the August 28 T-90 checkpoint records aggregator evidence. These do not identify which event and team correspond to each of the six outstanding ordinals. Neither a current report nor six retrospective box scores resolve this. Keep all six quarantined. The intake now flags both claimants of a reused report section, duplicate team/event or conflicting event start. A later capture remains archive-only.
* The archived candidate mechanism requires independent owner, backup, dependency and negative-test evidence. No reclassification or release override is recorded here.

Run from the repository root with consolidated dependencies and the pinned MLB archive mounted.

```sh
python -m pytest -q tests/test_recovery_intake.py tests/test_rj006_recovery.py tests/test_nfl_shadow_registry.py tests/test_daily_research_eligibility.py tests/test_cbb_collection_release.py
python scripts/recovery_intake.py
python harness/healthcheck.py
```

To evaluate historical reports, supply the independently pinned catalog and original report files to recovery_intake.py with --catalog, --pin and --folder. This command never credits progress.
