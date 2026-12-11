# December 10, 2026 structural forecast audit — corrected successor specification

**Date:** December 11 UTC. **Authority:** research-only; RED/HOLD, NO_PICK, ACTION_OFF, overlay OFF, zero official units. No new fit, inference, simulation, registration or settlement is performed by this document.

## Evidence identity and limitations

Source: owner-supplied `December-10-End-of-Night-Review-v2.json`, schema `sports.research.end_of_night.v2`, exact reviewed file SHA-256 `17acfc10a0bf49f85554178967cf30ed8faf95168dcda28a37f2aea5e93edafd`; original card SHA-256 `3254117537d06356db724b22eb53c8d31a37b0a68e73938d30a48e939ddc46f8`; 143 verified manifest entries reported by v2. This derived summary does not upload or replace the original evidence archive. Its results use dated team-pair browser observations, not canonical result binding. All fixture outcomes final, 44 total, 28 numerical, 16 holds (NHL 11 missing confirmed goalie pairs; CBB four outside verified D1 pair; NBA one Houston report missing). NFL total separately held. 0/44 exact registry matches for this slate, not zero global registrations (v2 registry total 79, NFL product registry total 5). Daily run [48724075464](https://github.com/georgemunoz1-ui/sports-model/actions/runs/48724075464) failed health with 1 fail/8 warn; observer [48725991935](https://github.com/georgemunoz1-ui/sports-model/actions/runs/48725991935) failed; grader [48731209754](https://github.com/georgemunoz1-ui/sports-model/actions/runs/48731209754) succeeded but v2 reports no new grades. All 55 spread/total quotes unverified; no actionable EV/CLV claims.

## Baseline metrics

| Product / metric | NBA (12) | CBB (15) | NFL (1) | All |
|---|---:|---:|---:|---:|
| Winner W–L | 5–7 | 11–4 | 1–0 | 17–11 |
| Winner Brier | .320334 | .167348 | .137451 | .231846 |
| Winner log loss | .854593 | .491955 | .463216 | .646345 |
| Spread W–L | 5–7 | 8–7 | 1–0 | 14–14 |
| Spread class-sum Brier | .538444 | .517826 | .383700 | .521872 |
| Spread log loss | .734628 | .713233 | .576266 | .717510 |
| Total W–L | 6–6 | 9–6 | held | 15–12 |
| Total class-sum Brier | .500233 | .458584 | — | .477095 |
| Total log loss | .693782 | .653822 | — | .671582 |
| Point margin MAE / RMSE | 16.85 / 21.15 | 10.19 / 13.10 | — | — |
| Point total MAE / RMSE | 12.26 / 15.40 | 9.87 / 12.86 | — | — |

Winner binary Brier skill vs neutral .25: NBA −28.13%, CBB +33.06%. W/P/L class-sum skill vs neutral .50 assigning no push on this decisive sample: NBA ATS −7.69%, CBB ATS −3.57%, NBA total −0.05%, CBB total +8.28%. This baseline is not a general push-capable benchmark. Use legal-state, prespecified references where pushes occur.

### Finding 1: shift-only residual laws and fixed width

| Product | q90−q10 frequencies | 80% law coverage |
|---|---|---|
| NBA total | 46 (12/12) | 11/12 |
| NBA margin | 36 (9), 37 (3) | 8/12 |
| CBB total | 42 (14), 43 (1) | 13/15 |
| CBB margin | 29 (2), 30 (12), 31 (1) | 11/15 |

Combined margin law coverage 20/28 = 71.4%; empirical draws 19/27 = 70.4% (one NFL law without draws); total law/draw coverage 24/27 = 88.9%. Illustrative independent Wilson intervals respectively ~52.9–84.7%, 51.5–84.1%, 71.9–96.1%; dependence can widen uncertainty. Constant widths are an architectural constraint, not proof of conditional miscalibration.

Code evidence: [discrete_research.py](https://github.com/georgemunoz1-ui/sports-model/blob/54b6c32356e26b56e96fe68fa9187eeb7749ea97/models/common/discrete_research.py#L249-L369) already implements earlier-only parent-bound `conditional_scale`, ridge regression, market-role enforcement and default scale=1. At inspected main `bb6453fc5ce728a9f82d769ebb076a37276829e7`, same blob `4fafd460886050f128707ba9a75cd33e31b0b0d4`; [NBA total fit](https://github.com/georgemunoz1-ui/sports-model/blob/bb6453fc5ce728a9f82d769ebb076a37276829e7/data/research/distribution_replay_20261007/nba/total_empirical.json) same blob `723f5b3cd163e59bfd77e19405494185ac26a727`, method empirical, scaling null, 1,230 rows, status FITTED_RESEARCH_NOT_VALIDATED, last result April 16 2024, fit cutoff Oct 22 2024, created Oct 7 2026. Last result date 968 days before Dec 10. Refresh and test; age alone does not prove a predictive degradation. CBB law has its own parent and adapter; do not borrow NBA residuals.

### Finding 2: NBA location and head alignment

Fixed parent minus law mean +1.864280 (historical mean residual −1.864280, constant); point minus parent mean −0.707604 (range −1.175745 to −0.399345); point minus law mean +1.156676 (range +0.688535 to +1.464935), not constant. Forecast-minus-actual point total bias −1.164509, MAE 12.264672, RMSE 15.399639; law mean bias −2.321185, MAE 12.446080, RMSE 15.510948. Historical nonzero residual mean may be legitimate bias correction; do not force zero mean without testing location. Compare frozen, recentered, refreshed bias-corrected, conditional location/scale arms. Joint-score v2 historical Winner Brier worsened +.003833 on 2,458 events; preserve result. Independent heads need named lineage; shared-law products require exact consistency. Different means alone do not imply mathematically inconsistent win probabilities.

### Finding 3: NBA model-market disagreement and tail misses

Home-minus-away coordinates; market margin proxy is negative of home handicap (unverified quote time).

| Matchup | Market | Point | Law | Actual | ATS grade |
|---|---:|---:|---:|---:|---|
| DET–PHI | 4.5 | −1.263 | −.426 | −17 | W |
| CHI–ORL | 7.5 | 6.530 | 6.686 | −5 | W |
| IND–WAS | −5 | −4.645 | −4.506 | 1 | L |
| NYK–CHA | −4.5 | −1.676 | −1.618 | −11 | L |
| CLE–MIA | 1.5 | 4.266 | 4.671 | 50 | W |
| NOP–BKN | 1.5 | 2.562 | 2.309 | 5 | W |
| TOR–MIL | −6.5 | −4.686 | −4.468 | −11 | L |
| POR–DAL | 1.5 | −3.420 | −2.803 | 34 | L |
| OKC–PHX | −3.5 | 1.296 | 1.720 | −19 | L |
| DEN–GSW | −1.5 | −.049 | .078 | 25 | W |
| UTA–LAL | 6.5 | 6.362 | 6.946 | −1 | L |
| MIN–SAC | −9.5 | −12.363 | −12.089 | 3 | L |

Law mean–market absolute gap >=2: 2–5 ATS, 59.95% mean issued win probability, Brier .58369; <2: 3–2, 51.71%, .47510. One-slate exploratory split; no causal inference or hard divergence cap. Point margin residual mean −5.09; excluding three extreme negative errors post hoc reverses remaining mean to +5.24, not a sanctioned trimmed metric.

**PATCH-03:** Native Winner head and point margin each reverse three spread favorites (DET, POR, OKC; associated frozen ATS 1–2). Law-mean reversals four (adds DEN–GSW; associated ATS 2–2). These are frozen ATS grades, not regenerated selections from each head. Exact Denver point margin is −0.0491459, correcting the earlier illustrative −0.776; law mean +0.0784084. Zero/tie orientations require explicit policy.

### Finding 4: CBB favorite-margin compression

| Favorite | Market margin | Law mean | Actual favorite margin |
|---|---:|---:|---:|
| Fordham | 13.5 | 13.30 | 17 |
| Virginia Tech | 33.5 | 25.18 | 32 |
| Illinois State | 14.5 | 11.09 | 24 |
| McNeese | 11.5 | 13.33 | 15 |
| St Thomas | 10.5 | 11.43 | 7 |
| Rice | 11.5 | 13.31 | 29 |
| California | 19.5 | 16.90 | 15 |

Seven double-digit lines >=10.5: mean law-minus-market −1.42, law-minus-actual −4.92. Four favored the dog, three the favorite; not universal compression. McNeese and Rice near-identical means and [-2,28] margins; actual 15/29. Correct conditional location first; narrowing dispersion can increase confidence in the wrong side.

| Product | <60%: mean / W-n | >=60%: mean / W-n |
|---|---|---|
| NBA Winner | 53.85% / 3-5 | 67.70% / 2-7 |
| NBA ATS | 54.34% / 4-9 | 63.02% / 1-3 |
| CBB Winner | 55.50% / 3-5 | 85.87% / 8-10 |
| CBB ATS | 55.28% / 5-8 | 67.39% / 3-7 |

Here W-n means wins out of n, not a win-loss record. Descriptive, selected confidence strata; cannot justify reversing picks or tuning to this slate.

### Finding 5: uncertainty and stale evidence

NBA availability fit unenrolled in preview, NHL 11 full holds, NFL total held stale report. Missing verified mandatory inputs require HOLD. Fit participation and rotations separately, with earlier-only calibration; extract evidence rather than invent probabilities. Parameter uncertainty, game noise and scenario variation are different; do not double count. Preserve older negative and inconclusive experiments. At 100k independent Bernoulli draws maximum sampling SE .158 percentage points (150k: .129); precision is not predictive accuracy and cannot establish the cause of errors.

### Finding 6: quote clocks and pipeline scope

0/55 verified quote times across 28 spread and 27 total grades. Separate frozen quote diagnostic from contemporaneous same-contract benchmark and close. No claim all forecasts leaked information. Canonical Dec 10 matches zero; historic successful registrations elsewhere remain intact. Per-product and league-specific dependencies need current source inspection, not copied October PR status.

**PATCH-02:** IND −5 W/P/L = .4883549106001606/.029011289832959336/.48263379956687985. Decisive P(W)=50.2946%; fair American −101.1854; illustrative −110 EV −3.8675%, SD $94.06 per $100 (unverified offered price). This is a permitted maximum-winning-settlement direction, not a zero-push or automatic financial selection. Preserve forecast direction; price failure -> PASS. 

**PATCH-01:** scenario arithmetic is corrected in the [unified architecture](V3_UNIFIED_ARCHITECTURE_20261211.md) (149.21 points², SD 12.22). No original ledger, card or grade altered.
