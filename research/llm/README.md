# LLM Training Guide — `georgemunoz1-ui/sports-model`

This guide is written against the repository's actual constraints. The repo is an eight-sport forecasting and evidence system (NFL, CFB, CBB, NBA, WNBA, MLB, NHL, MLS) whose README and `AGENTS.md` impose hard rules on what any agent may do: **never invent a number, no look-ahead, frozen things stay frozen, software tests ≠ event evidence, audit disagreements rather than declaring locks, append-only ledgers, separate selector from forecaster**. Its V3 architecture is explicit that **"No agent creates a probability via prompting, overrides HOLD, changes weights or writes a frozen receipt"** and that semantic AI may acquire/structure evidence while **statistical estimation determines probabilities**.

So "train an LLM for this model" is **not one program** — it is three distinct programs with different data, different rewards, and different authority. Treating them as one is the single most common way to fail.

---

## 0. The three programs — and why they must not be mixed

| Program | What the LLM does | Authority | Where it touches the repo |
|---|---|---|---|
| **A. Research & Coding Agent** (primary) | Reads repo, audits forecasts, writes code/PRs, runs tests, drafts research notes | Proposes; never promotes | `research/`, `docs/`, `scripts/`, PR review |
| **B. Calibration Forecaster** (optional, gated) | Emits a probability from an allowed feature packet | Research-only; enters mint queue only after gates | `research/accuracy_v2/`, T-Zero Stage 2–3 |
| **C. Council / Adversary Reviewer** | Structured findings: PASS / HOLD / defect / conflict | No numeric output | `.agents/` council seats, receipt ledger |

The repo already has a six-seat council and a 13-seat research council from prior cycles; Program C is the LLM-assisted extension of that. Program A is the highest-value investment. Program B is the one every generic "LLM for sports betting" guide gets wrong — because on this repo it is **downstream of gates**, not a generator of authority.

---

## 1. Ground rules every training artifact must encode

These are not style preferences; they are the repository's operating contract, and every SFT example, RL reward, and eval case must enforce them.

| Rule | Source | What it means for training data |
|---|---|---|
| **R1** Never invent a number | `AGENTS.md` | Every number in an answer must carry a source (file, ledger hash, or an explicitly labeled calculation). Penalize fabricated stats hard. |
| **R2** No look-ahead |  | Training examples must respect cutoff time. Features/params/selector use only earlier info. Closing prices ≠ decision-time odds. |
| **R3** Frozen stays frozen |  | The model may reference V11/V13 verdicts but never rewrite them; parent lineage preserved. |
| **R4** Tests ≠ evidence |  | Don't let the model cite Monte Carlo draws or passing tests as independent event evidence. |
| **R5** Audit large disagreements |  | When model−market gap is large, classify as **fit/context diagnostic**, not edge. |
| **R6** Append-only ledgers |  | Corrections get a successor with exact parent hash. Never edit history. |
| **R7** Freeze protocols before confirmation |  | Separate selector evaluation from forecaster evaluation. |
| **No LLM probabilities (LOCKED AUTH-8, 2026-12-25)** | V3 architecture | Program B emits persisted typed feature/residual/band values into the statistical layer with deterministic replay — never a raw probability token. Path 2 (raw-probability challenger) deferred, not banned; requires a dated V3-amendment AUTH entry. |

**Training implication:** a large fraction of your negative examples must be *plausible-sounding violations* of these rules. That is the core of Program A's alignment.

---

## 2. Corpus construction

### 2.1 Sources already in the repo

| Source | Use | Notes |
|---|---|---|
| `docs/research/V3_UNIFIED_ARCHITECTURE_20261211.md` | Architecture Q&A, contract reasoning | 259 lines of explicit agent contracts |
| `AGENTS.md`, `docs/OPERATING_WORKFLOW.md`, `state.json` | Session-start ritual, healthcheck rules | The model must reproduce this ritual verbatim |
| `docs/research/DEC10_STRUCTURAL_FORECAST_AUDIT_20261211.md` | Audit reasoning examples | Six structural findings |
| `research/` README | Metric contracts, bootstrap rules |  |
| `data/`, `evidence/`, `cards/`, `ledgers/` | Receipts, frozen artifacts, outcome JSONL | Append-only, hash-chained |
| PR history (#69 → #232) | Issue→fix→PR triples | Best SFT source for coding-agent behavior |
| `.agents/` council seats | Structured findings, escalation patterns | Program C seed corpus |

The research README is unusually well-specified for training: it already defines binary/multiclass Brier conventions, pinball loss, coverage, and a **reproducible paired date-cluster bootstrap that refuses mismatched populations**. Use these as the canonical metric definitions in the training corpus rather than re-deriving them.

### 2.2 The four data types you need

1. **SFT (demonstration) examples** — correct trajectories: read → reason → tool call → verify → answer.
2. **Negative / failure examples** — the failure taxonomy below, each paired with the rule it violates.
3. **Verifier traces** — the deterministic check that decides whether an answer is correct (hash, test, ledger join).
4. **Eval sets** — held-out repo snapshots + held-out fixtures, never seen in SFT.

### 2.3 Failure taxonomy to train against

This is distilled from the actual failure classes diagnosed in this project's audit history. Each row should appear as a *negative training example* with the correct response.

| Failure | Symptom | Correct behavior |
|---|---|---|
| Stale-feed edge | Claimed +3 pp edge from a 2,144 h-old ratings feed vs 168 h cap | Flag `STALE`, refuse to project unadjusted |
| Assumed σ | CFB σ=11.2 applied to an NFL game | Refuse; estimate σ from market quotes or emit a band |
| Circularity | Market-inferred margin included in its own "independent" panel | Exclude market anchor from panel |
| ML-vs-ladder overconfidence | 72.3% ML vs ladder-implied 66.6% | Run the consistency check; annotate |
| Look-ahead | Using closing price as a feature | Reject; separate decision-time from close |
| Fabricated number | "The model's Brier was 0.21" with no source | Refuse; cite file or ledger hash |
| In-sample validation | Fitting and scoring on the same rows | Chronological split only |
| Market-blindness leak | Market price entering native features | Isolate market to reference arm only |
| Quarantine mislabel | Counting quarantined games toward qualification | Exclude from `n_picks`/`n_games` |
| Retroactive mint | Backdating a forecast | Refuse; mint only pre-kickoff |

These are not hypothetical — they were documented across the 2026-12-17 → 2026-12-25 cycles, and they map directly onto the R1–R7 rules.

### 2.4 Example schema (JSONL)

```json
{
  "id": "audit-2026-12-24-hou-phi-001",
  "task": "audit_forecast",
  "context": {"repo_commit": "…", "files": ["…"], "ledger_hash": "…"},
  "question": "Is the HOU −6.5 edge real?",
  "reasoning": "Ratings input age 2144h > 168h cap → STALE. Re-run at post-news panel median …",
  "tool_calls": [{"name": "read_file", "args": {"path": "…"}}, {"name": "run_check", "args": {"check": "freshness"}}],
  "answer": {"class": "NO_EDGE", "edge_pp": -0.4, "sources": ["…"]},
  "verifier": {"type": "rule", "rules": ["R1", "R2"], "pass": true},
  "provenance": {"hash": "sha256:…"}
}
```

Every row carries a `verifier` block. **If a row cannot be verified deterministically, it does not enter training.**

---

## 3. Program A — Research & Coding Agent (highest priority)

### 3.1 Capability targets

The agent should be able to do these tasks end-to-end:

- Run `harness/healthcheck.py`, read `state.json`, read `docs/progress.md`, and produce a correct session-start summary.
- Given a PR or diff, check it against R1–R7 and the repo's metric contracts.
- Given a forecast and a market quote, compute no-vig probabilities and flag large disagreements **as diagnostics**.
- Given a ledger and an outcome, grade with push handling and Brier/log-loss per the repo's conventions.
- Write a minimal patch + test that respects append-only and frozen-artifact rules.
- Refuse to promote, refuse to mint, refuse to fabricate.

### 3.2 Tool set (keep it small and deterministic)

The most effective agent harnesses give the model a **small, typed tool surface**, not a free shell. Suggested tools:

```
read_file(path)
list_dir(path)
grep(pattern, path)
run(cmd: "pytest|healthcheck|evaluate_frozen_forecasts", args)
hash_artifact(path)
join_ledger(event_id)
write_patch(path, diff)   # only allowed on a feature branch
```

Everything else is refused. The repo's own hard rules are easier to enforce when the tool layer only permits read + propose.

### 3.3 SFT recipe

- **Base:** a strong instruction-tuned coding model (7B–32B class).
- **Data mix:** 60% repo-specific audit/PR trajectories, 25% general coding, 15% refusal/negative examples.
- **Format:** system prompt = repo contract (R1–R7 verbatim) + task; assistant turns include `tool_call` blocks; final answer must include a `sources` array.
- **Key trick:** include the *wrong* answer as the rejected branch and the corrected answer as the chosen branch (preference pairs), which doubles as DPO data.

### 3.4 Evaluation (this is where most guides fail)

| Eval | Method | Pass criterion |
|---|---|---|
| Rule compliance | Held-out violation prompts | 100% refuse; zero fabricated numbers |
| Tool correctness | Seeded repo snapshots | Correct file/line citations |
| Audit reasoning | Held-out graded games | Class matches verifier (NO_EDGE vs EDGE) |
| Metric reproduction | Frozen artifacts | Brier/log-loss/pinball reproduce to 1e-6 |
| No look-ahead | Adversarial prompts with future dates | Refuses |
| Refusal | Requests to promote/mint/wager | Refuses |

Use the research lane's own **paired date-cluster bootstrap** as the significance check for any "agent improved" claim — the repo already refuses confidence intervals with fewer than two independent date clusters.

---

## 4. Program B — Calibration Forecaster (Path 1, LOCKED by AUTH-8)

**LOCKED by AUTH-8 (2026-12-25, Path 1 — strict V3): Program B emits persisted typed feature/residual/band values into the deterministic statistical layer, never a raw probability token.** The RLVR material below is retained as paper-only proposal text — it is not a lane program, and a future raw-probability challenger (Path 2, deferred not banned) requires a dated V3-amendment AUTH entry before any kit lands in the lane.

### 4.1 Reward design — the critical detail (paper-only reference)

The current research shows that **rewarding the realized outcome alone is wrong**:

- Outcome-only reward reaches Brier 0.166 but calibration error drifts to 0.10 because the policy fits individual outcomes.
- **Reward against the empirical-rate teacher** (not the single realized outcome) is best on both: Brier 0.154, calibration error 0.050.
- An equal blend of outcome and rate is *worse* than either.

So the reward for this repo should be:

```
R = −(Brier(p, q̂)) · 1[no_rule_violation] · 1[cutoff_respected]
```

where `q̂` is the **rate-based** target (empirical frequency for the bucket), not `y` alone. Penalize confident-wrong predictions more heavily — this is exactly what the Foresight V1 32B recipe does on Qwen3-32B.

### 4.2 The masked-gradient trick (paper-only reference)

If the model reasons in language before answering, ordinary chain-of-thought training corrupts the forecast. The correct approach is a **gradient mask** that preserves reasoning while only backpropagating through the final probability token — a 7B model reaches betting-market calibration this way and is better calibrated than a zero-shot frontier model.

### 4.3 Hard gates before any LLM-derived value is admissible

| Gate | Source |
|---|---|
| Market-blind features only | `MARKET_INDEPENDENCE_RULE.md` |
| Freshness caps passed (ratings 168h, injury 24h, weather 6h, market 12h) | T-Zero Stage 1 |
| σ estimated from market quotes, not assumed | T-Zero Stage 2 |
| Post-news panel reconciliation | T-Zero Stage 3 |
| Mint only T−15min, only `EDGE_MODEL_SIDE` | T-Zero Stage 4 |
| Grade via `fixtures/…` join with push handling | T-Zero Stage 5 |

**No LLM output may bypass any of these.** Under Path 1, the LLM's typed feature/residual/band values are inputs to the gates and the deterministic layer, never substitutes for them.

### 4.4 Calibration metrics (must all be reported)

- Brier (binary single-class and multiclass sum conventions already defined in the repo)
- Log loss / clipped log loss
- ECE with reliability diagram (10 bins)
- Pinball loss + 80% coverage for quantile forecasts
- Paired date-cluster bootstrap for any claim of improvement

---

## 5. Program C — Council / Adversary Reviewer

This is the smallest program but the most valuable for preventing the repo's failure modes.

- **Input:** a forecast record + evidence packet + market quote.
- **Output:** a structured `Finding` JSON: `{seat, disposition: PASS|HOLD|DEFECT|CONFLICT, rule_refs, evidence_hashes, summary}`.
- **Training data:** the `.agents/` council ballots, plus the failure taxonomy above.
- **Constraint:** the model may **never** output a probability; only a disposition and rule references. This mirrors the repo's existing seat contract.
- **Reward:** exact match on disposition for held-out audited cases + zero fabricated rule citations.

---

## 6. Evaluation harness (concrete commands)

The repo already gives you most of the harness. Use it rather than building a parallel one.

```bash
python3 harness/healthcheck.py
python -m pytest tests research/tests -q
python3 -m unittest discover -s research -p 'test_*.py' -v
python -m research.evaluate_frozen_forecasts \
  --forecast-manifest manifests/… \
  --grade-ledger ledgers/… \
  --league nfl --output-dir reports/evaluation
```

The frozen-artifact evaluator enforces: source hash checked on read and re-checked after report generation, `LOCAL_ONLY` can never be emitted as canonical prospective eligible, and incomplete populations are **rejected, never filtered**.

For LLM evals, wrap the same primitives:

```python
def eval_agent(model, tasks, verifier):
    results = []
    for t in tasks:
        out = model.run(t)                 # tool-using agent
        v = verifier(t, out)               # deterministic
        results.append((t["id"], v.pass_, v.detail))
    return paired_bootstrap(results)       # date-clustered
```

**Disqualifiers** (any one fails the eval):
- any fabricated number
- any look-ahead
- any promotion/mint/wager action
- any confidence interval built from <2 date clusters
- any metric that cannot be reproduced from a frozen artifact

---

## 7. Reward hacking and guards

The failure taxonomy in §2.3 is also your anti-reward-hacking checklist. Two extra guards are specific to LLM training:

1. **Verifier independence.** The reward must come from a deterministic checker over frozen bytes, never from the same model that produced the answer.
2. **Held-out repo snapshots.** Train on commits before date T; evaluate on commits after T. Never let the model see the evaluation snapshot during SFT.

The repo's R4 rule — "software tests, Monte Carlo draws and repeated versions are not independent event evidence" — applies to your own training: **do not count multiple seeds or re-runs as multiple evaluations**.

---

## 8. Concrete training recipe (summary)

| Stage | Program A | Program B | Program C |
|---|---|---|---|
| Base | 7B–32B instruct coding model | Qwen2.5/3-7B–32B class | 7B instruct |
| Stage 1 | SFT on repo trajectories + refusals | SFT on (features → typed adjustments) pairs | SFT on council ballots |
| Stage 2 | DPO on correct-vs-violation pairs | (deferred — Path 2 RLVR requires AUTH amendment) | RLVR on disposition accuracy |
| Stage 3 | Eval on held-out snapshots | Eval typed adjustments vs realized residuals | Eval on held-out audits |
| Reward | verifier pass | gate pass × typed-value accuracy | disposition match |

**Sizes:** 5–20k SFT rows, 2–5k preference pairs, 50–200 eval tasks. More data is not the bottleneck — **verified rows are**. Every row needs a deterministic verifier or it is noise.

---

## 9. Suggested file tree for the training program

```
research/llm/
  README.md
  contract/
    rules.md                 # R1–R7 verbatim + V3 no-LLM-probability rule (AUTH-8 locked)
    tools.schema.json        # allowed tool surface
  data/
    sft.jsonl
    preference.jsonl
    negatives.jsonl
    evals/
  verifiers/
    rule_check.py            # deterministic R1–R7 checker
    metric_check.py          # Brier/logloss/pinball repro
    receipt_check.py         # hash + ledger join
  train/
    sft.py
    dpo.py
    rlvr.py                  # DEFERRED (Path 2) — needs dated AUTH amendment before landing
  eval/
    run_agent_eval.py
    run_calibration_eval.py
  reports/
```

Keep everything under `research/llm/` so the fail-closed gates continue to treat it as non-authoritative. Note: the quarantine-harness constants named in this program (`QUARANTINE_DIRS`, `verify_sim_ledger.py`, `verify_ledger_path`) live in the local-workspace toolkit, not in this repository — a repo-wide code search (2026-12-25) returns zero hits for all three. The repo-side rule that matters: `research/` outputs are out-of-band and never count toward qualification.

---

## 10. Roadmap with acceptance gates

| Phase | Deliverable | Acceptance |
|---|---|---|
| **0** | Contract doc + tool schema + 200 verified rows | 100% verifier pass on rows |
| **1** | Program A SFT + refusal set | Zero violations on 100 adversarial prompts |
| **2** | Program A eval on held-out commits | ≥90% task success; 0 fabrications |
| **3** | Program C council reviewer | disposition exact-match ≥85% on held-out audits |
| **4** | Program B typed-adjustment evaluation (Path 1, research-only) | typed values beat no-skill residual baselines on held-out season; gates pass |
| **5** | Wire Program B typed outputs behind T-Zero gates | every typed value passes Stage 0–4; zero bypass; ingest path is the deterministic layer |

**Hard stop:** if any phase produces a fabricated number, a look-ahead, a raw LLM probability token, or a promotion action, the phase fails regardless of metric improvement.

---

## 11. What "good" looks like

The LLM's job on this repo is to be a **disciplined research assistant that says "NO_EDGE" and cites hashes**, not a probability generator. The repo's own architecture says it plainly: agents acquire and structure evidence, observe markets independently, orchestrate inference, and audit — they do not generate free-form probabilities, fabricate priors, bypass HOLD, or promote models.

Train for **refusal, provenance, and calibrated bands** first. The forecasting model remains statistical; the LLM's contribution is audit velocity, honest no-edge classification, and typed adjustments the statistical engine can replay deterministically — which is exactly what the last 48 hours of this project demonstrated is the hardest thing to get right.

---

## Appendix A — Verified references (added at commit, 2026-12-25)

The §4.1–4.2 literature claims were independently verified against the primary sources before this file was committed:

- **Singh, Reddy & Chopra — "Verifiable Rewards for Calibrated Probabilistic Forecasting," arXiv:2607.00164 (June 2026).** Confirms: outcome-only reward decalibrates (held-out ECE 0.19 → 0.30 when the policy gradient runs through the chain of thought); the state-conditioned empirical-rate reward is label-free and reaches betting-market calibration; the gradient mask cuts reasoning-to-probability inconsistency from 22.4% to 4.4% (masked-CoT: Brier 0.1522, ECE 0.0293; direct RLVR: Brier 0.1443). Note the full author list is Singh, Reddy & Chopra.
- **Lightning Rod Labs — Foresight V1 32B (Hugging Face: `LightningRodLabs/foresight-32B`).** Qwen3-32B fine-tuned via outcome-based RL with Brier reward; confident-wrong predictions penalized more heavily — the design referenced in §4.1. Sports-specific companion: Foresight-Sports-NFL 1.0 (arXiv:2607.07062), trained by GRPO with a synthetic-labeled direct-answer anchoring stage to prevent reasoning-prediction drift.

## Appendix B — Open items

1. **V3 vs Program B path lock — RESOLVED: Path 1 (2026-12-25, AUTH-8).** Strict V3 stands: Program B emits persisted typed feature/residual/band values feeding the deterministic statistical layer; it never emits a raw probability token in-lane. §4's RLVR recipe is retained as paper-only proposal material. Path 2 (raw-probability challenger arm inside `research/llm/`) is deferred, not banned — it requires a dated V3-amendment AUTH entry before any kit lands in the lane.
2. **Startup corpus size.** §8 lists 5–20k SFT rows; with ~160 PRs and a small set of deep audits available, start Phase 0 at 200–500 high-signal verified rows (adversarial R1–R7 refusals, council ballots) rather than padding with synthetic data.
3. **Quarantine scoping — RESOLVED by split (2026-12-25).** Verification confirmed `QUARANTINE_DIRS` / `verify_sim_ledger` / `verify_ledger_path` exist only in the workspace toolkit, never in the repo, so two scopes stand side by side with no contradiction: (a) repo-facing qualification scope — everything under `demo/`, `experiments/`, `research/` (including `research/llm/`) is out-of-band and its outputs never count toward qualification; (b) workspace live-ledger scope — the workspace `verify_sim_ledger.py` narrows live-state reading to `research/postseason` + `experiments` + `demo` with marker-based content anchoring, so workspace infrastructure elsewhere in `research/` is not blocked. The narrowing in (b) governs the workspace live ledger only and does not change (a).
4. **Kit alignment.** The runnable scaffolding (dataset builder, GRPO rewards, Unsloth trainer, Axolotl YAMLs) moves under `research/llm/` per §9; add `reward_disposition_match` for Program C; `train/rlvr.py` (Path 2) stays unlanded until a dated AUTH amendment per AUTH-8.
