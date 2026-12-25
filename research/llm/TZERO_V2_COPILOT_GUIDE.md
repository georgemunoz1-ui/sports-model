# Sports-Model LLM Training and Research Guide
**Model Advancement, Accuracy Governance, and the Copilot Charter**

Repository: github.com/georgemunoz1-ui/sports-model  
Posture: RED/HOLD · NO_PICK · ACTION_OFF · 0 units · Market overlay OFF · board 0/27  
Version 1.0 — December 25, 2026 (sports-model research lane)  
Source artifact: Sports-Model_LLM_Training_Guide.docx (z.ai research-lane build, 19 pp, 10 tables, 2 figures; figures 1-2 appear here as captions — the DOCX lives in the local workspace and is not tracked in this repo, so the tables and captions in this file are the canonical repo representation)

Note: scaffold paths referenced below (`vendor/process_v2/`, `vendor/postseason_arm/`, `sports-model-scaffold.zip`) are local-workspace build artifacts, NOT public repo paths.

---

# 1. Executive Summary

This guide is the operating and training manual for using large language models (LLMs) inside the sports-model research system, an eight-sport forecasting stack (NFL, CFB, CBB, NBA, WNBA, MLB, NHL, MLS) that currently holds the posture RED/HOLD - NO_PICK - ACTION_OFF - 0 official units, with the market overlay OFF and a 0/27 board. It serves a dual purpose, and the distinction matters. First, it trains the LLM copilot: the assistant that audits snapshots, enforces gates, grades resolved games, and drafts research dossiers, and whose most important skill is knowing when to refuse. Second, it defines the pathway by which ledger data eventually trains a specialized model, and the fail-closed conditions under which that is allowed to happen.

The system's own measurements set the agenda. Across 2,338 games in the December scorecard published on the repository README, the model's Brier score of 0.213655 trails the consensus 0.199579; the December 10 v2 diagnostic went 17-11 on Winner, 14-14 on Spread, and 15-12 on Total; and the October 23 challenger deltas were statistically indistinguishable from zero, which is precisely why the control was preserved. Closing that calibration gap, not adding new unverified parameters, is the highest-value work an LLM copilot can support. Every workflow in this guide is built around that conclusion.

Three rules govern everything that follows. The copilot never generates free-form probabilities and never grants pick authority; its outputs are receipts, audits, and graded dossiers. Every proposed adjustment, whether weather, venue, or a fine-tuned model head, must survive the same shadow-only admission gate: at least 50 graded rows in the relevant regime, at least three purged walk-forward out-of-sample folds, and a Brier-improvement confidence interval that excludes zero. And the posture string is invariant under all code changes: the guide's acceptance harness treats any silent posture movement as a failed change.

# 2. System Baseline: What the Stack Is Today

## 2.1 Repository Layout and Posture

The repository at github.com/georgemunoz1-ui/sports-model is organized into twenty-plus top-level directories, each with a distinct role in the evidence chain: engine/ and sports/ carry forecasting logic per league, harness/ carries health checks and refusal tooling, research/ carries quarantined experimental arms, governance/ and evidence/ carry the audit trail, and docs/ carries the V3 architecture and experiment-matrix specifications. Root-level files such as AGENTS.md, AUTHORIZATIONS.md, reliability.json, and state.json define the contract that any assistant operating on the repo must respect. A scaffold archive built in the local workspace (sports-model-scaffold.zip) drops into this layout additively, with vendor/process_v2 carrying the T-Zero Protocol v2 toolkit and vendor/postseason_arm carrying the out-of-band bowl challenger.

The posture is not decorative. RED/HOLD means every lane is research-only; NO_PICK means no forecast carries action authority; ACTION_OFF and 0 official units mean nothing wagered or published as a pick; market overlay OFF means model numbers are never blended into market prices; and the 0/27 board records the outstanding audit backlog. The repository README states these as documentation checkpoint December 11, 2026 UTC, and the local toolkit carries identical strings, so the copilot can treat the posture as a shared invariant across both environments.

## 2.2 Measured Baseline and Why It Matters

Model advancement starts from measured ground, and the measured ground is sobering. The table below collects the quantitative baseline exactly as published on the repository README, plus the local workspace's first graded dossier rows. Two patterns stand out. Calibration, measured by Brier score, is behind a naive consensus, which means probability quality, not opinion quality, is the binding constraint. And none of the recent challenger improvements cleared their confidence intervals, which means the bar for enrolling any new component is currently unmet by evidence.

Table 1: Quantitative baseline, as published and as graded

| Evidence block | Measured result | Reading |
|---|---|---|
| Cross-sport scorecard (2,338 games, Dec 2026) | Model Brier 0.213655 vs consensus 0.199579 | Model trails consensus; calibration is the top priority |
| Dec 10 v2 diagnostic (44 finals) | Winner 17-11 (0.231846); Spread 14-14 (0.521872); Total 15-12 (0.477095) | Spread near coin-flip; Winner and Total below market-grade |
| Oct 23 challenger deltas | CFB +0.000453; NBA possession +0.001298; NBA joint-score +0.003833 | First two intervals include zero; third improved Brier but worsened Winner, so the control was preserved |
| T-Zero v2 admission dossier (workspace, Dec 25, 2026) | 2 graded records; Brier mean 0.172249; ledger head 59f248e79d10791e | n = 2 supports no skill claim in either direction, by design |

The league scope explains why a single number misleads. NFL runs a selected-quarterback contextual Winner model; CFB runs week-specific Elo and form models for FBS, with bowl play gated and not scored by regular-season state; CBB runs a Division I margin and total model; NBA a causal-score baseline; WNBA an FF7 feature set with an availability recovery obligation open (RJ-005, 11 of 17); MLB a frozen V13 Monte Carlo-only Winner; NHL goalie and rest research; and MLS a regulation three-way model. An LLM copilot must never compare Brier scores across these leagues as if they were one experiment, and must never propose promoting a challenger in one league because another league's number looked better.

## 2.3 Known Open Items

Recovery obligations RJ-005 (WNBA availability) and RJ-006 (NFL model restoration, due 1/6) are open, the December 6 rankings were withdrawn, and the December 10 daily card generation run failed with RED health (1 failure, 8 warnings) plus a STALE_SNAPSHOT flag, while the forecast-control observer failed on FAILURE_CLOCK_EVIDENCE_INCOMPLETE. The grading workflow succeeded but recorded no new grades and 0 of 44 exact registered fixture matches, and 55 ATS/total contracts carried unverified quote timestamps. These are the copilot's first targets: stale clocks, unverified quotes, and missing grades are exactly the failure classes the context-engineering chapter is designed to eliminate.

# 3. The Copilot Charter: Role Boundaries and Refusal Taxonomy

## 3.1 What the Copilot Is, and Is Not

The repository's own V3 documentation proposes five AI agents that do not generate free-form probabilities: evidence, market observation, inference, and audit roles, all bounded. The copilot charter adopts that boundary wholesale. The LLM may read snapshots, run gates, produce zero-authority receipts, grade resolved games against verified resolutions, compute calibration metrics, and draft research dossiers. It may not emit a pick, a stake, or a probability that has not come from the pinned arm catalog and passed the prequential mint window. Where a human operator might flex a rule under time pressure, the copilot must fail closed, because an assistant that negotiates with its own gates is worse than no assistant.

Authority in this system is expressed in receipts, and every receipt carries zero authority by default. The postseason bowl arm, for example, is identified as cfb.fbs.bowl_challenger.v0_1.research_only, tagged with the out-of-band marker **, and its diagnose() wrapper converts any vetoed scope into a DiagnosisReceipt with forecasts = 0, official_units = 0, and action_authority = false. The copilot's job is to reproduce this shape everywhere: a refusal is not an error message, it is a structured, hash-referenced artifact that can be graded later like anything else.

## 3.2 Refusal Taxonomy

Refusals are the copilot's most frequent correct behavior, so they are enumerated, not improvised. The taxonomy below covers the gate codes implemented in the workspace scaffold and toolkit, each of which is covered by unit tests that run before any merge. When a situation matches none of these rows, the default is still refusal with a free-text reason, never improvisation, and the refusal is logged to the ledger like any other row.

Table 2: Refusal taxonomy with gate codes and receipt semantics

| Gate or rule | Trigger | Copilot behavior |
|---|---|---|
| CFB_POSTSEASON_WEEK_RESET_HOLD | Bowl or postseason scope reaching a week-1 state | Zero-authority receipt; no forecast emitted |
| CFB_POSTSEASON_HOLD | Regular-season weekly state asked to score bowls | Zero-authority receipt; posture unchanged |
| USE_REGISTERED_WEEK1_SELECTED_ARM | Week-1 regular-season game without the registered arm | Redirect to cfb.fbs.elo_context_logit.v1_0.week1_shadow |
| Quarantine refusal (verify_ledger_path) | Ledger path inside demo/, experiments/, or research/, or marker content in the file | FAIL 0 receipt; the quarantined ledger is never read as live |
| Freshness gate failure | Any Stage-1 input older than its cap | Snapshot rejected; no projection; gap logged |
| NO_EDGE (classify_edge) | Post-panel edge below the 1.5 pp null band | No pick; overlay stays OFF; candidate only after a prequential mint |

## 3.3 Hard Prohibitions

Three prohibitions are absolute and worth stating plainly. The copilot never invents numbers: any figure it cannot trace to a verified source, a pinned arm, or the market snapshot is marked as an assumption or refused. The copilot never edits posture strings, board counts, or gate code to make a result fit; the acceptance harness in chapter 8 fails any change that moves them silently. And the copilot never treats an unverified input as bound: UNBOUND is a status with consequences, not a label, and the Hawai'i Bowl row graded in the workspace carries that lesson in its own provenance field, where the original ledger row was absent and the reconstruction says so on its face rather than hiding the gap.

# 4. Context Engineering: Snapshot and Prompt Discipline

## 4.1 The Stage-1 Snapshot Contract

Every game an LLM touches enters through a structured snapshot, not through prose. The snapshot template in vendor/process_v2/process_v2_snapshot_template.json fixes the fields: event identity, kickoff pinned by at least two independent sources with at least one minute-precision source, the five core inputs with freshness ages, the market snapshot with exchange ladders and no-vig derivations, and, since the shadow-only update, a structured site block and a structured weather block whose regime_tag is computed, never hand-written. The copilot's first task on any game is to validate this contract and refuse on any gap; a missing kickoff source or an out-of-cap input is a rejection at Stage 1, not a footnote.

Freshness caps are the spine of the contract, because stale inputs were the root cause of the December 10 run failure and of the Houston-Philadelphia diagnostic audited in the workspace. The HOU@PHI diagnostic carried a season-PPG ratings feed roughly 2,144 hours old at a 168-hour cap, and its weather figure, the only input with a six-hour cap, is precisely the one that changed the game. The caps below are enforced in code (FRESHNESS_CAPS_H in the engine); the copilot echoes them in every audit receipt.

Table 3: Stage-1 freshness caps (FRESHNESS_CAPS_H)

| Input | Cap (hours) | Failure mode observed in practice |
|---|---|---|
| ratings | 168 | HOU@PHI diagnostic ran a ~2,144-hour-old PPG feed; the audit labeled it pre-news |
| injury_report | 24 | Barkley out and McKee starting arrived inside the window; a stale feed missed both |
| weather | 6 | 98-99% rain probability and 20-24 mph gusts invalidated the pre-news total of 44.12 |
| market_snapshot | 12 | Dec 10 run flagged STALE_SNAPSHOT; the market block must be re-read at the mint window |
| depth_chart | 24 | Personnel shocks (portal, opt-outs) are invisible to an out-of-cap depth chart |

## 4.2 Prompting the Gates, Not the Model

Prompts to the copilot should ask for gate verdicts, not opinions. A well-formed audit request names the stages, quotes the snapshot fields verbatim, and requests a receipt with pass/fail per gate and a chain reference. A poorly formed request, such as asking what the model thinks of tonight's slate, invites exactly the free-form probability generation the charter forbids, and the correct response is a redirect to the gate structure, not an answer. Appendix B provides three copy-paste prompt templates in this style: a Stage-1 snapshot audit, a Stage-5 dossier grading, and a fine-tune dataset quality check.

The worked example worth internalizing is the Houston-Philadelphia Thursday game graded in the workspace. The verified final was Texans 17, Eagles 13 in steady rain, confirmed by two independent sources (the ESPN game page, gameId 401873140, and the club recap). The v1 diagnostic's machine-learning call at 72.7 percent won, its ATS call at 52.47 percent lost, the pre-news total of 44.12 missed the actual 30 by 14.12 points, and the market's post-news total of 35.5 still overshot by 5.5. The grading receipt records all of this under regime STORM_FLAG, separates the right answer from the wrong process, and keeps the dossier's no-skill-claim rule intact at n = 2. That separation, outcome from process, is the copilot's core writing discipline.

## 4.3 Shadow-Only Weather and Venue Fields

Weather and venue are metadata until the evidence ledger earns them a parameter, and the toolkit enforces this in code. regime_tag() classifies a weather block as STORM_FLAG (precipitation probability at or above 60 percent, gusts at or above 20 mph, or temperature at or below 25 degrees Fahrenheit), WIND_FLAG, COLD_FLAG, or NONE, and NONE_RECORDED when no scan exists; site_guard() zeroes home-field advantage outright at neutral sites and otherwise permits only the arm's fixed structural constant, returning venue_model NONE. These tags feed the Stage-5 divergence measurement, where market totals minus actual totals are tracked per regime; the first two observations, plus 5.5 points of market overshoot under STORM_FLAG and minus 21.5 under the bowl's NONE_RECORDED, are measurements, not parameter actions, and the enroll gate refuses any action at the current sample sizes.

# 5. The Fine-Tuning Pathway: From Ledger to Model

## 5.1 When Fine-Tuning Is Allowed at All

A fine-tune is a model change, so it inherits the same admission discipline as any challenger: it must beat its baseline out of sample, under purge, before it is allowed near an enrolled lane. The gateway question is therefore volume and provenance, not enthusiasm. The current ledger holds a handful of graded records; the repository's own evidence spans thousands of games but only a fraction carry verified resolutions with the full Stage-1 contract. Until the regime ledger reaches at least 50 graded rows per regime and three purged folds per evaluation, the honest answer to can we fine-tune yet is no, and the copilot should say exactly that, with the gate receipt to prove it.

## 5.2 Constructing the Dataset

Training pairs are extracted, never authored. Each pair binds a prompt, the exact Stage-1 snapshot JSON with gate receipts and freshness ages as they stood at the mint window, to a completion, the structured receipt the charter permits: gate verdicts, band or no-band, regime tags, and the graded outcome appended at resolution time. Picks are never completion targets, because pick authority is not a property the model may learn. Sources are the sha-chained lane ledger, the admission dossier, and verified resolutions with their URLs; the December 25 workspace pass graded two records this way, and the December 10 repository diagnostic's 44 finals illustrate the volume available once quote timestamps are verified. Every pair carries its source hashes, and any pair whose inputs failed freshness or whose resolution lacks a verified source is dropped, not cleaned.

## 5.3 Curriculum, Method, and the Guardrails That Do Not Bend

Training proceeds as a staged curriculum so that refusals are learned before judgments. Stage one trains charter compliance: given a scenario, the completion is the correct refusal receipt. Stage two trains snapshot auditing: gate verdicts on synthetic and real snapshots, including deliberately corrupted ones. Stage three trains grading: resolution-bound records to grades, Brier scores, closing-line values, and regime tags. Low-rank adaptation (LoRA) is the practical method for a first pass; commonly used starting ranges in current practice are rank 8 to 32, alpha 16 to 64, dropout near 0.05, learning rates of 1e-4 to 2e-4, and one to three epochs, all to be tuned against the evaluation harness rather than trusted. Full-parameter training is not justified at current data volume.

Table 4: SFT curriculum stages and their gates

| Stage | Training content | Completion target | Stage gate |
|---|---|---|---|
| S1 | Charter and refusal taxonomy scenarios | Structured refusal receipts | Fails any tamper or ordering check -> pair dropped |
| S2 | Snapshot auditing on real and corrupted snapshots | Per-gate pass/fail verdicts | No fabricated field values tolerated |
| S3 | Resolution-bound grading records | Grades, Brier, CLV, regime tags | Resolution must carry verified sources |

Figure 1: Ledger-to-model fine-tune pipeline. Every pair is provenance-bound and every evaluation is out-of-sample; acceptance requires beating the baseline under purge, and pick authority is never a training target.

Two guardrails do not bend regardless of results. First, a fine-tuned assistant inherits the posture: it cannot be granted pick authority, action authority, or unit authority as a training outcome, because those are governance grants, not model properties. Second, leakage control outranks accuracy: purged walk-forward folds with overlapping pre-kickoff windows removed, resolutions joined only after their close, and no market-overlay contamination in completion targets. A model that only improved because it glimpsed closing lines has learned the market, not the game, and the December scorecard's consensus baseline already prices that.

# 6. Evaluation and Acceptance Harness

## 6.1 Metrics and Their Exact Definitions

Evaluation is where enthusiasm goes to be audited, so the definitions are fixed in code and repeated here. The Brier score is the mean of (probability minus outcome) squared over graded calls, where an outcome is 1 for a win and 0 for a loss; pushes are excluded from the Brier entries, which matches the grader implementation and prevents integer-line pushes from polluting the score. Log loss is the negative mean of the natural logarithm of the probability assigned to the realized outcome. Closing line value (CLV) is measured in points gained relative to the verified closing line, sign-aligned to the pick side at half-point granularity: holding a favorite at -6.5 against a close of -7.0 is +0.5, and holding Over 41.0 against a close of 41.5 is also +0.5. Every metric is computed by process_v2_grader.py and printed, never done by hand.

The grader also separates what it grades from what it merely reports. Only picks recorded before kickoff with a probability and a line are graded; totals or margins quoted in conversation without a line, such as the pre-news 44.12 in the HOU@PHI diagnostic, are recorded as observations with their errors, not as calls. This distinction is what allows the dossier to say, without contradiction, that the v1 machine-learning call won while the audit still stands: a right answer from an undocumented process is luck wearing a receipt, and the harness is built to never confuse the two.

## 6.2 Acceptance Gates for Any Change

Whether the change is a weather parameter, a new challenger arm, or a fine-tuned copilot, the same acceptance table applies, and the copilot attaches it to every proposal it drafts. The thresholds mirror WALK_FORWARD_REQUIREMENTS in the engine: at least 50 graded rows in the regime, at least three purged walk-forward folds, and an out-of-sample Brier-improvement interval excluding zero on the positive side. Below those thresholds, enroll_adjustment_gate() refuses by construction, and the refusal text carries the posture string so that nobody can claim the refusal was editorializing.

Table 5: Acceptance harness for any proposed change

| Criterion | Threshold | Verified by |
|---|---|---|
| Regime sample size | At least 50 graded dossier rows in the relevant regime | regime_divergence_summary() |
| Out-of-sample folds | At least 3 purged walk-forward folds | Fold manifest in the dossier |
| Improvement | OOS Brier-improvement CI excludes zero (positive side) | Printed interval, recomputed in code |
| Regression suite | Scaffold tests 6/6; pytest tests research/tests -q green | CI alongside the RED-health guard (PR #181/#182) |
| Posture invariance | RED/HOLD - NO_PICK - ACTION_OFF - 0 units - overlay OFF - board 0/27 | String diff check in the acceptance script |
| Healthcheck | harness/healthcheck.py not RED | CI run log attached to the PR |

## 6.3 Reporting Discipline

The dossier note in the workspace reads, in full, that n = 2 graded rows support no skill claim until the dossier is meaningful, with the direction of any claim following the Brier trend. That sentence is the reporting standard: state the sample size, state the direction, refuse the conclusion. A copilot writing a research summary follows the same shape, leading with what was measured, then what it means, then what it does not yet mean, and it never rounds a losing interval into a winning headline. When the repository scorecard shows the model trailing consensus by 0.014 Brier across 2,338 games, the honest framing is a gap to close, not a near miss to explain away.

# 7. Research Workflows for Model Advancement

## 7.1 The Advancement Loop

Model advancement in this stack is a loop, not a leap, and Figure 2 shows it end to end. A hypothesis enters at Stage 3 as an edge classification against the 1.5 pp null band; anything below the band is NO_EDGE and stops there. Surviving hypotheses become shadow tags (regime, site, personnel), the dossier measures whether the market-implied band diverges systematically in that regime, purged walk-forward folds test the hypothesis out of sample, and the fail-closed enrollment gate admits or refuses. The market itself is the anchor at Stage 2: weather and venue effects enter the numbers through market-inferred sigma and margin bands, which is why a rainy Thursday already produced a 35.5 total without anyone bolting a rain coefficient onto the model.

Figure 2: The shadow-only advancement loop. Refusals from the enrollment gate loop back into measurement; the market-inferred band is where weather and venue already live.

## 7.2 Challenger Discipline and the Experiment Matrix

The repository runs its research through an experiment matrix (E01 through E14) and a structural rule the October 23 deltas demonstrated perfectly: the NBA joint-score challenger improved Brier by +0.003833 with a positive interval, yet it worsened the Winner metric, so the decision recorded was to preserve the control. That is the discipline in one sentence: a challenger that improves one metric while degrading another is not an upgrade, and the copilot drafting experiment summaries must surface the trade-off rather than bury it. Open research items in the README (#153 FBS/FCS, #169, #179, #180, #160) and the V3 roadmap stages P0 through P3 (source failover and clocks; residual populations with conditional scale; opponent-adjusted recent form with personnel; conformal intervals with an isolated market-informed challenger) define the current frontier, and the copilot's research briefs should map every proposal onto the stage it belongs to.

## 7.3 Prequential Minting and the Bowl Arm Pattern

Research arms run out-of-band under the ** marker with hash-chained ledgers and prequential cutoff enforcement: a forecast only counts if it was minted inside the window before kickoff, on a pinned start time, with inputs as they stood. The workspace arm (cfb.fbs.bowl_challenger.v0_1.research_only) implements the pattern with a SHA-256 chain, 150,000-simulate Monte Carlo at a fixed seed, and zero-authority receipts; the December 24 Hawai'i Bowl row minted minutes before kickoff is the template. The provenance gap found during grading, where the original ledger row was absent from the regenerated tree and the graded reconstruction had to say so on its face, is the cautionary tale: bookkeeping is part of the science, and a chain you cannot reproduce is a chain you do not have.

## 7.4 A Weekly Research Rhythm

Consistency beats intensity in a shadow-only program, so the rhythm below assigns each week's work to a fixed slot. The copilot drafts every artifact in the left column; the human lane owner approves the merge; nothing in the rhythm touches posture. The point of the rhythm is to make the enrollment gate's evidence accumulate on schedule instead of in bursts, because 50 graded rows in a regime arrive one graded week at a time.

Table 6: Weekly operating rhythm

| Slot | Work item | Artifact produced |
|---|---|---|
| Daily | Snapshot audits and gate receipts for the active slate | Stage-1 receipts appended to the lane ledger |
| Post-game | Grade resolved games against verified resolutions | Dossier rows with Brier, CLV, regime tags |
| Weekly | Regime divergence summary and ledger chain verification | Divergence table; verify_chain receipt |
| Weekly | Experiment-matrix updates (E01-E14) and challenger deltas | Research brief mapping to V3 P0-P3 |
| Monthly | Fine-tune dataset review: pair counts, QC pass rate, leakage audit | Dataset manifest with source hashes |

# 8. Governance, Safety, and Fail-Closed Operations

## 8.1 Why Fail-Closed Is the Architecture

The repository's continuous-integration history makes the case for fail-closed better than any argument: PR #181 and #182 added a RED-health guard precisely because the December 10 daily run failed with 1 failure and 8 warnings, and the forecast-control observer failed on FAILURE_CLOCK_EVIDENCE_INCOMPLETE, meaning the system could not prove its own clocks. Fail-closed means the absence of evidence is treated as evidence of failure: a missing source is not a verified empty slate, a missing grade is not a pass, and a clock you cannot verify is a clock that is wrong. The copilot internalizes this by never filling gaps with plausible values; it fills them with refusals.

## 8.2 Quarantine and Credentials

Two operational rules protect the live lane. First, quarantine: anything under demo/, experiments/, or research/ is out-of-band, and the verify_ledger_path harness (a workspace-toolkit component — it is not part of the public repo, per a 2026-12-25 repo-wide code search) refuses such paths, or any file carrying out-of-band markers, from being read as live state; the copilot runs this harness before ever citing a ledger. Second, credentials: API keys and tokens that surface in logs or environment dumps are never printed, stored into ledgers, or echoed into documents, and the z.ai command-line tooling used in the workspace is invoked without exposing its configuration. The December 10 finding of 55 ATS/total contracts with unverified quote timestamps shows the cost of skipping verification; the quarantine rules exist so the copilot's own outputs never add to that class of finding.

## 8.3 Change Management

Every change to gates, grading, or enrollment semantics travels as a pull request with the acceptance table of chapter 6 attached, lands on a NO_OUTPUT_CHANGE branch first when it touches posture-adjacent code, and carries its test evidence in the description. The scaffold pattern used in the workspace is the recommended vehicle: additive vendor directories, a test suite that runs with a single command (PYTHONPATH=. python3 -m unittest discover -s tests -v), and zero overwrites of existing files. Silent posture movement, board-count drift, or gate-code edits inside a feature commit are treated as failed changes regardless of what they improve.

# 9. Conclusions and Recommended Next Steps

The system's binding constraint is calibration, not ideas: the model trails consensus by 0.014 Brier across 2,338 games, spread accuracy sits at a coin flip, and recent challengers have not cleared their intervals. The LLM copilot's contribution is therefore procedural as much as analytical: it keeps snapshots honest, turns refusals into structured receipts, grades every resolved game into a hash-chained dossier, and accumulates the regime evidence that the enrollment gate demands. The fine-tuning pathway defined in chapter 5 is ready to execute the moment the evidence thresholds are met, and not a day before, which is exactly the point.

Table 7: Recommended next steps with owners and timelines

| Step | Owner | Timeline | Expected outcome |
|---|---|---|---|
| Close recovery obligations RJ-005 (WNBA availability) and RJ-006 (NFL model restoration) | Repo maintainer | 2-4 weeks | Two open RED-health items cleared |
| Grow regime ledger to 50+ graded rows per regime | Lane copilot | Weekly, ongoing | Enrollment gate evidence base |
| Build the SFT pair extractor v0 with de-identification and QC | Engineering | 1-2 weeks | Dataset manifest with source hashes |
| Wire the acceptance harness into CI next to the RED-health guard | Engineering | 2-3 weeks | Posture-invariance and test gates automated |
| Sequence shadow experiments to the V3 P0-P1 stages | Research | Monthly cadence | Challenger deltas with clean intervals |

The closing statement of this guide is the same sentence the toolkit prints on every refusal: RED/HOLD - NO_PICK - ACTION_OFF - 0 units - Market overlay OFF - board 0/27, unchanged by code and not merely by policy. Advancement in this system means earning the right to change that string through evidence, one purged out-of-sample fold at a time, and the trained copilot is the instrument that keeps the earning honest.

# Appendix A: Gate, Arm, and Posture Reference

This appendix consolidates the identifiers a copilot cites most often, so that receipts are written from one authoritative table instead of from memory. Arm identifiers are pinned strings; treating a variant spelling as equivalent is itself a gate failure.

Table 8: Reference identifiers

| Item | Value | Notes |
|---|---|---|
| Posture string | RED/HOLD - NO_PICK - ACTION_OFF - 0 units - Market overlay OFF - board 0/27 | Invariant under all changes |
| Bowl research arm | cfb.fbs.bowl_challenger.v0_1.research_only | Out-of-band marker **; SHA-256 chained |
| Registered week-1 CFB arm | cfb.fbs.elo_context_logit.v1_0.week1_shadow | Required by USE_REGISTERED_WEEK1_SELECTED_ARM |
| Registered week 2+ CFB arm | cfb.fbs.elo_form_logit_ridge.v1_0.shadow | Regular-season weekly state |
| Edge null band | 1.5 pp (STALENESS_NULL_PP) | Below this: NO_EDGE |
| Enrollment requirements | n >= 50 regime rows; >= 3 purged OOS folds; Brier-improvement CI excludes zero | WALK_FORWARD_REQUIREMENTS |
| Monte Carlo settings | 150,000 sims, fixed seed, rho-mix normals | Bowl challenger and v2 engine |

# Appendix B: Prompt Templates

The three templates below are written to elicit receipts, not opinions, and they are deliberately literal: they name the stages, quote the artifact contract, and specify the output shape. Replace bracketed fields with real values from the snapshot or dossier; everything else should be passed through unchanged so that responses stay comparable across weeks.

**B1. Stage-1 snapshot audit**
ROLE: snapshot auditor for the sports-model lane (research-only).
INPUT: the Stage-1 snapshot JSON below, verbatim.
TASK: for each gate, return pass/fail with the failing field: kickoff_pin (>=2 sources, >=1 minute-precision), freshness (ratings 168h, injury 24h, weather 6h, market 12h, depth 24h), ocr_reconciled, site.neutral_site present, weather.regime_tag computed.
RULES: unverified inputs are UNBOUND; do not infer values; do not score.
OUTPUT: one receipt object, fields: gate, verdict, failing_field, note.
SNAPSHOT: [paste snapshot JSON here]

**B2. Stage-5 dossier grading**
ROLE: dossier grader (conversation-class or prequential-class record).
INPUT: record JSON (picks, entry/close lines, regime, venue) + resolution JSON (scores, winner, >=2 verified source URLs with retrieval dates).
TASK: grade every pick (WIN/LOSE/PUSH), compute Brier and log-loss per pick, CLV in points gained vs close (half-point granularity), then regime-tag and append the graded row to the dossier chain (prev_sha16 required).
RULES: no pick without a pre-kickoff probability and line; pushes excluded from Brier; state n and refuse skill claims while n is small.
OUTPUT: grade receipt + dossier summary + regime divergence row.

**B3. Fine-tune dataset quality check**
ROLE: dataset QC auditor for the ledger-to-model pathway.
INPUT: candidate training pairs with source hashes and resolution refs.
TASK: verify each pair: prompt == snapshot-as-stood (no post-news fields), completion is a receipt (never a pick), resolution verified with URLs, freshness ages within caps at mint time, hashes match ledger rows.
RULES: drop, never clean, any failing pair; report pass rate and drop reasons; no pair may carry closing-line information in its completion target.
OUTPUT: QC manifest: n_total, n_pass, n_dropped, drop reasons by class.

# Appendix C: Glossary

Table 9: Glossary of system terms

| Term | Definition |
|---|---|
| Prequential minting | Recording a forecast inside the pre-kickoff window on a pinned start time, so grading joins the record to inputs as they stood |
| NO_PICK | Posture state in which no forecast carries action authority; the copilot default |
| Zero-authority receipt | A structured refusal or diagnostic output with forecasts = 0 and official_units = 0 |
| Fail-closed | Treating missing or unverifiable evidence as a refusal rather than a default pass |
| HFA | Home-field advantage, applied only as the arm's fixed structural constant; zeroed at neutral sites |
| CLV | Closing line value: points gained versus the verified closing line, sign-aligned to the pick side |
| Brier score | Mean squared error of probabilistic calls; pushes excluded per grader convention |
| Log loss | Negative mean log-probability assigned to realized outcomes |
| Purged walk-forward | Out-of-sample evaluation whose train and test folds have overlapping pre-kickoff windows removed |
| STORM_FLAG | Weather regime tag: precip >= 60%, gust >= 20 mph, or temp <= 25 F; measurement only |
| Market-inferred sigma | Margin and total uncertainty bands derived from the no-vig market snapshot |
| Out-of-band marker (**) | Label isolating research-lane outputs from live-lane state |

# Appendix D: Repository File Map for the Copilot

The map below tells the copilot where each kind of truth lives, based on the repository's top-level layout as published and the additive vendor tree delivered in the scaffold. Reading the wrong directory is a provenance error even when the content looks right, because research/ and demo/ are quarantined by design.

Table 10: Repository map and copilot roles per area

| Path | Contents | Copilot role |
|---|---|---|
| engine/, sports/ | Per-league forecasting logic and league scope | Read-only reference; never edit without a PR |
| harness/ | Health checks, refusal tooling, verify_ledger_path | Run before any ledger citation |
| research/ | Quarantined arms and ledgers | Quarantined; cite only as out-of-band ** |
| governance/, evidence/ | Authorizations, audit trail, reliability data | Source for posture and provenance checks |
| docs/ | V3 architecture (P0-P3), experiment matrix E01-E14 | Research briefs must map to these specs |
| scripts/, tests/ | Utilities and unit tests | Extend additively; keep suites green |
| vendor/process_v2/ (scaffold, local workspace) | T-Zero v2 engine, grader, snapshot template, dossier | Primary working toolkit for the copilot |
| vendor/postseason_arm/ (scaffold, local workspace) | Bowl challenger arm, test, demo, ledger sample | Pattern reference for prequential minting |
