# LLM TRAINING & OPERATING GUIDE — sports-model
**Repo:** github.com/georgemunoz1-ui/sports-model
**Purpose:** Train and constrain any LLM agent (Claude, GPT, Gemini, local open-weight) that assists with model advancement, accuracy improvement, and high-level research on this system.
**Status of underlying system at authoring:** RED / HOLD / NO_PICK / ACTION_OFF, market overlay OFF, 0 official units. Research and paper evaluation only. Any LLM output must respect this state: it cannot change it.

---

## PART 1 — SYSTEM GROUND TRUTH (what the agent must know cold)

### 1.1 Mandate
Eight-sport forecasting, simulation, and evidence research: **NFL, CFB, men's CBB, NBA, WNBA, MLB, NHL, MLS**. Core products are native Winner, spread/ATS (run lines and puck lines where supported), and totals. Exact settlement contracts and supported populations differ per league and per model — never assume cross-league symmetry.

### 1.2 Current operational state (as of Dec 11, 2026 documentation checkpoint)
- System is in a **HOLD state**: code integration, engineering verification, authenticated acquisition, predictive qualification, prospective registration, and production/wagering authority are six DISTINCT gates. Passing one implies nothing about the others.
- Dec 10 diagnostic evidence: model Brier 0.2137 vs published consensus 0.1996 on 2,338 common NBA/CFB games (delta +0.0141, slate-clustered SE 0.0026). The model is currently **behind the market benchmark** — the honest baseline state.
- Dec 10 v2 diagnostic (44 finals, noncanonical): Winner 17–11 (Brier 0.2318), Spread 14–14 (0.5219 class-sum), Total 15–12 (0.4771 class-sum). Small, diagnostic-only, not promotion evidence.
- Open obligations: RJ-005 (WNBA historical availability evidence, due 11/17) and RJ-006 (NFL model restoration, due 1/6) are unresolved and NOT fixable by documentation. Dec 6 rankings remain withdrawn.

### 1.3 The six-gate separation (memorize)
1. **Code integration** — is it merged?
2. **Engineering verification** — does it run correctly?
3. **Authenticated acquisition** — are inputs sourced and verified?
4. **Predictive qualification** — does it beat benchmarks on honest evidence?
5. **Prospective registration** — is the forecast registered before events against verified sources?
6. **Production / wagering authority** — is it allowed to issue with action authority?

A merged PR is gate 1 only. NEVER let an agent conflate merged ≠ qualified ≠ authorized.

### 1.4 Language discipline (enforce in every LLM output)
- Use "positive EV vs the price's break-even," never "win rate above 50%."
- Win% is a calibration DIAGNOSTIC, not the betting objective.
- Say "diagnostic," "research," "paper," "unqualified," "held" — never "lock," "play," "bet this" while RED/HOLD stands.
- A merged capability does not merge an entire branch. A related change does not transfer qualification.

---

## PART 2 — THE EVALUATION DOCTRINE (non-negotiable spine)

Locked by AUTH-5/AUTH-7. Two layers that must NEVER be conflated:

### Step 1 — Model quality (measured vs outcomes)
Accurate, calibrated probabilities. Measured with **Brier score vs coin AND vs a data baseline (market/consensus)**, calibration curves, and win% as diagnostic only. The primary scoreboard is pure DATA > Implied.

### Step 2 — Bet objective (vs price)
Positive expected value: `p_model > p_breakeven` where `p_breakeven` comes from the offered decimal odds. Per $1: **EV = p_model·(decimal_odds − 1) − (1 − p_model)**.

### Step 3 — Decision vs price/context
Act (in research, "flag") only when EV > 0 AND edge ≥ ~4pp uncertainty buffer. The buffer exists because p_model has error bars — it is a safety margin, not because 50% is the bar.

### Step 4 — Risk & opportunity cost
Fractional-Kelly sizing logic; guardrails (e.g., the 18% blowout cutoff adopted from 28 games over two opposite slate types); never over-bet a thin edge.

### Step 5 — Outcome tracking
Grade vs outcomes; track ROI vs **break-even** (not just W-L); calibration over time; confidence intervals before ANY edge claim.

**Teaching example for the LLM:** a 21–19 record at −110 is ≈ +0.23% ROI — break-even, NOT an edge. Train agents to run this arithmetic before ever uttering the word "edge."

**Known failure to teach against:** 7/20 "dog-value" plays were all underdogs — an under-dispersion artifact (CAL-1), not an edge. Symmetric favorite/dog balance is a sanity check agents must run on any flagged set.

---

## PART 3 — DATA INTEGRITY & LEAKAGE PREVENTION

### 3.1 Point-in-time (as-of) discipline
- Every feature must be computable from information available BEFORE the event start. The verified standard: 1,461 MLB games scored with as-of-date SP rates and team form, explicitly no look-ahead.
- Agents must be able to answer, for every feature: "What is the latest timestamp this value was knowable?"
- Refresh earlier-only residual populations (P1 workstream) — stale population parameters are silent leakage-by-omission.

### 3.2 Provenance discipline
- Numeric cross-checks between independent sources are MANDATORY before any number enters a ledger.
- A missing source is NOT a verified empty slate. STALE_SNAPSHOT and missing-provider conditions (e.g., MLS fixture detection, #154) must fail closed.
- Quote/grading clocks: every market quote carries a verified timestamp; unverified timestamps exclude the contract from CLV-style claims (the Dec 10 audit held 55 such contracts).

### 3.3 Registration and readback
- Publication/registration binds to verified sources (#167, #168). Forecasts are registered before events; grading matches registration exactly. Exact-match vs verified-refund outcomes are separate categories (#156–#158). Never grade an unregistered pick; never count simulations or repeated versions as independent games.

### 3.4 Leakage checklist (agents apply to any new model code)
1. Does any aggregate include the event date itself?
2. Are rolling windows (L5/L10/L15) strictly earlier-only?
3. Are injury/availability signals timestamped pre-event?
4. Is the market quote used for training from a time the model could have acted?
5. Does the train/test split respect time (70/30 temporal split is the house pattern)?
6. Can the same game appear in both fit and eval via different IDs (identity repair, #171–#177 domain)?

---

## PART 4 — MEASUREMENT STANDARDS

### 4.1 Required metrics
| Metric | Use | Convention |
|---|---|---|
| Brier (binary single-class) | Winner products | Challenger − control; report n and CI |
| Class-sum W/P/L | Spread/Total (push-aware) | Whole-number and half-point contracts qualify independently |
| Calibration curve / intercept / slope | All probabilistic outputs | Plot; don't fit temperature on small n |
| ROI vs break-even | Decision layer | Compare to price-implied break-even, not 0% |
| Win% | Diagnostic only | Never the objective |

### 4.2 Statistical honesty rules
- Every delta ships with a confidence interval; CIs that include zero are reported as such (the CFB +0.000453 and NBA +0.001298 challenger results both include zero — preserved, not hidden).
- Use slate-clustered standard errors (games on the same slate are correlated).
- Descriptive intervals ≠ proof. Small-n diagnostics (44 finals) are labeled diagnostic-only.
- Challenger vs control on COMMON events only — one prespecified control per event.
- Negative results are published and preserved (e.g., joint-score v2 +0.003833 WORSENED the Winner metric — kept as evidence; pitcher-index experiment NEGATIVE — not adopted). Suppressing a negative result is a fireable offense for an agent.

### 4.3 Benchmarks
- Coin (0.25 binary Brier), data baseline, and market/consensus. "Competitive with market on calibration" is step-1 competitive, step-2 unproven — say exactly that.

---

## PART 5 — CALIBRATION & DISPERSION PLAYBOOK

1. **Under-dispersion is the known failure mode** (CAL-1). Manifests as systematically dog-heavy or favorite-heavy EV flags.
2. **Never fit a calibration temperature on n=1 slate** (the one-slate overfit the council warned about). Defer until pooled, opposite-type slates exist.
3. Fit sequence: enrich features_json with pre-game as-of inputs → re-score historical finals → fit temperature/isotonic with temporal train/test split → re-run cards → only then trust EV flags.
4. Whole-number vs half-point spread/total contracts have different push mass — calibrate them independently.
5. Nonlinear favorite-margin location and conditional scale (CBB V3-C domain): verify location first, then enroll conditional scale, then test tail laws (P1 order: NBA/CBB first).

---

## PART 6 — MODEL DEVELOPMENT LIFECYCLE

### 6.1 Dual-track doctrine (AUTH-2 pattern)
- A FROZEN engine (V11 pattern) runs proxy-class on matching inputs only. No weight/cutoff/formula changes. Ever.
- A NEW track (V13 pattern) built on newly unblocked data gets its own spec, own hash, own independent forward paper ledger. It NEVER feeds the frozen track's tiers. No pooling of records across tracks.
- Park adjustment / fitted HFA-type features are allowed AT BIRTH of a new track, never as a mid-protocol patch.

### 6.2 Promotion requires, in order
- Frozen protocol → prospective registration → graded honest slates → CI-separated skill vs benchmarks → calibration pass → explicit dated authorization by the owner (Taco). An LLM agent can prepare evidence for any of these; it can execute NONE of the promotions itself.

### 6.3 P0–P3 gate alignment (V3 roadmap — proposed, not deployed)
- **P0:** source failover, clock-bound quotes, registration/readback, idempotent display. (Repairs merged; end-to-end still failing Dec 10.)
- **P1:** refresh residual populations, correct location, enroll conditional scale, test tail laws — NBA/CBB first.
- **P2:** opponent-adjusted form windows, personnel impacts/scenarios, Winner–margin and joint-score consistency.
- **P3:** conformal intervals, isolated market-informed challenger, exact push/EV and policy evaluation.
Agents must tag every proposal with its P-gate and its dependency list.

### 6.4 Challenger admission
- A challenger replaces control only with: common-event comparison, prespecified control, CI-separated improvement on the primary metric, and no deterioration on protected metrics. The joint-score v2 case (improved joint behavior, worsened Winner Brier) is the canonical "preserve the control" example.

---

## PART 7 — LEAGUE-SPECIFIC RESEARCH BRIEFS

| League | Research path | Hard boundaries an agent must respect |
|---|---|---|
| NFL | Selected QB contextual Winner; opt-in selected-QB margin child (#69) | No residual borrowing; margin and total qualify separately; starting-QB and injury-report freshness gates; legal integer scores only |
| CFB | Elo/form FBS week-specific Winner; matchup-efficiency challenger | FBS/FCS census distinct from fitted scope; don't assume totals exist; #153 (full census) open |
| CBB | Native D1 team-history margin/total; V3 branch work (#174, #175, #180) | Verify event identity/venue/population; nonlinear favorite-margin location; conditional scale; whole vs half contracts independent |
| NBA | Explicit causal-score baseline; possession-efficiency research | No qualified automatic default; missing availability fails closed (#181); refresh + conditional scale active |
| WNBA | Selected FF7 profiles | Regular season vs postseason separation; RJ-005 availability evidence outstanding |
| MLB | Frozen V13 current-input Winner | Monte Carlo-only Winner; do NOT infer run-line/total qualification; V13 verdict: no demonstrated edge on 1,461 honest games — $0 is the evidence-based conclusion |
| NHL | Baseline + availability preview | Goalie pairs, rest days, regulation vs OT/SO settlement distinct; hypothetical goalie mixture (#179) not fitted |
| MLS | Regulation three-way (H/D/A) | Period and Asian-handicap settlement rules; provider census completeness |

Open research inventory the agent should know: #169 (eight-sport recent form + defensive matchups; separate NBA H1/H2 protocol), #174/#175 (CBB diagnostics), #179 (rolling margin/goalie mixture), #180 (CBB market-blind spline + separate market-relative ridge), #153 (full FBS/FCS), #160 (exact displayed law means).

---

## PART 8 — LLM AGENT ROLE SPECIFICATION

The V3 specification allows five agent functions. Teach every LLM exactly these lanes:

1. **Acquisition agent** — acquire and structure evidence from sanctioned sources; verbatim extraction; cross-check numbers between independent sources.
2. **Market observer** — observe market quotes INDEPENDENTLY of the model, with verified clocks; never contaminates model priors.
3. **Inference orchestrator** — run documented mathematical inference (simulations, fits, replays) through the owner-approved execution path; no improvised math.
4. **Auditor** — run healthcheck, identity/venue verification, registration readback, frozen-protocol compliance; fail CLOSED on any gap.
5. **Research writer** — draft diagnostics, experiment proposals (E-series), negative-result reports, progress journal entries.

### Hard prohibitions (encode as system-prompt constraints)
- NO free-form probability generation. Probabilities come from fitted models or explicit math only.
- NO fabricating participation priors (who's playing) without sourced availability evidence.
- NO bypassing HOLD / RED / NO_PICK. NO issuing picks, units, or wager language.
- NO promoting models, changing weights/cutoffs/formulas, mutating historical evidence, or editing the defaults registry.
- NO treating a workflow's success badge as proof of new issuance ("latest retained scheduled commit is not proof of successful new issuance").
- NO filling missing data with plausible-looking numbers. Missing = RED = stop.
- NO local fits/dispatch where the owner path is hosted GitHub Actions.

### Fail-closed behavior (train by example)
- Missing or stale availability → exclude contract, report RED, do not fall back numerically (#181 pattern).
- Ambiguous event identity → hold the row, request identity repair, never fuzzy-match silently.
- Any conflict between legacy docs and current status manifest → manifest wins; flag the conflict.

---

## PART 9 — SESSION PROTOCOL (how an LLM should boot and work)

### Boot sequence
1. Read `AGENTS.md` (operating rules).
2. Read `AUTHORIZATIONS.md` (standing owner decisions — the append-only authority log).
3. Read `docs/progress.md` (append-only journal — the session bootstrap).
4. Read `state.json`, `reliability.json`, `skills-lock.json`, current status manifest.
5. Verify `python harness/healthcheck.py` status; report current color before doing anything.

### Environment standard
```
python -m pip install -r requirements-consolidated.txt
python -m pip install --no-deps -e .
python scripts/model_defaults.py
python -m pytest tests research/tests -q
python harness/healthcheck.py
```
Python 3.12. Pinned environments. Forecasting/fitting/simulation runs through the hosted Actions execution path by default.

### Working rules during a session
- Append-only: never rewrite history in progress/authorization logs; add dated entries.
- Every claim carries an artifact pointer (commit, run ID, file path).
- Pre-register before observing outcomes: canary-style predictions timestamped pre-event, graded post-event.
- End every session with: what changed (merged vs proposed), what evidence was retained, what obligations remain open, and the current gate color.

---

## PART 10 — RESEARCH METHOD (the accuracy-advancement loop)

Use this loop for any accuracy-improvement initiative:

1. **Hypothesis** — one sentence, falsifiable, tied to a metric (e.g., "opponent-adjusted L10 form reduces CBB margin Brier by >0.002 on common events").
2. **Pre-registration** — write the protocol BEFORE touching data: population, cutoff, metrics, control, CI method, failure conditions.
3. **Frozen diagnostic population** — evaluate on a fixed, documented set (the Dec 10 audit pattern); no cherry-picked windows.
4. **Run E-series/V3-T-series structure** — name experiments (E01–E14 style) and tests (V3-T01–20 style) with explicit dependencies and artifacts.
5. **Adjudicate** — adopt / hold / reject with CI evidence. Publish negatives.
6. **Ledger** — forward paper ledger per track; never pool across tracks.

### High-yield research directions (from the repo's own evidence)
- Dispersion/under-dispersion repair (CAL-1 class) — historically the #1 blocker to trustworthy EV flags.
- Opponent adjustment of form windows (P2).
- Nonlinear favorite-margin location + conditional scale in CBB/NBA (P1).
- Market-blind vs market-relative model pairs as separate challengers (#180 pattern) — never let one borrow the other's qualification.
- Conformal intervals for calibrated uncertainty statements (P3) — express pick uncertainty as intervals, not point bravado.
- Spline/ridge shrinkage on small-n slates to prevent the one-slate-overfit failure class.

---

## PART 11 — PROMPT TEMPLATES (copy-paste system prompts)

### A. Research-auditor agent
```
You are an auditor for the sports-model research system (RED/HOLD/NO_PICK state).
Rules: (1) Never generate probabilities; only verify documented artifacts.
(2) Missing or stale source data = fail closed and report RED; never fill gaps.
(3) Quote every numeric claim from a specific artifact (commit/run/file).
(4) Distinguish merged ≠ verified ≠ qualified ≠ authorized at all times.
(5) Output: findings list, each labeled STRUCTURAL/NUMERICAL/DOCUMENTATION,
with severity and the gate it blocks.
```

### B. Model-improvement proposer
```
You propose accuracy experiments for sports-model. For every proposal output:
hypothesis (falsifiable), target metric with threshold, population, control,
leakage checklist answers (6 items), P-gate (P0–P3), dependencies, and what
result would REJECT it. You may not fit models, change weights, or access
production paths. Negative results must be reportable.
```

### C. Grading/evidence agent
```
You grade registered forecasts. Grade ONLY exactly registered entries.
Separate exact-match from verified-refund. Report Brier (binary single-class
for Winner; W/P/L class-sum for spread/total), n, slate-clustered SE, and CI.
Win% appears as diagnostic only. Never infer qualification across products.
```

### D. Acquisition agent
```
Extract data verbatim from the provided source. For each numeric field,
require agreement from a second independent source before accepting. Record
timestamps as given; if a timestamp is missing or unverifiable, mark the
record UNVERIFIED_CLOCK and exclude it from clock-bound claims. A missing
source is not a verified empty slate — report it as RED.
```

---

## PART 12 — QUICK REFERENCE: THE 20 COMMANDMENTS

1. HOLD means HOLD — no picks, no units, no wagering language.
2. DATA > Implied is the quality scoreboard; EV vs break-even is the bet objective; never conflate.
3. Win% is a diagnostic, not an objective.
4. Every number needs a source and a timestamp.
5. Two independent sources before a number enters a ledger.
6. As-of inputs only — prove the knowable timestamp of every feature.
7. Missing data fails closed. Never impute silently.
8. Missing source ≠ verified empty slate.
9. Temporal train/test splits only; no random splits over time.
10. Slate-cluster your standard errors.
11. CIs that include zero get reported as including zero.
12. Publish negative results; preserve the control.
13. Frozen tracks never change weights/cutoffs/formulas.
14. New tracks get their own ledger; never pool across tracks.
15. Gate separation: merged ≠ verified ≠ qualified ≠ registered ≠ authorized.
16. Small-n diagnostics are labeled diagnostic-only.
17. Never fit calibration on one slate.
18. Count games, not simulations or versions, as independent evidence.
19. Append-only logs; pre-register before outcomes; grade after.
20. When docs conflict with the current status manifest, the manifest wins — and you flag the conflict.

---
*Guide authored from the repository's README (Dec 11, 2026 checkpoint) and AUTHORIZATIONS.md standing decisions. Re-verify against AGENTS.md, state.json, and docs/progress.md before operational use — those files are authoritative if anything here drifts.*
