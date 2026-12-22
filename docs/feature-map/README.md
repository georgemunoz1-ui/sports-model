# Sports Model agent feature map

Use this guide to find a model input, decide which component owns a failure, and identify the evidence needed for a handoff. The source baseline is [main at 6054aebd](https://github.com/georgemunoz1-ui/sports-model/commit/6054aebd49be982275eee23f4435bf7292c6af39) on December 21, 2026. The live lookup reads the checkout you run it in. [Separate reviews](reviews.json) capture PRs 210–218 at their inspected revisions. Check their current status before using branch code.

**Research only.** RED/HOLD, NO_PICK, ACTION_OFF, market overlay off, zero units and no automatic promotion. The map makes no model, default, workflow dispatch or release decisions.

See the [runtime evidence audit](EVIDENCE.md) for the [leakage and cleanup backlog](2026-12-21/no-runtime-evidence.csv) and [traced columns](2026-12-21/traced.csv).

## Start in one minute

Run from the repository root with Python 3.10 or later and Git. No packages, credentials, network or model execution are needed. Open the new HTML file in a browser. The data and filters work offline. Source links open GitHub at the recorded revision.

```bash
python3 scripts/feature_map.py --html /tmp/sports-feature-map.html
python3 scripts/feature_map.py --track NFL report_missing_count
python3 scripts/feature_map.py --track NHL --market ATS availability
python3 scripts/feature_map.py --agent AGENT-03 --json
python3 scripts/feature_map.py --file models/current/availability.py
python3 scripts/feature_map.py --id cbb-pace --json
python3 scripts/feature_map.py --inventory verify_stage_reviews
```

For a full machine-readable export, use `python3 scripts/feature_map.py --json`. For all tracked files and top-level Python definitions, use `--inventory --json`. A curated lookup returns 1 when it finds nothing. A review-only match has an empty routes list. The inventory is a fallback for uncurated and historical files. A filename or symbol match does not establish a runtime dependency.

## Coverage

The initial index connects all 616 non-test Python modules in `models`, `pipelines`, `scripts`, `research`, `sports`, `sportsim`, `harness` and `engine` to at least one route. Package initializers, test directories and test modules are excluded from this count. The separate inventory includes those files, examples, historical data, documents and workflows. Read the `sources` list first. The `supporting` list includes older experiments, archived scripts and related code that may never run during a daily card. It is a search index, not an execution order.

The 393 field entries include 360 distinct names. The count covers declared families, observations, parameters, benchmarks and evidence IDs. Fields that repeat across models or input contracts count once in each group. The field map does not claim exhaustive coverage of every transient variable.

## Trace a forecast

```mermaid
flowchart TD
    A[Schedule and identity] --> B[Inputs available by cutoff]
    B --> C[Model and product]
    C --> D[Freeze probabilities and draws]
    A --> E[Independent market snapshot]
    D --> F[Compare exact contracts]
    E --> F
    D --> G[Verify and register eligible rows]
    F --> H[Research card and council review]
    G --> I[Grade matched final outcomes]
    J[Verified finals] --> I
    I --> K[Evaluate by sport and market]
    F --> K
```

The arrows describe evidence flow. A comparison does not change the upstream forecast. A council review cannot grant registration or release. Inspect the specific workflow for executable dependencies.

| Track | First lookup | Evidence boundary |
|---|---|---|
| NFL | `nfl-state` → `nfl-base` → `nfl-qb` | The selected non-tie winner, combined spread, QB margin and live models have separate identities. Use `nfl-context` to audit injuries and travel. |
| FBS | `cfb-scope` → `cfb` → `cfb-law` | Check week, both divisions, neutral venue, prior observations and the separate total head. |
| FCS | `cfb-scope` → `schedule` → `history` | A schedule entry or historical reference cannot establish an FBS-native forecast. |
| CBB | `cbb` → `cbb-pace` → `cbb-price` | Inspect the pinned runner, Division I identity, paired scores and full-game overtime convention. |
| NBA | `nba` → `availability` or `nba-eff` | Separate possession and four-factor challengers from the baseline. Require a dated report for each team and a matching fit for the availability model. |
| WNBA | `wnba` → `wnba-pace` or `wnba-recovery` | Check regular season, Eastern dates, official boxes, prior team games and actual status evidence. |
| MLB | `mlb` → `mlb-experiment` or `mlb-grade` | Preserve V13, prior-day form, pitchers, park factors and extra-inning settlement. Treat historical props separately. |
| NHL | `nhl` → `availability` | Verify provider season, goalie evidence and full-game shootout treatment. A margin distribution alone gives no total. |
| MLS | `mls` → `contracts` | Require regulation scope and draw-aware pricing. Confirm side order. |

## Agent dispatch

The [handoff table](handoffs.json) links the [five proposed planning roles](../research/V3_EXECUTION_PLAN_20261211.json) and the [six council roles](../../research/council/README.md) to routes. These are suggested assignments. A blind reviewer may use only the coordinator-approved packet. Do not expose unrelated peer notes, outcomes, unapproved sources or prices through this guide.

| Investigation | First routes | What to return |
|---|---|---|
| Missing daily card | `watch`, `daily`, `incident` | Date, run, attempt, failed stage and scheduled versus emitted fixtures |
| Missing model input | `freshness`, `roster`, `news`, `recovery` | Identity, observation time, retrieval, coverage and hold reason |
| Winner, spread or total mismatch | `display`, `margins`, `totals`, `simulation` | Selected arm, orientation, saved distribution, exact line, push handling and display readback |
| Market disagreement | `quotes`, `contracts`, `accuracy`, `close` | Both prices, timestamps, baseline method, exact terms and independently verified close if present |
| End of night | `register`, `results`, `grade`, `evaluation` | Frozen ID, final identity, denominator, pending games, exclusions, paired scores and uncertainty |
| Release or default question | `defaults`, `capability`, `calibration`, `release` | Exact profile, evidence scope, outstanding gates and authority |

An agent should return the checkout SHA, route, sport, product, event ID, model version, cutoff and start, source and input hashes, observed state, output path, test results and any missing evidence. Use null for unknowns. An unresolved identity or stale input remains an explicit hold.

| State | Minimum evidence |
|---|---|
| Declared | Named source field, model definition or contract |
| Collected | Retained raw bytes and dated source receipt |
| Parsed | Validated schema, team, event, units and timestamp |
| Available | Eligible for the exact arm, cutoff and settlement |
| Active | Selected configuration and fitted transform contain the input |
| Used | Run-specific input and model hashes plus trace or reproducible readback proving numeric consumption |

## Maintenance

- [routes.json](routes.json) owns the curated task graph. Each route lists inputs, outputs, scope, guard, source paths, related tests, workflows and related routes. Associations are navigation aids. A related test may cover only part of a route.
- [fields.json](fields.json) is a generated index of named declarations, including predictors, raw inputs, information states, parameters, prices and provenance. Repeated names across scopes are intentional. Runtime-only, external and dynamically assembled fields still require inspection. No field is labeled used from static code alone.
- [reviews.json](reviews.json) records dated, unmerged work separately. For example, query `'#214'` to locate the prospective Form, Elo and prior-season experiment. Do not pool its overlapping cohorts.
- [feature_map.py](../../scripts/feature_map.py) reads literal declarations and specific syntax patterns without importing forecasting modules. Add new feature families to `groups()`, update the route and test associations, run `--refresh`, and review the generated diff. Keep a new workflow linked to at least one route.
- Run `python3 scripts/feature_map.py --check` and `python3 -m unittest discover -s tests -p 'test_feature_map.py'`. The [read-only PR check](../../.github/workflows/agent-feature-map.yml) also verifies navigation and exports two previews. It has no cron or publication step.

For the full operating contract, see [AGENTS.md](../../AGENTS.md), [model selection](../../data/model_selection/defaults_v1.json) and [the daily workflow](../../.github/workflows/daily-card.yml).
