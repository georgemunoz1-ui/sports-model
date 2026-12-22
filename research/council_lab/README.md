# Council research lab · 22 December 2026

A standalone experiment for georgemunoz1-ui/sports-model at e32efc3025fc8746eb54b7606515b3cdfd9de6d5. Standard library only. Tested with Python 3.12. No scheduler, registration, wagering, override or production route. The patch adds this directory under research/council_lab. It changes no existing file.

## Working agreement for agents

1. The coordinator writes the target, deadline, budget, measurable completion checks, allowed evidence and what would disprove success. Require the actual artifact and a repeatable check. Decompose the task into independently useful outputs. Count a late, silent or unverifiable result as unresolved.
2. Give builders separate contexts with only that brief and the evidence needed for their approach. Leave out other forecasts, market prices, popular answers, named maintainers, grades and the coordinator's preferred solution. One builder starts from raw inputs, another tests the old procedure's failure mode. A third searches for counterexamples, including where the original should win. A different prompt on the same inputs does not establish independence.
3. Each builder returns a method, inputs used, plausible failure case, executable test and result file. Record a content digest and a cutoff before comparison. Keep contradicting work. Drop fixed speaking order, veto by seniority, consensus requirements and repeated retries of the same failed path. Permit alternative algorithms, providers with equivalent evidence, and rejection of the premise.
4. For recovery, create Route objects. 'gives' names exactly one verified output. 'needs' lists only actual dependencies. Set costs in budget units. Supply an executor that enforces timeouts and a verifier that reads the artifact and checks its identity, coverage and correctness. Route errors consume budget. One missing product must not cancel unrelated work. A permission denial ends that access path. The solver cannot establish source rights or make an unchecked assertion true.
5. Send only the generated review.json to a fresh reviewer. Keep the key separate until a written decision is frozen. Prioritize accuracy and coverage alongside proper scores. Record disagreements, intervals, cost and unresolved failures. Unblind to check shared data and implementation lineage. A derivative model never earns an independent vote merely by carrying another label. An agreement rate over 90% triggers inspection. Preserve dissents. This run tested the packet generator after analysis, so it makes no claim of a blinded human decision.
6. For a prospective test, randomize tasks within task type and difficulty between current routing and a frozen challenger. Keep budgets, inputs and verifier identical. Count all assigned tasks. Primary outcome is fully verified completion by deadline. Also record false completions, time, cost, partial output, error class and repeat work. Estimate route reliability only from earlier traces, reserve future tasks for evaluation and cluster intervals by incident. Keep model testing separate. Never promote automatically.

## Algorithms

The planner maximizes a tuple in order of priority. First maximize probability of all required outputs, then expected count of verified goals, then minimize expected spend. For observed receipts D and possible outage environments z,

    w(z | D) ∝ prior(z) × product over attempts of P(receipt | route,z)
    q(route) = sum over z of w(z | D) × P(success | route,z)
    V(D) = max over stop and feasible routes of q V(success) + (1−q) V(failure)

RobustPair tests two policies under both environments, including how each changes routes after a failure. If the completion probabilities are (a,b) and (c,d), choose x in [0,1] maximizing min(c+x(a−c),d+x(b−d)). Try the two endpoints and the intersection. Draw once per task with the recorded RNG, then use that policy throughout. This optimizes a two-policy mixture. The floor depends on the stated environments. Outside those environments it has no guarantee. See test_replay.py for an asymmetric example.

The planner suits small graphs. Exact state search can grow as 3^routes. Split large tasks by independent product. Within an environment success events are assumed independent. Execution is serial per planner and the verifier is trusted. It never launches arbitrary commands. The example priors are illustrative. Fit these with real receipts before deployment.

The Switch calibrator updates its mixture weights with likelihood raised to 0.7 and reassigns 1/48 to a prior each decision. The score-only challenger, reference and probability pool are defined in PROTOCOL.md. Week updates and season shrinkage are in replay.py. Prices only enter the benchmark. Exact lines define thresholds at settlement. The reported binary probabilities are conditional on a decisive result. Reconstruct each row's win probability as p × (1−equal), loss probability as (1−p) × (1−equal). Switch reports conditional ML only. A threshold equality is a diagnostic category, not a verified book settlement.

## Reproduce

From the extracted evidence bundle run the following commands in its root. Use a new output directory each time.

    python3 -B -m unittest discover -s research/council_lab -v
    python3 -B research/council_lab/planner.py
    python3 -B research/council_lab/replay.py --archive inputs --out rerun
    python3 -B research/council_lab/arena.py rerun/results.json fresh-review

From the pinned repository use the same commands after applying the patch, omitting --archive inputs. The two CSV paths and SHA-256 hashes are pinned in replay.py. The archive alternative accepts only identical bytes. No network dependency. The CLI refuses reused output directories and writes an input receipt even on missing sources. Comparison uses the historical QB archive and proportional two-sided no-vig prices in pipelines/cards/nfl_historical_benchmark.py orientation. The archived NFL market was untimed. No valid CLV, confirmed quote execution, live model change or prospective grade can be inferred. See evidence/results.json for exact score deltas, per-season measurements, pairwise disagreement and input hashes in input-receipt.json.
