# Council sources v2

## Trust boundary

Use an independent, read-only export prepared by a trusted adapter. The coordinator supplies the SHA-256 of the exact authority.json bytes separately. Pin the export outside the reviewer workspace before the review. This protects against a bad packet and later changes to the export. A person able to replace the adapter and its independent pin can supply false data. Local hashes alone do not prove who produced a file or when a provider published it.

The shared verifier consumes normalized files. Adapters must verify their original raw schedule, provider receipts, native registry, code and any historical workflow run against independent records before exporting. Preserve those separately. The local verifier checks the export's revision and workflow receipt. It does not independently contact GitHub, query a sportsbook or infer missing information.

## Files

Use JSON with unique keys and finite numeric values. All times are UTC with an explicit zero offset. All names and IDs are nonempty strings. All digests are lowercase SHA-256 of the whole file, including headers and final newline where present. Paths are relative, with no traversal or symlinks. No source is executed.

- **authority.json** has schema `council.sources.v2` and a files object mapping each required path to its digest. The map excludes authority.json itself.
- **revision** contains the 40-character Git revision of the engine. Retain the deployment revision separately if different.
- **schedule.json** is a list of fixtures. Each requires event_id (league prefix and colon), home, away, home_id, away_id, neutral (boolean), start_utc, status and competition (verified contract scope). Use an independently verified schedule and eligibility crosswalk. Keep the original status and start. Only STATUS_SCHEDULED with a future start can be selected.
- **workflow.json** has revision, observed_utc, slate (Pacific date), schedule_sha256, defaults_sha256 and events. Each event ID maps to group, issues (list of strings) and arms (list of bindings). Keep an unavailable event with no arms and a specific issue. Event IDs must match the schedule exactly.
- Each **binding** contains model, forecast (relative path), proof (hash of the normalized analytical artifact), draws and draws_sha256. The last two are null for analytical-only sources. Never omit a retained stream to avoid verification. Keep one file per event and arm.
- Each **forecast file** contains fixture (full matching schedule object), model, scope, products, issued, cutoff, market_input and action_authority (both false), analytical (object) and stream. Use a null stream for analytical-only evidence. Otherwise provide format, count and sha256. Source summaries may only use fields declared in products. An empty analytical object means the approved metrics come entirely from the retained stream.
- **Standard draws** are non-pickled, integer NPY arrays up to 32 bits per value. Binary uses shape (n,) with 1 for home and 0 for away. Scores use shape (n, 2) with home first. The format labels are `binary` and `scores`. An unresolved final tie blocks a two-way score stream. MLS preserves draws at regulation plus stoppage time. A diagnostic using a different target belongs in a separate arm or outside this format.

The controller derives every role from the pinned defaults and narrow local contract. File defaults_v1.json has digest `8bbfb63ee0f8eeb99fc728fb25db3f1d9959c863ccb4f517abde058e3424b3eb`, checked against engine commit `4b6422951165834aa2216a332fc5a4849222ca20` and the recorded main snapshot `f21b2342c47d5b191f009cc3b78a576654d216a5`. A new policy requires review of its evidence and replacement of the independent pin. The tests provide executable fixtures in test_council.py.

| Track | Maximum descriptive control scope |
|---|---|
| NFL | Selected QB, regular-season winner conditional on a decisive result. Separate margin and combined streams cannot supply its total. |
| WNBA | Registered regular-season winner, margin and total profiles independently. |
| MLB | Full game winner with the registered tie proxy. |
| FBS | Winner only. Distinct FBS versus FBS week one and week two or later profiles. |
| CBB | Existing men's Division I native research contract only, winner, margin and total. No grading or registration authority. |
| NBA, NHL, MLS | Approved references only. Their cases must have no selectable control. |
| FCS | Hold with no eligible control. The FBS profile cannot be reused. |

## Adapter requirements

Keep the schedule as a list. Convert vendor team names into `home` and `away` and preserve their independent string IDs. Require a real boolean `neutral` from the schedule provider. If a summary omits this field, recover it from the verified original feed or withhold the fixture. Join each workflow event by its league-prefixed ID regardless of order. Every analytical source must carry the exact fixture object. Record the original UTC cutoff, issuance, observation and start. Post-start or unscheduled cases cannot be selected.

The only policy inputs are the verifier's fixed ceilings and the independently pinned registry. A packet cannot declare a new product, change a role or provide a research allowlist. Never hide a held fixture. If required evidence is unavailable, use an empty arms list and explicit issues, with no case options.

### NFL

The selected QB control must supply analytical `ph` for the regular-season non-tie winner. Any retained binary stream is checked independently. Never replace the analytical value with the sampled rate, a spread calculation or a different arm.

### CBB

For the native men's Division I control the trusted adapter must verify the original stage, manifests, NCAA reconciliation and producer before exporting. Use the product ceiling in the table for descriptive research only. Keep the native `CBB:` numeric ID and scheduled status. A differing NCAA start needs reconciliation before admission. Analytical winner probability is required for winner cases.

The `scores` stream has the standard count and whole NPY digest plus `producer_revision` (pinned to `7efcddbba8d7b5fcc410cb6c4120be1fce44c522`), `settlement` (`FULL_GAME_INCLUDING_OVERTIME`), `ncaa_start_utc` and `packed_pair_sha256`. Stack the retained home and away arrays as 100,000 rows of two little-endian int32 values. Verify the C-order payload hash against the original simulation receipt. Only declared products are exposed. The verifier checks the normalized binding. It cannot authenticate the upstream provider or grant canonical admission.

### NBA

Use the original NPZ as the draws file for `nba.window.reference.v1`. This arm is always diagnostic with empty case options. Preserve all event issues in both workflow and stream. Declare all three products and the exact analytical `ph`, `margin` and `total`. The stream has these fields.

| Field | Required value |
|---|---|
| format | `nba_window_npz` |
| sha256 | SHA-256 of the original NPZ, also in `draws_sha256` and the independent inventory |
| support_count, count | 180 and 100000 |
| support_hash, draw_hash | SHA-256 of the C-order array payloads for `pairs.npy` and `draws.npy` respectively |
| seed | Integer from the first 16 hex digits of SHA-256 of the model ID, unprefixed event ID and support hash concatenated in order |
| issues | Original issue list, including availability holds |

Require exactly those two members as C-contiguous, home-first little-endian int32 score pairs. Keep duplicate support rows. Derive headline estimates and M90/T90 bounds from support, using the first attained scores at the 5th and 95th percentiles. Count wins, means and frequencies separately from retained draws. Each sampled score pair must occur in support. The seed check binds identity without regenerating a random stream. The adapter must independently authenticate the archive, seed and member digests before export.

## Numeric and review contracts

Winner uses ph. MLS uses p_home_draw_away in that order. Margin is home minus away. Total is the sum. The analytical estimate and the empirical frequency are stored separately. Rebuild counts and score means from the array. For the same declared target, the consistency check uses a two-sided Bernoulli Hoeffding bound with alpha 0.000001, or six estimated standard errors for score means, with 1e-12 arithmetic slack. An analytical probability of zero or one requires exact simulation support within that slack. These are engineering checks for gross disagreement in independent draws. They do not certify calibration. The copied packet must match canonical source-derived values exactly, with no rounding or Monte Carlo allowance.

Brier scores, coverage, market claims and outcomes have no fields in this pregame contract. They belong in a separate authorized evaluation. No pregame entry can use them as a decision variable. Unknown numerical fields fail closed. Reviewer narratives remain qualitative. No program can certify reviewer independence merely by matching six JSON files.

## Optional consumption evidence

An arm binding may also contain both `trace` (relative path) and `trace_sha256`. Pin this file in the external authority alongside the forecast. The verifier consumes it once. Missing evidence yields no citation. Malformed, changed, duplicated or unbound evidence aborts verification. Only the independent adapter can provide traces. Do not derive them from declared columns, a reviewer statement, a re-fit or a retrospective reconstruction.

- NFL QB non-tie winner uses the original integrated forecast JSON. Use the native game ID after `NFL:` and the native team abbreviations as home_id and away_id. Match the event, start, cutoff, selected arm and analytical probability. The capability reporter hash, value hash, model lineage and winner contribution must agree. Fresh sourced nonzero terms can be cited. Other statuses remain diagnostic.
- WNBA FF7, FBS Elo form and MLB V13 use a normalized trace with schema `council.consumption.v1`. Include revision, map_sha256 (exact fields.json), event_id, model, forecast_sha256 (binding proof), state_sha256, cutoff and rows. Each row contains group, name, product, observed, retrieved, source_sha256, value, value_sha256 (canonical JSON number), status (observed or derived), active (true) and term (finite numerical contribution in that head). Require a real pre-cutoff observation and original contribution record for each row. Zero values are permitted. A zero term receives no citation. Unsupported arms cannot supply traces.
- The independent exporter must validate underlying state and source hashes, retrieval times, freshness and contribution semantics against the original records. The verifier checks binding and consistency, not the authenticity of a dishonest exporter. A declaration, a news item or a benchmark never suffices. No inference or automatic export is enabled by this contract.

See the [scoped runtime audit](../../docs/feature-map/EVIDENCE.md).
