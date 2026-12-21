# December 4 CBB council exercise

**Do not release.** Six live reviewers made the same decisions under both rubrics. The no-vig market had lower loss on all three products. Four games lacked forecasts, and Duke versus Harvard had no posted paired moneyline. The schedule had 21 games. Of 63 event-products, 51 had distributions and 50 had a matched price.

| Product | Matched | Both Brier | Market Brier | Both log loss | Market log loss | Both CLV | Market direction CLV |
|---|---:|---:|---:|---:|---:|---:|---:|
| Moneyline | 16 | 0.20945 | 0.17183 | 0.59872 | 0.51643 | +0.167 pp | +0.167 pp |
| ATS | 17 | 0.28435 | 0.24677 | 0.76483 | 0.68669 | −0.118 points | +0.235 points |
| Total | 17 | 0.25657 | 0.24928 | 0.70718 | 0.69170 | +0.588 points | +0.400 points |

Each role disagreed with peers on 0/255 comparisons per rubric on discretionary rows. Overall there were 765 distinct pair comparisons on 51 products, with 100% agreement. Do not count these as independent games. The same reviewers applied both rubrics and only one incumbent was available. This measures redundancy of choices for this task. It does not establish reviewer independence or estimate reviewer cost.

### Scope and evidence

The coordinator chose the already analyzed December 4 archive for its paired prices and accessible distributions. This single diagnostic slate was never a prospective test. The original workflow artifact 15888008179 returned 404. The retained archive has forecast cutoffs, forecast timestamps and source hashes, but cannot reconstruct the original authority receipt and paired draws. Neither production verifier was run with an altered clock. The historical outcomes are public diagnostics. Read the review as a comparison of the two rubrics applied today, not an original pregame ballot or an execution of the two official packet formats.

Six fresh contexts received only the whitelisted schedule, forecast laws and review instructions. Both methods were applied by the same reviewer in each role. The first-round seal was distributed before cross-review. Second-round votes were sealed before computing scores. Reviewer isolation was procedural. Hashes do not authenticate authors or eliminate common model and order effects. The preserved README and ROUND2 are historical instructions. The checksums cover their original filenames. Run from the repository root.

```sh
python -m research.council.blind_dec04 > /tmp/dec04-panel.json
sha256sum /tmp/dec04-panel.json
python -m research.council.diagnostic_dec04 > /tmp/dec04-replay.json
cmp /tmp/dec04-replay.json research/council/dec04/report.json
```

The scoring script verifies the regenerated packet against the seal, verifies both rounds, and uses the existing raw ESPN response verifier. It compares the archived uncalibrated home-margin and total laws with the paired DraftKings snapshot, removing vig proportionally. ML comes from positive home margin. ATS and totals use the exact pregame lines conditional on non-push outcomes. There were no pushes. No independent alternative distribution was selected.

CLV here is a retrospective proxy for the higher probability direction. Moneyline uses the change in fair implied probability from snapshot to published close for that side. ATS uses entry minus closing handicap for the selected team. Totals use closing minus entry for Over and the reverse for Under. Positive favors the entry. For the market direction choose the side above 50% no-vig at entry and omit ties (two totals, leaving 15). The report also provides price changes only on unchanged ATS and total thresholds. The entry snapshot preceded model creation by about four seconds. Available prices at a decision time, operator close times and overtime terms are unverified. No actual wagers, executable CLV or realized returns are claimed.
