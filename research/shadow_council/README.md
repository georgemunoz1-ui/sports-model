# Prospective numerical council

See [the v3 Council Lab protocol](lab.md). The read-only workflow follows completed Daily Card runs on main and has a separate one-time integration pilot. It has no cron and does not write the official registry. It accepts only verified, same-attempt controls. On a missing parent it performs an independent public-data run with absent controls explicitly marked.
The numerical seats supply forecasts before human review. The existing review seats can challenge evidence quality and explain disagreements. Their votes cannot change a probability, settle a contract or promote an arm. All comparisons are research only. Retain RED/HOLD, NO_PICK, ACTION_OFF, zero units, no market overlay and no automatic promotion.

Read [the first protocol](protocol.md) and [the separate extension](extension.md). Every Pacific slate keeps its first successful eligible freeze. Use distinct cohort and procedure IDs. The two versions on December 21 overlap and must never be pooled. The [run index](pilot.json) records the independent artifact digests and freeze hashes. The [first board](https://github.com/georgemunoz1-ui/sports-model/blob/1f14e7e6946c666fa53ed87629b817c76c954325/research/shadow_council/primary.csv) and [separate prior-season board](https://github.com/georgemunoz1-ui/sports-model/blob/1f14e7e6946c666fa53ed87629b817c76c954325/research/shadow_council/extended.csv) each show every scheduled contract, including missing probabilities. Read binary percentages as home ML, home ATS or over conditional on a decisive result. A three-way row shows home, away and draw. The exact precision, push mass, source clocks and both quoted prices are in the hosted freeze.

## Execution

The pilot runs in a read-only pull request job. The existing daily workflow will collect the same evidence on its usual schedule once integrated. No separate cron, betting writer, release permission or registry change was added.

- Run `python -m unittest discover -s research/shadow_council -t .` for the local synthetic tests.
- The hosted runner uses `python -m research.shadow_council.freeze refresh shadow research_inputs` after successful verification of the parent. It saves the laws before capturing a new schedule and quotes. A held product stays empty. Never backdate an issuance.
- Read an extracted artifact with `python -m research.shadow_council.grade shadow PIN audit`. Supply the independent SHA-256 of freeze.json as PIN. This checks the original policy, laws, raw quote receipts, schedule orientation and clocks and replays settlements. The default report is pregame only. Use a new output directory for each readback.
- Add `--capture-finals` on a hosted runner to acquire and retain official-status ESPN scoreboards for the original day. The existing daily workflow reads the previous Pacific day's first same-repository main artifact. The pilot uses explicit artifact pins. Pending, void or unverified results have no score. Corrected results require another dated readback. No automatic overwrite or outcome-based choice of snapshot.

## Interpretation

A full comparison uses all applicable numerical seats, an authenticated native control and paired prices for exactly the same fixture and line. Pairwise reports preserve larger denominators. An equal-price market can be scored probabilistically but has no direction. Mean probability distance is total variation. Agreement strictly above 90 percent flags redundancy. Summaries across tracks are descriptive. Score and review each track and market separately. Repeated lines and overlapping model versions are dependent.

CBB native scores and NFL winner and combined products come from the verified refresh. Other sports require a verified same-attempt stage, matching team orientation, exact provider ID and time, retained winner draws, and separately bound distribution reviews for ATS or total. The import refuses unsupported settlements, including NHL regulation in place of full game. Coverage may be zero for an entire track. These exploratory comparisons cannot qualify existing diagnostic distributions for production. Prices are single-provider observations at retrieval. Closing-line value stays unavailable until separately verified closing quotes exist.

## Prior-season sampling

The earlier attempts using team schedules and multi-day ranges produced no eligible prior-season probabilities. They remain logged. The first eligible prior-season cohort uses a predefined single-date calendar sample, fixed_calendar.v1. Take January and February through February 28 for basketball and hockey, June and July for summer sports, Thursday, Sunday and Monday from September 1 to January 10 for NFL, and Friday and Saturday from August 15 to December 7 for college football. Use regular finals for slate participants only. Any failed date holds this arm for its track. The sample omits games and has day-of-week and roster bias. Do not generalize it to a full-season fit.
