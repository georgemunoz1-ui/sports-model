# Public sports data collection

To exercise the daily collectors separately, run from the sports-model repository root with Python 3.12, NumPy and PyArrow. No keys are needed. A new folder is required for every capture. The sample date is Eastern because the book boards use Eastern dates. The canonical slate remains Pacific. Compare timestamps in UTC, including adjacent calendar dates at boundaries.

```sh
python scripts/run_source_scan.py --date 2026-12-22 --output output/review-01
python scripts/run_source_scan.py --date 2026-12-22 --output output/review-01 --verify
python -m pytest tests/test_specialist_acquisition.py -q
```

The full scan stores actual current responses, even when requesting a past date. No backdating. A partial capture exits 2 while retaining successful stages. Read schedule/report.json, specialists/report.json, books/report.json and scan.json. Verify compares the scan and report digests and rehashes original responses. It does not attest an external time, historical presence, coverage or correctness. Preserve the entire directory under separate access controls when using it for audit. Only share the extracted, reviewed summaries.

## Source order by task

| Task | Primary check | Independent review and limits |
|---|---|---|
| Fixtures | League schedules for NBA, NHL, MLB and WNBA. nflverse schedule, cfbfastR FBS pairs, NCAA community mirror for CBB | Cross-check official clubs and schools. Reject season rollover, unconfirmed times and ambiguous team IDs. American Soccer Analysis provides historical MLS games only. |
| Odds | Prefer timestamped direct books or authorized feeds for timestamp-sensitive work. Use dated ScoresAndOdds, BettingPros, VegasInsider and SportsLine observations. Separate Sportsbook Review and SportsLine reported openers | Preserve each book individually. Circa is a separate reference. No automatic fallback to scoreboard prices, no aggregation of conflicts and no close certification. A shared operator on multiple pages is one operator. |
| Personnel | Official league, team and conference reports, checked for correct date and player identity | Bowl tracker and editorial reports flag items for corroboration. They cannot establish missing snaps, confirmed starters or no injuries. |
| Game data | League game IDs, drives and box scores, NFL play-by-play and snaps, NCAA and school tables | Separate corrections, final results and live clocks. Do not join conflicting periods, start times or home orientations. |

The three scripts use only public, fixed provider routes. The schedule parser exports selected fixture identity fields. Raw sources may contain outcomes, forecasts or markets. Keep the raw paths out of prediction inputs. SportsLine and BettingPros expose moving boards and may omit entire games. Sportsbook Review can return a different week. Unmatched results are unknown coverage. None of these sources independently certifies executable or closing prices. First half is requested on Sportsbook Review for basketball and football. Archived VSiN displays have no comparison credit. VSiN is retired from acquisition. An empty cell is never a zero price.

## Daily execution

The existing daily-card.yml entry points run the adapters. Public acquisition needs no operator credentials. The scheduled admission check uses the read-only Actions token. Deployment requires a reviewed merge to the default branch. A successful manual or PR run only describes its own revision.

* The operational acquisition stage calls scheduled_acquisition. The independent eight-league schedule check lives in DATE/source-checks beside the immutable operational bundle. CBB has its own worker and captures the NCAA mirror locally. The NFL recovery controller still starts with an empty directory.
* Before shared inference, exact eligible matches can provide official schedule fields to the in-memory adapter for NBA, NHL, WNBA and MLB. Official and native values must serialize identically. Team, venue, clock or starter conflicts hold affected work. Read source-model-enrichment.json and source-model-use.json for the field-level and feature-level evidence. An unavailable secondary source cannot establish a match. The regular-season CFB, NFL and men's CBB adapters retain their original numerical sources. They verify native history, model and input bindings separately from the secondary check. A verified native trace alone does not mean the secondary scan supplied numerical features.
* The initial and refresh dashboards run their own independent captures before simulation. Each checks the main Eastern date and any additional Eastern dates in the Pacific fixture list for book prices. A slim worker without PyArrow reports missing CFB parsing separately. The operational acquisition worker has PyArrow. The dashboard uses the official NBA and NHL venue flag for the existing home-court term on validated matches. A positive conflict holds a simulation. source-model-readback.json replays the model centers against retained history. This research simulator still uses its identified legacy regular-season finals. Its results are separate from the selected native models.
* After simulation, book-comparisons.json records every match, missing pair, source clock, price type, source hash, operator, probability conditional on a decisive outcome, push mass and conflict. The dashboard never falls back to scoreboard or BetSharp prices. It shows a single operator, publisher and observation per forecast, preferring pregame observations and then the most complete eligible set. Reported opens are labeled. No cross-book synthetic quote is created. A late capture can support a retrospective comparison only. One-sided displays, unavailable period distributions, incompatible settlement, missing identity and missing draws stay held. No calendar or price source certifies a close.
* book-readback.json is written after re-parsing raw responses, checking simulation files, recalculating model gaps and replaying displayed settlement. Individual source failures and missing coverage remain visible. CLI partial coverage is retained even when the job exits nonzero. No change to coefficients, model selection, registration, qualification, publication or wagering authority.

Run the source tests with `python -m pytest -q tests/test_source_*.py tests/test_specialist_acquisition.py`. For a retained new dashboard packet, run `python scripts/slate_verify.py PACKET` and use `scripts.source_workflow.audit(day, root)` and `replay_models(day, root)` with a pathlib.Path. Retain the whole artifact and same source revision for reproducibility. A publisher revision or a changed parser may require a new capture.

### Additional source checks

For the Feb 19 through May 8, 2027 MLS Sprint regular season, the official MLS match feed supplies an additional Pacific-day check. The bounded parser verifies the season and competition, 210 unique matches, and seven home and seven away dates per club for 30 clubs. It excludes unconfirmed times. An exact two-club and UTC match can supply the existing rest calculation, with both native input hashes preserved. Outside that season the separate official check is out of scope. American Soccer Analysis remains historical only. Run `python scripts/source_mls.py --date 2027-02-19 --output NEW_PATH` and repeat with `--verify`. [MLS schedule announcement](https://www.mlssoccer.com/2027mlssprintseason/news/2027-mls-sprint-season-schedule-unveiled)

Refresh workers also retain native-book-comparisons.json. Only authorized research imports qualify. For MLB, WNBA, NBA, NHL and regular CFB this requires a verified native winner and retained winner array. It cannot infer a spread or total from a binary outcome. MLS requires both goal arrays. CBB and the distinct NFL paired arm still follow slate_native for imported draws. Their direct products are described below. Ordinary registration and legacy grading contracts retain their original price definitions. Archived results remain unchanged.

Public availability varies by host. During the Dec 22 Pacific branch test, VSiN denied requests on the Actions runner and the WNBA endpoint returned HTML. VSiN display data is optional. A response code alone cannot certify data quality. Sportsbook Review returned no eligible rows on the tested Sept 13 and 20 dates for MLB, WNBA, MLS and NFL. Missing rows do not establish a missing event. A time-stamped authenticated feed would be needed to verify closing prices consistently.

## Run 189 follow-up

The scheduled producer has a primary 08:11 UTC trigger and a reserve at 08:23 UTC.
Both share workflow concurrency. The guard verifies the workflow, branch, attempt, revision,
Pacific date and prior job inventories before starting. A skipped source job is distinct
from an earlier attempt to produce a slate. A failed producer cannot trigger a second
automatic card. Inspect `schedule-admission-RUN-ATTEMPT/schedule-admission.json` for the
actual producer run ID. A suppressed run can finish successfully without a card.
Measure both clocks from 08:11 and flag starts later than 08:26. Both triggers depend
on GitHub. A delayed scheduler can still delay both. The observer remains read-only.

The refresh records `two-pass-readback.json` even if partial coverage makes the dashboard
step exit nonzero, provided both packets can be replayed. To reproduce it on a clean
copy of the same attempt, use Python 3.12 with the workflow's pinned dependencies.
Place the extracted initial and refresh files in their own directories and retain
the original dated evidence folder names under `research_inputs`. Use the run's exact
revision and environment identity, and move the existing readback outside the copy first.

```sh
python -m scripts.source_pass_readback "$DATE" initial refresh research_inputs
```

Use `unique_offers` for the union of operator, publisher, fixture, sport, period, market
and vintage. Rows provide the complete trace, including changing prices, line, forecast
digest, capture instant and cutoff. The same offer can inform two research comparisons
and one native comparison. Never sum these as distinct offers. Differing publisher terms
may reflect movement. They do not establish a closing line or consensus.

* NBA availability includes a separately replayable official injury report in
  `availability/nba-official.json`. Run `python -m scripts.nba_official_availability PATH_TO_AVAILABILITY`.
  It records named team sections, unsubmitted reports and the original player clock
  problems independently. Enrollment still requires validated history and a reviewed fit.
* NHL zero games requires three provider dates and an official zero on the correct date,
  with the same attempt's manifest and timestamps. The old unestablished census stays held.
* MLS retries one transient transport failure. A verified offseason calendar can classify
  the slate while a failed publisher remains visible. Historical closes never supply live odds.
* WNBA retains the season-specific schedule and a separate `wnba-inventory.json`.
  Only an independent digest in `RJ005_CATALOG_SHA256` can bind a supplied rolling slot
  catalog. A candidate report requires review and gains no automatic recovery credit.
* CFB retains `packages/bowl-readiness.json` for schedule agreement and regular-season
  samples. January bowls stay on the fall season. The postseason approval veto remains.

## Direct native comparisons and recovery evidence

The refresh checks all eight native stages. A usable native product requires a verified pregame
forecast and the corresponding retained model output. CBB and NFL also require the exact
input trace to replay. New price observations never enter these models.

| Product | Direct comparison | Additional checks |
| --- | --- | --- |
| CBB Division I | Winning probability, margin and total mass functions | Card, input, state, score-pair digest, support and winner mass. Record pushes and normalize decisive outcomes. |
| NFL selected QB | Binary moneyline with ties refunded | Verify team orientation, analytic probability and retained binary draws. Leave tie probability unknown. Combined-arm pairs keep their own model ID and cutoff. |
| MLS | Regulation goals, including the draw for 1X2 | Bind the BettingPros index and linked details. Exclude three-way handicaps from two-way spreads. |
| MLB, WNBA, NBA, NHL, regular-season CFB | Verified winner only | Retain original holds and abstentions. A binary model supplies no spread or total. |

The per-pass audit separates `evaluations` from distinct `compared` quotes. The same physical
observation can have both direct and imported evaluations, each with its own cutoff.
Use `early-native-comparisons.json` for the first observation against retained native
outputs. See `two-pass-readback.json` for `direct_native`, `native_pair_imports`,
`direct_also_imported`, `direct_only`, `native_union` and per-league `direct_diagnostic`.
A zero can mean no eligible stage, a rejected input trace, an unsupported product,
an unmatched board, a conflict or late retrieval. Examine the reasons and price ledger.
A reported opener is its own vintage. Retrieval does not certify publication time or closing odds.

NBA team bulletins now retain the official active player index, team-specific ID matches
and unresolved labels. Check saved NBA stages with
`python -m scripts.nba_availability_readiness --history STAGE_DIR ...`.
The historical fit still requires the original named source, a valid parent, a final
and separately reviewed enrollment. A roster match alone cannot refresh expired inputs.

WNBA active dates get separate `wnba-bulletins/` receipts. The latest elapsed edition
is tested first. Only a 404 permits an earlier edition. Require a matching creation
minute, header, game date, team pair and start, and a pre-tip retrieval. Named sections,
omissions and missing submissions remain distinct. The archive cannot assign itself
to the six rolling recovery slots. Empty dated ScoresAndOdds boards require the explicit
empty message on both documents and three empty market bodies. This establishes
only the state of the publisher's board.
