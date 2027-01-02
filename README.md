# Sports Model Research System

Eight-sport forecasting, simulation and evidence research: **NFL, CFB, men's CBB, NBA, WNBA, MLB, NHL and MLS**. Core products are native Winner, spread / ATS (including run and puck lines where supported), and totals. Supported competition populations, forecast products and exact settlement contracts differ by league and model.

**Documentation checkpoint: December 11, 2026 UTC.** Main inspected at [`bb6453fc5ce7`](https://github.com/georgemunoz1-ui/sports-model/commit/bb6453fc5ce728a9f82d769ebb076a37276829e7); latest retained scheduled grading commit is not proof of successful new issuance. This documentation does not change executable behavior.

> **RED / HOLD · NO_PICK · ACTION_OFF · market overlay OFF · 0 official units.** Research and paper evaluation only. Code integration, engineering verification, authenticated acquisition, predictive qualification, prospective registration, and production/wagering authority are distinct.

## December 18 research checkpoint — Forecast Intelligence V3.4.1

**Development handoff:** [Issue #199](https://github.com/georgemunoz1-ui/sports-model/issues/199). Eight sports, nine forecasting tracks (CFB FBS and FCS separately). This checkpoint records reported local research and outstanding acceptance criteria, not deployed capabilities.

| Research milestone | Reported evidence / boundary |
|---|---|
| V3.1–V3.2 | Immutable joint-score laws, deterministic bounded-memory streaming, cached settlement; 56 modeled fixtures × 150,000 draws = 8.4M retained outcomes; reported 680.4× warm settlement speedup, not full-pipeline speed or predictive accuracy |
| V3.3 | Zero-resimulation product recovery; 66 fixtures, 198 slots: 56 ML, 53 captured-line ATS/totals, 59 missing-quote holds, 30 non-D1 abstentions |
| V3.4 | Uploaded receipt reports 185/185 passes; source/commit/environment binding and independent reproduction outstanding |
| V3.4.1 | Proposed 195 requirements: restore canonical INV-166–175, preserve ten cell-engine checks separately; not an executed 195-test suite |

### December 18 research census

| Track | Reported fixtures | Modeled |
|---|---:|---:|
| NBA | 12 | 12 |
| Men's CBB | 42 | 32 |
| NHL | 8 | 8 |
| CFB FBS | 3 | 3 |
| MLS | 1 | 1 |
| NFL, CFB FCS, MLB, WNBA | 0 | 0 |
| Total | 66 | 56 |

Ten CBB non-D1 abstentions remain visible. Independent schedule authentication, current availability, missing quotes and ordinary hosted issuance remain acceptance obligations. Local research is not prospective registration.

### Scientific qualification and controls

- CBB C05: reported margin CRPS improvement 5.43% on 2,808 games / 78 date blocks, Holm-adjusted p=0.001 and cross-market noninferiority; prospective shadow only.
- NFL lattice: reported out-of-time key-number and log-loss improvements on 816 games; CRPS interval crosses zero. No automatic CFB qualification.
- NBA/NHL: covariance, availability, goalie and endgame calibration remain open. MLS venue calibration remains open.
- FAU–UConn: fixture-wide quarantine; unsupported joint total 52.81 versus market reference 68.5. All three Dec 18 CFB totals remain HOLD pending actual generator provenance. Margin-only EPA cannot silently generate totals or count alongside its derivative as independent evidence.
- MDA-01: dynamic source discovery, authenticated pregame clocks and hashes, bounded retries, conflict preservation, explicit holds; no market leakage.
- Exact Joint Outcome Atlas V2: retained score counts, explicit team ownership, scope/tie mass, empirical dispersion, conditional matrices, dependence lift and alternate-line heatmaps. No invented prices or exposure. Equal ±0.5 cover probabilities are valid for no-tie full-game basketball; duplicate or silently clamped thresholds are not.
- Separate forecasting and betting products; missing prices prohibit actual-price ROI. Hypothetical returns are not realized returns.

### Next release gates

P0: restore Phase A clock/registry/census controls; trace and repair CFB total provenance; enforce quarantine through every derived output; reconcile canonical invariant identities; restore hosted daily card generation. P1: commit-bound receipts, independent integration/mutation tests, matched chronological qualification, full-slate cold/warm benchmarks and browser verification.

See [#199](https://github.com/georgemunoz1-ui/sports-model/issues/199) for the full checklist and evidence gaps. The historical sections below retain their December 11 inspection scope; they are not a fresh verification of main or PR status.

## Start here

| View | Purpose |
|---|---|
| [Agent feature map](docs/feature-map/README.md) | Find a field, model, workflow, verification test or evidence handoff by sport and product. |
| [V3 unified architecture](docs/research/V3_UNIFIED_ARCHITECTURE_20261211.md) | Corrected forecasting, simulation, AI acquisition and calibration design; P0–P3 gates |
| [V3 experiment and test matrix](docs/research/V3_EXECUTION_PLAN_20261211.json) | Machine-readable, proposed E01–E14, V3-T01–20, dependencies and artifacts; not runtime configuration |
| [December 10 structural audit](docs/research/DEC10_STRUCTURAL_FORECAST_AUDIT_20261211.md) | Frozen diagnostic population, arithmetic corrections, six structural findings and limitations |
| [Recent integration status](docs/RECENT_CHANGES.md) | December merged changes, open research, retained run evidence |
| [Daily card workflow](docs/DAILY_CARD_WORKFLOW.md) · [incident controls](docs/DEC06_FORECAST_CONTROLS.md) | Native issuance, evidence gates, grading and recovery |
| [Verified simulation cards](docs/VERIFIED_SIMULATION_CARDS.md) · [card reader](docs/CARD_READER_PLAYBOOK.md) | Display only verified draw/law-derived quantities |
| [Cross-sport scorecard](docs/CROSS_SPORT_PRICE_BASELINE.md) · [evaluation contract](docs/CROSS_SPORT_EVALUATION.md) | Common-event scoring and independent quote/CLV evidence |
| [Model selection](docs/MODEL_DEFAULT_SELECTION.md) · [defaults registry](data/model_selection/defaults_v1.json) | Exact model/product/population admission |
| [Model access](docs/CONSOLIDATED_MODEL_ACCESS.md) · [runtime guide](docs/ALL_MODELS_CURRENT_RUNTIME.md) | Existing research entry points; read dated scope before using |
| [Documentation index](docs/README.md) | Full historical and current navigation |

The [dashboard](docs/dashboard.html), [model breakdown](docs/model_breakdown.html) and [system workflow](docs/core_breakdown.html) retain the October documentation checkpoint; they are standalone views, not a live website. See the [October README snapshot](https://github.com/georgemunoz1-ui/sports-model/blob/bb6453fc5ce728a9f82d769ebb076a37276829e7/README.md) and [history](docs/history/2026-10-24-dashboard-refresh/) for preserved historical claims. The December status below supersedes stale open-PR assertions, not historical numerical evidence.

## Latest inspected operational evidence

| Evidence | Outcome / scope |
|---|---|
| [Daily Card Generation](https://github.com/georgemunoz1-ui/sports-model/actions/runs/48724075464), Dec 10 Pacific | Failed; RED health (1 failure, 8 warnings), STALE_SNAPSHOT; source acquisition jobs succeeded but native inference, aggregation and registration jobs skipped |
| [Research forecast control observer](https://github.com/georgemunoz1-ui/sports-model/actions/runs/48725991935) | Failed; December 10 review reports FAILURE_CLOCK_EVIDENCE_INCOMPLETE |
| [Prospective Research Grading](https://github.com/georgemunoz1-ui/sports-model/actions/runs/48731209754) | Successful workflow; Dec 10 review recorded no new grades, 0/44 exact registered fixture matches; not zero registrations globally |
| [CBB V3-C static preflight](https://github.com/georgemunoz1-ui/sports-model/actions/runs/48719050423) | Branch-only static policy/code-identity/registry-scope verification; no fit, promotion or new forecasts |
| December 10 v2 diagnostic review | 44 finals; 28 numerical fixtures, 16 held; 55 ATS/total contracts with unverified quote timestamps; see [audit](docs/research/DEC10_STRUCTURAL_FORECAST_AUDIT_20261211.md) |

Remaining recovery obligations include RJ-005 WNBA historical availability evidence (11/17) and RJ-006 NFL model restoration (1/6); no documentation update resolves them. Dec 6 rankings remain withdrawn. The Dec 10 review is an independent research diagnostic with noncanonical result binding, not a replacement production card.

## Recent changes (merged vs research)

| PR | Integrated change / current boundary |
|---|---|
| [#69](https://github.com/georgemunoz1-ui/sports-model/pull/69) | Shared opt-in margin distributions and NFL selected-QB margin child; earlier README incorrectly listed it as open. No automatic default or qualification transfer. |
| [#146](https://github.com/georgemunoz1-ui/sports-model/pull/146), [#147](https://github.com/georgemunoz1-ui/sports-model/pull/147), [#149](https://github.com/georgemunoz1-ui/sports-model/pull/149), [#151](https://github.com/georgemunoz1-ui/sports-model/pull/151) | Quote/grading clocks, CBB retrospective and frozen holdout/calibration work, scoped collection/identity repair; no general ATS admission |
| [#152](https://github.com/georgemunoz1-ui/sports-model/pull/152), [#155](https://github.com/georgemunoz1-ui/sports-model/pull/155) | Verify displayed favorites, lines, scores and retain verified score-draw views; point-only when draws unavailable |
| [#154](https://github.com/georgemunoz1-ui/sports-model/pull/154) | Detect missing MLS provider fixtures |
| [#156](https://github.com/georgemunoz1-ui/sports-model/pull/156), [#157](https://github.com/georgemunoz1-ui/sports-model/pull/157), [#158](https://github.com/georgemunoz1-ui/sports-model/pull/158) | Eight-league scorecard, exact-match versus verified refund, cutoff/closing/unknown terms separation |
| [#165](https://github.com/georgemunoz1-ui/sports-model/pull/165), [#166](https://github.com/georgemunoz1-ui/sports-model/pull/166) | Dec 6 grading/availability/resumable issuance repair and Python 3.12 grader parity |
| [#167](https://github.com/georgemunoz1-ui/sports-model/pull/167), [#168](https://github.com/georgemunoz1-ui/sports-model/pull/168) | Bind publication/registration to verified sources; CFB source-empty readback and transient archive recovery |
| [#171](https://github.com/georgemunoz1-ui/sports-model/pull/171), [#176](https://github.com/georgemunoz1-ui/sports-model/pull/176), [#177](https://github.com/georgemunoz1-ui/sports-model/pull/177) | CBB history transport repair; separate held-row preview path; four exact CBB identity repairs without weakening venue gates |
| [#181](https://github.com/georgemunoz1-ui/sports-model/pull/181), [#182](https://github.com/georgemunoz1-ui/sports-model/pull/182) | Fail closed before numerical fallback for missing/stale availability; propagate actual RED health to CI and restore pinned MLB archive |

Open research includes [#169](https://github.com/georgemunoz1-ui/sports-model/pull/169) (eight-sport recent form and defensive matchups; separate prospective NBA H1/H2 protocol), [#174](https://github.com/georgemunoz1-ui/sports-model/pull/174) and [#175](https://github.com/georgemunoz1-ui/sports-model/pull/175) (CBB diagnostics), [#179](https://github.com/georgemunoz1-ui/sports-model/pull/179) (rolling margin / hypothetical goalie mixture), [#180](https://github.com/georgemunoz1-ui/sports-model/pull/180) (V3 CBB market-blind spline and separate market-relative ridge), [#153](https://github.com/georgemunoz1-ui/sports-model/pull/153) (full FBS/FCS), and [#160](https://github.com/georgemunoz1-ui/sports-model/pull/160) (exact displayed law means). A related merged capability does not merge an entire branch. See [recent changes](docs/RECENT_CHANGES.md) for inspected status and evidence.

## League and product scope

This is a navigation summary, not a blanket assertion of live readiness. Exact supported product, parent, settlement, population and as-of inputs control admission.

| League | Existing research path | Key boundary / V3 research |
|---|---|---|
| NFL | Selected QB contextual Winner; separate combined, market-informed/live, opt-in selected-QB margin child | No residual borrowing; full-game margin and total qualify separately; starting QB and report freshness, legal integer scores |
| CFB | Selected Elo/form FBS week-specific Winner and matchup-efficiency challenger | FBS/FCS census distinct from fitted scope; do not assume selected parent has totals; [#153](https://github.com/georgemunoz1-ui/sports-model/pull/153) open |
| CBB | Native D1 team-history margin/total and Winner research; V3 CBB branch work | Verify event identity/venue/population, nonlinear favorite-margin location, conditional scale; whole-number and half-point contracts independently qualify |
| NBA | Explicit causal-score baseline; possession-efficiency and independent residual-law research | No qualified automatic default; missing availability-fit enrollment in Dec 10 preview; refresh and conditional-scale research |
| WNBA | Selected FF7 research profiles | Regular season versus postseason; recovery evidence and personnel scope |
| MLB | Frozen V13 current-input Winner research | Monte Carlo-only Winner; do not infer run-line/total qualification or extra-innings settlement |
| NHL | Baseline, provider-season repair, separate availability preview | Goalie pairs, rest, regulation vs full-game OT/SO; hypothetical mixture not fitted |
| MLS | Regulation three-way score path | Home/draw/away, period and Asian handicap settlement; provider census |

Read the actual [defaults registry](data/model_selection/defaults_v1.json) for selected identities; this refresh leaves it byte-for-byte unchanged.

## Measured research evidence (not promotion)

October 23 retained common-event challenger results: binary single-class Brier, challenger minus control. CFB matchup efficiency +0.000453 (1,045 events; interval includes zero); NBA possession efficiency v2 +0.001298 (2,458; interval includes zero); NBA joint-score v2 +0.003833 (2,458; interval +0.001456 to +0.006366). See [original results](docs/research/efficiency_2026_10_23/SWARM_RESULTS_2026_10_23.md). The joint challenger worsened this Winner metric; preserve the control.

December scorecard [#156](https://github.com/georgemunoz1-ui/sports-model/pull/156): one prespecified control per event on 2,338 historical NBA/CFB games, 316 Pacific slates: model Brier 0.213655 vs published consensus 0.199579; delta +0.01408, slate-clustered SE 0.00258, descriptive 95% interval +0.00901 to +0.01914. Published consensus is not an authenticated same-cutoff benchmark. No true entry/close pairs qualified. Do not count simulations or repeated versions as independent games.

December 10 v2 (diagnostic only):

| Product | Record | Brier convention / value |
|---|---|---|
| Winner | 17–11 | Binary single-class 0.231846 |
| Spread | 14–14 | W/P/L class-sum 0.521872 |
| Total | 15–12 | W/P/L class-sum 0.477095 |

## V3 unified roadmap — proposed, not deployed

| Priority | Workstream | Status |
|---|---|---|
| P0 | Source failover, clock-bound quotes, registration/readback, idempotent display | Existing repairs merged; end-to-end Dec 10 failed |
| P1 | Refresh earlier-only residual populations, correct location, enroll conditional scale and test tail laws (NBA/CBB first) | Existing conditional-scale code verified; active inspected artifact empirical/scaling null; new fits unqualified |
| P2 | Opponent-adjusted L5/L10/L15, personnel impacts/scenarios, Winner–margin and joint-score consistency | Related branches exist; proposal and tests not completion |
| P3 | Conformal interval research, isolated market-informed challenger, exact push/EV and policy evaluation | Research only; no implicit overlay or wager authority |

The five proposed AI agents acquire and structure evidence, observe markets independently, orchestrate mathematical inference, and audit. They do not generate free-form probabilities, fabricate participation priors, bypass HOLD, or promote models. Read the [full specification](docs/research/V3_UNIFIED_ARCHITECTURE_20261211.md) and [experiment matrix](docs/research/V3_EXECUTION_PLAN_20261211.json).

## Setup and execution

Use a complete checkout, Python 3.12, and the documented pinned environments. Installation and static/software validation examples:

```bash
python -m pip install -r requirements-consolidated.txt
python -m pip install --no-deps -e .
python scripts/model_defaults.py
python -m pytest tests research/tests -q
python harness/healthcheck.py
```

Actual forecasting, fitting, simulations and inference replays use the owner-required hosted GitHub Actions execution path; any specific approved exception is scoped, not a general bypass. These commands are documentation, not a claim that they ran for this refresh. A missing source is not a verified empty slate. No local fit, dispatch, model-weight change, default change, historical evidence mutation, new registration or release change is implied.

Read [AGENTS.md](AGENTS.md), [operating workflow](docs/OPERATING_WORKFLOW.md), [state.json](state.json), and the append-only [progress journal](docs/progress.md). Use the current status manifest and exact execution evidence, not legacy defaults when they conflict.
