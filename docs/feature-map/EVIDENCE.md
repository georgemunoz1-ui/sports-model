# Runtime evidence and cleanup

[Untraced declarations](2026-12-21/no-runtime-evidence.csv) · [Active terms](2026-12-21/traced.csv) · [Scope and SHA-256 pins](2026-12-21/scope.json)

The December 21, 2026 baseline compares all 393 group and field pairs in the map at 3dbf6e45 against one retained NFL winner trace. The unit is a declaration within its source group. Same-name fields in another model receive no credit. The CSV files are investigation aids. Reviewers use only their verified packet.

| Count | Finding | Next check |
|---:|---|---|
| 293 | No trace in this sample | Collect a receipt for the relevant model and product before considering removal. |
| 77 | Present among inputs, absent from the selected head | Compare the intended arm with the selected arm. Do not transfer evidence from travel or availability. |
| 9 | Active with historical state but no current source clock | Reconcile state lineage and completed weeks. |
| 5 | Active missingness indicators | Check for effects of reporting or acquisition failures. |
| 2 | Active imputed temperature and wind | Verify acquisition and imputation separately. |
| 7 | Verified runtime terms | Limit any citation to NE at KC, selected QB model, non-tie winner. |

An active term proves consumption for that run. Even a verified term cannot certify historical point-in-time validity, source completeness, calibration, causal influence, a betting edge or release eligibility. Absence on one run proves neither leakage nor dead code. No other sport, game or head was sampled here. In particular the CBB pace group belongs to a separate model from the native CBB score control.

## Reproduce or widen the sample

Use [hosted run 50779926927](https://github.com/georgemunoz1-ui/sports-model/actions/runs/50779926927), artifact [17429523367](https://github.com/georgemunoz1-ui/sports-model/actions/runs/50779926927/artifacts/17429523367), ZIP SHA-256 `f4f997335a545d14475a59af3c2a63a1347e77a7b06f88d774ec82a22413c6c3`. Verify the archive before extracting it. Run from the repository root with Python 3.12. The destination must be new. Use independently supplied digests.

```sh
python3 scripts/feature_map.py --check
python3 -m research.council.feature_evidence \
  --nfl "$EXTRACTED/card/draws/2026_15_NE_KC/forecast.json" \
  1547c5e201d4da886385bcbba318c088a925d3cc978774e60b177cc5ce357790 \
  --output /tmp/feature-audit
diff -ru docs/feature-map/2026-12-21 /tmp/feature-audit
```

Repeat `--nfl FILE PIN` or `--authority DIRECTORY PIN` for additional [trusted exports](../../research/council/SOURCE_FORMAT.md). Only independently bound traces count. An export can legitimately have zero traces. A malformed binding stops the audit. Backlog membership is the complement of the union of consumed group and name pairs. Trace rows retain individual event and product scope. Rerun per model or period to investigate partial coverage. No inference, retraining, provider calls or forecast writes occur.

## Triage by queue

1. Check MARKET_FIREWALL, LIVE_CLOCK, FIT_CUTOFF and LINEAGE for market leakage, in-game information in pregame data, future training windows and receipt timing. Quarantine unresolved cases.
2. For VERIFY_FACT and VERIFY_TRANSFORM, separate verified absence, acquisition failure and identity gaps. Keep scenario inputs isolated under SCENARIO_ONLY.
3. For TRACE_OR_RETIRE, request an independently retained inference term. Inspect the source and linked routes. Require evidence across representative in-season runs and a dependency review before proposing cleanup. Preserve historical receipts.
