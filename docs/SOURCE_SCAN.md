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
| Odds | Prefer timestamped direct books or authorized feeds for timestamp-sensitive work. Use VSiN to find Las Vegas book panels, Sportsbook Review for labeled opens, SportsLine to cross-check first-page opens | Preserve each book individually. Circa is a separate reference. No automatic fallback to scoreboard prices, no aggregation of conflicts and no close certification. A shared operator on multiple pages is one operator. |
| Personnel | Official league, team and conference reports, checked for correct date and player identity | Bowl tracker and editorial reports flag items for corroboration. They cannot establish missing snaps, confirmed starters or no injuries. |
| Game data | League game IDs, drives and box scores, NFL play-by-play and snaps, NCAA and school tables | Separate corrections, final results and live clocks. Do not join conflicting periods, start times or home orientations. |

The three scripts use only public, fixed provider routes. The schedule parser exports selected fixture identity fields. Raw sources may contain outcomes, forecasts or markets. Keep the raw paths out of prediction inputs. SportsLine and VSiN expose moving boards and may omit entire games. Sportsbook Review can return a different week. Unmatched results are unknown coverage. None of these sources independently certifies executable or closing prices. First half is requested on Sportsbook Review for basketball and football. VSiN moneyline, spread and total cells remain unverified display text. An empty cell is never a zero price.

## Daily execution

The existing daily-card.yml entry points run the adapters. No credentials or new cron are required. Deployment requires a reviewed merge to the default branch. A successful manual or PR run only describes its own revision.

* The operational acquisition stage calls scheduled_acquisition. The independent eight-league schedule check lives in DATE/source-checks beside the immutable operational bundle. CBB has its own worker and captures the NCAA mirror locally. The NFL recovery controller still starts with an empty directory.
* Before shared inference, exact eligible matches can provide official schedule fields to the in-memory adapter for NBA, NHL, WNBA and MLB. Official and native values must serialize identically. Team, venue, clock or starter conflicts hold affected work. Read source-model-enrichment.json and source-model-use.json for the field-level and feature-level evidence. An unavailable secondary source cannot establish a match. The regular-season CFB, NFL and men's CBB adapters retain their original numerical sources. They verify native history, model and input bindings separately from the secondary check. A verified native trace alone does not mean the secondary scan supplied numerical features.
* The initial and refresh dashboards run their own independent captures before simulation. Each checks the main Eastern date and any additional Eastern dates in the Pacific fixture list for book prices. A slim worker without PyArrow reports missing CFB parsing separately. The operational acquisition worker has PyArrow. The dashboard uses the official NBA and NHL venue flag for the existing home-court term on validated matches. A positive conflict holds a simulation. source-model-readback.json replays the model centers against retained history. This research simulator still uses its identified legacy regular-season finals. Its results are separate from the selected native models.
* After simulation, book-comparisons.json records every match, missing pair, source clock, price type, source hash, operator, probability conditional on a decisive outcome, push mass and conflict. The dashboard never falls back to scoreboard or BetSharp prices. It shows a single operator, publisher and observation per forecast, preferring pregame observations and then the most complete eligible set. Reported opens are labeled. No cross-book synthetic quote is created. A late capture can support a retrospective comparison only. One-sided displays, unavailable period distributions, incompatible settlement, missing identity and missing draws stay held. No calendar or price source certifies a close.
* book-readback.json is written after re-parsing raw responses, checking simulation files, recalculating model gaps and replaying displayed settlement. Individual source failures and missing coverage remain visible. CLI partial coverage is retained even when the job exits nonzero. No change to coefficients, model selection, registration, qualification, publication or wagering authority.

Run the source tests with `python -m pytest -q tests/test_source_*.py tests/test_specialist_acquisition.py`. For a retained new dashboard packet, run `python scripts/slate_verify.py PACKET` and use `scripts.source_workflow.audit(day, root)` and `replay_models(day, root)` with a pathlib.Path. Retain the whole artifact and same source revision for reproducibility. A publisher revision or a changed parser may require a new capture.

### Additional source checks

For the Feb 19 through May 8, 2027 MLS Sprint regular season, the official MLS match feed supplies an additional Pacific-day check. The bounded parser verifies the season and competition, 210 unique matches, and seven home and seven away dates per club for 30 clubs. It excludes unconfirmed times. An exact two-club and UTC match can supply the existing rest calculation, with both native input hashes preserved. Outside that season the separate official check is out of scope. American Soccer Analysis remains historical only. Run `python scripts/source_mls.py --date 2027-02-19 --output NEW_PATH` and repeat with `--verify`. [MLS schedule announcement](https://www.mlssoccer.com/2027mlssprintseason/news/2027-mls-sprint-season-schedule-unveiled)

Refresh workers also retain native-book-comparisons.json. Only authorized research imports qualify. For MLB, WNBA, NBA, NHL and regular CFB this requires a verified native winner and retained winner array. It cannot infer a spread or total from a binary outcome. MLS requires both goal arrays. CBB and the distinct NFL paired arm follow slate_native. Ordinary registration and legacy grading contracts retain their original price definitions. Archived results remain unchanged.

Public availability varies by host. During the Dec 22 Pacific branch test, VSiN denied requests on the Actions runner and the WNBA endpoint returned HTML. VSiN display data is optional. A response code alone cannot certify data quality. Sportsbook Review returned no eligible rows on the tested Sept 13 and 20 dates for MLB, WNBA, MLS and NFL. Missing rows do not establish a missing event. A time-stamped authenticated feed would be needed to verify closing prices consistently.
