# December 11 card audit and V3 residual closures

**Research only — RED/HOLD, NO_PICK, action OFF, market overlay OFF, 0 units.** [Original run 48786704716](https://github.com/georgemunoz1-ui/sports-model/actions/runs/48786704716), head `9811172eef65716c0884dba39bd67feff47ad054`, failure. Source card `December-11-2026-Research-Card(1).json`, SHA-256 `796b82eb07947df7811c9ace4dd7e179a67f006f2c2a37b66f25bb63a3469890`. Owner-supplied synthesis checked against retained card, run metadata, CBB logs and downloaded [CBB artifact 16523042422](https://github.com/georgemunoz1-ui/sports-model/actions/runs/48786704716/artifacts/16523042422) (SHA-256 `34c8cdf92ee8a744c5e758c8c100877d62f5b23663f6ec57f5986964c447f259`). Independently checked all 63 CBB archive manifest entries and all 23 reconciliation source receipts; other ten artifact hashes and total 796 entries are **reported by the retained card**, not independently redownloaded in this review. No model rerun or regrade. 

| League | Census | Forecasts | Holds |
|---|---:|---:|---:|
| CBB |17|13|4|
| NHL |4|0|4|
| NBA |1|0|1|
| CFB |1|0|1|
| Total |23|13|10|

56.52% numerical, 43.48% held; zero canonical registrations. Health 1 failure/8 warnings, STALE_SNAPSHOT. CBB hosted verification PASS diagnostic-only: 1.3M paired score draws, 13 forecasts, 17 frozen rows, 5,747 heldout rows replayed, max probability-frequency gap 0.3699143 pp (CSU +1.5), max CDF gap 0.5143655 pp (UNCG/NC State total) below reported simultaneous 99% DKW CDF bound 0.6540800 pp. This is numerical verification, not predictive qualification. 70 contracts: 26 spread, 26 total, 18 moneyline. All 70 have RETRIEVAL_ONLY/observed null, including all 52 spread/total contracts. Four fixtures lack accepted ML prices: 401912236, 401927355, 401917566, 401925016; native Winner probabilities still present. No executable EV or CLV certification.

## P0 identity and other holds

Exact source pair: ESPN 401911710 / away 2634 Tennessee State / home 2710 Western Illinois / NCAA contest 6656257 / 2026-12-12 00:00 UTC / both D1 / direct non-neutral. Original raw source proves unmatched short name and SEO pairs. [PR #184](https://github.com/georgemunoz1-ui/sports-model/pull/184) adds exact aliases and identity-only replay with six negative controls, pending hosted evidence/review. It does not backfill a forecast or rewrite the 13/23 card. NHL four holds: stale availability and unenrolled fit; fallback refused. NBA one: outside regular-season scope/native preflight refusal (do not assert competition phase without source qualification). CFB Mercer/Montana State: FCS postseason week-one selected-arm refusal; cannot borrow an FBS opener model. WNBA endpoint failure remains even with independent zero-game census. Quote clock and canonical registry repairs remain P0.

## Structural diagnostics: head and distribution basis matter

| Product | Analytic law q90−q10 | Retained draw q90−q10 |
|---|---|---|
| CBB margin | 29 (1), 30 (10), 31 (2) | 29 (2), 30 (11) |
| CBB total | 42 (12), 43 (1) | 41 (2), 42 (9), 43 (2) |

Margin law SD 11.97–12.27; total law SD 16.66–16.75. Narrow variation is evidence of shift-like dispersion in this cohort, not proof that every conditional residual law would fail. Native point margins and law means are separate.

| Favorite | Market magnitude | Point margin | Law mean | Point minus market | Law minus market |
|---|---:|---:|---:|---:|---:|
| NC State |23.5|17.663|17.819|-5.837|-5.681|
| San Diego |18.5|13.146|13.355|-5.354|-5.145|
| Drake |17.5|13.703|13.928|-3.797|-3.572|
| Oregon State |13.5|11.654|11.916|-1.846|-1.584|
| San Diego State |14.5|13.069|13.301|-1.431|-1.199|
| UC Irvine |11.5|10.292|10.567|-1.208|-0.933|

Six double-digit lines all compress relative to retained market on both heads. Mean point gap −3.24545; mean law gap −3.01895. All six distribution ATS directions favor dogs. This is pregame diagnostic evidence, not observed ATS outcomes or a proven error against actual margins. Seven of 13 selected directions have law win >=60%; Purdue +2.5 point-vs-market gap 5.2547, Denver +1.5 3.8485, Wichita State point −10.860 vs away-favorite magnitude 6.5, Oregon State game point total 153.646 vs retained 165.5. No unsupported personnel attribution. Compare line signs in canonical home coordinates. No promotion from this selected slate.

## A–E policy closures (specification, not validated release)

The canonical [execution plan](V3_EXECUTION_PLAN_20261211.json) now records all numeric gates. [Architecture](V3_UNIFIED_ARCHITECTURE_20261211.md) explains the model mathematics. Gate code is a research-only evaluator, never a model default or action authority.

A: MKT-02 depends on accepted conditional scale/tail disposition and fresh verified exact contract. Bind native parent, scale and tail hashes, settlement, information set. Change invalidates MKT-02A/B and forces refit on disjoint calibration folds, not M5 re-use. Normal inverse formula is an explicitly no-push approximation; discrete laws require settlement-conditioned inversion.

B: per-cell practical effect and statistical evidence: challenger−control <= −0.0030 ATS/total class-sum Brier or <= −0.0020 binary Winner Brier, 95% slate-cluster CI upper <0, log-loss delta <0, nondegraded calibration, common events and prespecified multiplicity. N=400–600 is not a power guarantee.

C: prespecified NBA/CBB/NHL early and mid/late phases, illustrative Jan 15 boundary, at least 30% of unique events in each. Single-phase conditional shadow only. NFL multi-season rolling with temporal phase verification; other league phases prespecified before scoring.

D: E02 >=200 unique OOT paired events, abs mean error <=1.5 points and both MAE/RMSE strictly lower (conservative reading); missing evidence BLOCKED, actual failure STATUS_LOCATION_REBUILD_REQUIRED per cell. E03 depends on E01/E02 and OOT corrected residuals. If CRPS/Z-NLL pass and coverage outside 75–85%, advance to E04 with E03 scale frozen. 75–76% and 84–85% are review bands, not automatic success. E04 76–84% inclusive, CRPS and alpha=.20 interval score deltas <=+.005, relevant class-sum Brier delta <+.002. Failed E04 aborts E03/E04 and retains accepted E02 research control, escalates context/personnel; no production default changes.

E: zero observed critical errors in >=300, no false clearance, wrong ID/team, leakage. Minor <=1 and observed rate <=1/300; ALSO independently require one-sided exact 95% upper error rate <=1%. The original rule-of-three statement is incorrect for 1/300: zero/300 upper 0.9936%; one/300 upper 1.5715%; one error requires >=473 independent observations to reach <=1%. Dependence calls for group-aware uncertainty, not optimistic independence. Compare deterministic vs hybrid router with identical calibrated downstream, matched held-out slates, paired participation Brier and minutes MAE improvement, no A degradation, zero false clear C; C holds remain explicit instead of imputing predictions. Minor span offsets tolerated only with audit; genuine critical mismatch always refuses.

## M2a kickoff and existing research evidence

PR #183 merged at `baee65e6b6db124325ed141139150a3b87bef2ca` after successful durability, integrity and consolidation jobs. NBA old conditional-scale code AND fitted artifacts already exist in `data/research/distribution_replay_20261007/nba/`. Both empirical/conditional scale historical banks use last result Apr 16 2024 and 1,230 observations. Retained evaluation on 1,230 games, 26 blocks: margin conditional vs empirical CRPS +0.00451198, Brier +0.00027057; total CRPS +0.00098584, Brier −0.00000032683, all quoted 95% intervals include zero; earlier reconstructed, not untouched or qualifying. Do not activate these old fits. Reuse earlier-only fit interface, not stale bank. CBB existing #169/#174/#175/#180 and V3-C sealed identities remain distinct. No data or approval inferred from documentation.

M2a staged as read-only source-readiness preflight: inventory parent/bank/conditional fits and exact retained CBB evidence, specify fresh OOT manifests; no admitted current-regime exact parent-bound OOT training population established by this inspection. Require unique event IDs, earlier-only parent predictions, source/result clocks, no holdout exposure, exact hashes and exclusions, split identity, fitted bias and n_eff. Separate current source reconstruction from authentic historical as-of inputs. Only then hosted E01 refresh and E02 A/B/C/D (CBB possession/nonlinear arms) can fit on train/calibrate and score untouched confirmation. E03+ blocked per cell until E02 accepted. Existing study/holdout access and no production authority unchanged. P0 source clock/registry work remains independently unresolved.
