# Training capture and prospective evidence

This change adds one training workflow. It cannot issue a forecast, change model leadership, write to Git, dispatch the daily card, register games or authorize stakes. Keep RED / HOLD, NO_PICK, ACTION_OFF and zero units. The NFL forecaster, e-BH family and monotonic denominator remain unchanged.

## Three independent clocks

| Operation | Primary | Reserve | Ownership |
|---|---|---|---|
| Existing Daily Card Generation | 08:11 UTC | 08:23 UTC | Existing [PR 236](https://github.com/georgemunoz1-ui/sports-model/pull/236) guard. Primary is 00:11 PST or 01:11 PDT. |
| Research training capture | 07:17 Pacific | 07:29 Pacific | Both use America/Los_Angeles. Only one producer may start per Pacific day. |
| Private pregame card | 08:00 Pacific | Existing watchdog | Remains independent of training. No dependency on a training artifact. |

[Run 189](https://github.com/georgemunoz1-ui/sports-model/actions/runs/51372565317) was created 27,234 seconds late. On December 26 the [primary](https://github.com/georgemunoz1-ui/sports-model/actions/runs/51963922835) arrived 24,053 seconds late. The [reserve](https://github.com/georgemunoz1-ui/sports-model/actions/runs/51964553636) was suppressed. A green duplicate does not prove delivery.

GitHub [supports IANA scheduling](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#onschedule). The two local times map to 15:17 and 15:29 UTC in winter and 14:17 and 14:29 UTC in summer. No seasonal cron pair is needed. Admission checks the local clock and the trigger's nominal time. Acquisition rechecks the date and window before and after each request. The window closes at 07:55 Pacific to leave five minutes before the independent card. Late starts are held. No catch-up run gets prospective credit.

The workflow holds a concurrency lock through upload. Each guard reads the workflow and the day's run and attempt inventories using read-only Actions metadata. The first eligible trigger may produce, including a reserve arriving first. A non-skipped capture job consumes the slot even after failure. A failed guard whose producer was skipped leaves the reserve eligible. Ambiguity fails closed. Reattempts cannot produce. Delayed or dropped triggers can still leave a gap.

## Inputs and failure handling

The scheduled command collects the current and prior Eastern calendar dates. Try one independent feed per league before consulting ESPN.

| League | Primary | Checks |
|---|---|---|
| NBA | [NBA.com game cards](https://www.nba.com/games?date=2026-12-27) | Exact selected date, league, teams, start, final status and no further pages |
| Men's college basketball | [NCAA scoreboard via a public mirror](https://ncaa-api.henrygd.me/scoreboard/basketball-men/d1/2026/12/27) | NCAA date, epoch, team slugs, status and scores. Some games involve lower-division opponents. Never infer two Division I memberships from the feed. |
| NFL | [nflverse schedules](https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv) | NFL game key, Eastern kickoff, venue and internally consistent score, margin, total and overtime fields. Unscored games after kickoff require another source. |

Use one bounded ESPN request when the primary fails, has an unconfirmed empty slate or returns unusable records. Save both attempts, including the primary failure reason. Keep a single provider for the full league-date. Never merge IDs or rows across feeds. Unknown venue flags remain null. An empty fallback cannot clear a conflicting primary schedule. Exclude a failed date from downstream use and retain the receipt. ESPN identifiers must never be passed as NBA IDs. No provider here replaces the separate NBA play-by-play and possessions checks.

The snapshot key is the Pacific collection date. Only final games have score fields. Retain the event and team IDs, source URL, observation clocks, original response digest and selected schedule fields. Exclude odds, play-by-play and possession estimates. Adjacent snapshots overlap. Never count the same league and event twice or treat a historical result as a forecast.

Each HTTP request has a 4-second connect limit, a 12-second transfer limit and a 14-second process deadline. One failed source leaves the others eligible for acquisition. Missing or unverified sources make the run fail, while the upload step retains the labeled partial receipt if available. Source statuses follow the vocabulary of [draft PR 233](https://github.com/georgemunoz1-ui/sports-model/pull/233) without importing an unmerged dependency.

| Status | Meaning |
|---|---|
| CAPTURED | The requested scoreboard yielded validated entries. |
| OUT_OF_SCOPE | A matching provider response has an empty event list. This only covers that source and date. |
| TIMING_HOLD | The clock, receipt or collection window is invalid. |
| SCHEDULE_HOLD | Schedule identity, completion, uniqueness or coverage is unresolved. |
| MODEL_NOT_APPROVED | The hosted environment cannot run the local NBA training command. No model eligibility is inferred. |
| PIPELINE_FAILURE | Timeouts, HTTP errors, parse failures or other unexplained gaps. An unhandled exception also fails the job. |

## Structural separation

The scheduled artifact is named `training-YYYY-MM-DD-RUNID-1`. GitHub retains it for 30 days subject to repository policy. This is temporary research storage. The workspace path is `data/training/scoreboards/YYYY-MM-DD/RUNID-1/receipt.json`. The local collector writes `data/training/nba/GAMEID.json`. Files are created exclusively. Local training outputs are ignored by Git.

The receipt digest covers the schema, TRAINING_ONLY lane and payload together. Registration checks paths before reads and rejects training directories, links, nested labels, copied training envelopes and marked receipt sidecars. Keep native provenance, identity, clock, writer and artifact checks. Hashes detect changes to a retained envelope. They cannot authenticate a new document rebuilt after deleting every trace of provenance. CI separately exercises the path and moved-label attacks against real writers.

## Local NBA command

Use Python 3.12 with `nba_api==1.12.0` and its dependencies on a permitted local connection. Supply the official ten-digit NBA regular-season ID, NBA team IDs and scheduled UTC tip. ESPN IDs are incompatible. Run from the repository root.

```sh
python -m scripts.capture_nba_training --game-id "$NBA_GAME_ID" \
  --home-team-id "$NBA_HOME_ID" --away-team-id "$NBA_AWAY_ID" \
  --game-utc "$NBA_TIP_UTC" --timeout 25
```

Each request runs in a dedicated subprocess. The command checks the final box, official advanced team possessions and play-by-play identities, period endings and final scores. The fitter row uses the average of the two reported team possession counts. Missing detail blocks the row. A play's possession field is a team identifier. No estimate substitutes for a missing count. Only use a row for training after the recorded observation time. No training or retraining runs automatically.

## Forward gates and language

* **Research-leader slot only.** The existing automatic switch concerns the private NBA paired comparison. No product, headline, action authority, promotion rule or qualification changes. Count each independent evaluation population on its own terms. Never pool cells, draws or backfills to manufacture 200.
* **Order-book blend diagnostic (off-path).** Keep the book comparison after the blind freeze, outside the main forecast, forward gate and registration. Retain the original NFL model.
* NBA and CBB can usually accumulate 200 games quickly. A protocol requiring 12 distinct weeks still has a 12-week floor. CBB remains diagnostic. This change opens no new automatic gates.
* NFL has [272 regular-season games over 18 weeks](https://www.nfl.com/schedules/2026/REG1/). Even 12 full NFL weeks at 16 games per week give only 192. Holds and byes lengthen the timeline. Plan on a full-season horizon. Count actual eligible events and the protocol's UTC ISO weeks separately.
* **Gate floor at 12 weeks, UCB test may need 6 months.** This is a planning estimate. Preserve the first complete NBA checkpoint at 200 paired events and 12 distinct UTC ISO weeks, the log-loss upper bound strictly below −0.005 nats, and nonpositive upper bounds on Brier and both CRPS differences. Preserve the one-shot decision and existing freeze. No extension, threshold change or repeat test after a failed checkpoint.

## Independent liveness check

Run `python3 scripts/check_training_capture.py` from a separate host with GitHub CLI and read-only Actions and metadata access. It checks the last closed Pacific day. Use `--day YYYY-MM-DD` for an earlier closed day. A nonzero return signals missing or uncertain coverage, a disabled workflow, a failed or duplicate producer or insufficient artifact evidence. It verifies hosted metadata only. Inspect the receipt before using the data.

The [public repository inactivity rule](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows) can disable schedules after 60 days. A disabled schedule cannot alert on itself. This artifact-only workflow creates no commits. The observer is independent and requires an external invocation. No extra schedule or repository writes are enabled. GitHub schedules begin only on the default branch. Verify the first real producer and duplicate suppression there before claiming scheduled coverage.

## Release imports and the separate CBB census

The same guarded job now also requests the NBA Stats possession release and the Pacific card day's Eastern CBB slate. Each gets its own 30-day artifact. A scoreboard failure cannot switch the possession source to ESPN. Failed pulls or a window overrun leave that artifact unavailable and the workflow red. Only the scoreboard artifact is checked by the existing metadata observer. An empty or partly started slate is a census hold, including off-season days. No backfill or forward registration occurs.

Run these commands at the repository root using Python 3.12, curl and pyarrow 25.0.1.

```sh
python -m scripts.pull_training_lane --check-urls --nba-year 2027 --nfl-year 2026
python -m scripts.pull_training_lane --source nba_stats_possessions --season 2027
python scripts/pull_forward_census.py --selftest
python scripts/pull_forward_census.py --date 2026-12-27
```

The first command follows redirects and requires a final HTTP 200 for every template. The PR check uses fixed known seasons. Scheduled NBA imports roll to the next ending year in October. An HTTP success says nothing about freshness or game completeness. Use the manifest's body digest to detect repeats. Never concatenate daily season snapshots as independent samples.

* [SportsDataverse](https://github.com/sportsdataverse/sportsdataverse-data#license) publishes the four basketball releases. Data by SportsDataverse (sportsdataverse.org), CC BY 4.0 for its contributions. Upstream rights and odds are excluded. [nflverse](https://github.com/nflverse/nflverse-data/blob/main/LICENSE.md) publishes the three football releases under CC BY 4.0. Every TRAINING_ONLY manifest binds source, provider, season, attribution, retrieval time and input/output hashes. Rows retain the original columns and add provenance. Verify the receipt and file digest before downstream use.
* [NBA Stats possessions](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/nba_stats_possessions) are derived by hoopR from NBA data. Keep game IDs as strings. Select prefix 002 for regular season and count only count_as_possession=true. Deduplicate on provider, game_id and possession_number. Retain lineup_source. The derived provider_lineup_id encodes team and sorted players for offense followed by defense. Team keys retain the NBA's numeric IDs. Require a reviewed crosswalk before using another namespace. These records cannot stand in for official advanced box-score counts or certify validation.
* ESPN schedules can cross-check NBA slates only. They cannot confirm NCAA fixtures. ESPN plays and team boxes have no role as substitutes for NBA Stats possessions. Scoreboard event keys include league, provider and native ID, even after flattening fallback batches.
* Keep any NFLMeta report on its original snapshot clock. T-Zero Stage 1 requires a provable age from 0 through 24 hours at decision time using snapshot_date. A fresh download cannot renew a stale or ambiguous report. A dated report cannot establish game-day inactives. GSIS requires credentials. Injury evidence never supplies a quote clock. This importer offers historical nflverse research only.
* The [NCAA API](https://github.com/henrygd/ncaa-api) scoreboard provides individual games. CI tries a pinned local Docker image, recording its inspected image ID and the response digest. Local hosting still needs upstream NCAA data. The public demo uses a 0.4-second delay per request, marks endpoint public-demo and leaves mirror_version null because the instance does not attest it. The output under data/forward/schedules is an uncertified fixture list. It cannot serve as a forecast, market observation, eligibility decision or receipt.
