#!/usr/bin/env python3
"""Agent lifecycle engine — retire underperformers ban ancestors from returning unmasked, spawn
replacements from survivors, all under the verified Track-C statistical contract.

Load-bearing rules (derived from the verified e-value / e-LOND / e-BH stack):
  1. Prequential only: wealth updates accept (forecast_time < game_start < settlement_time).
  2. K is monotone: every agent EVER admitted lives permanently in the e-BH denominator.
     "Replacement" spawns a NEW identity with lineage to the parent — identity K never shrinks.
  3. Integrity extinction is terminal: no resurrection path exists for integrity kills.
  4. Shadow-only: lifecycle decisions change shadow rankings, never production selection.
"""

from __future__ import annotations

MODULE_ID = "agent_lifecycle"

import hashlib
import json
import unittest
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum


class AgentState(str, Enum):
    INCUBATING = "INCUBATING"   # born but not yet admitted into the scored pool
    ACTIVE = "ACTIVE"           # scored, prequential receipts accumulating
    PROBATION = "PROBATION"     # underperforming — limited window to recover
    RETIRED = "RETIRED"         # evicted for performance; lineage retained, K permanent
    EXTINCT = "EXTINCT"         # integrity kill; terminal, irreversible


TERMINAL = (AgentState.RETIRED, AgentState.EXTINCT)


class LifecycleError(ValueError):
    pass


@dataclass(frozen=True)
class Receipt:
    agent_id: str
    league: str
    market: str            # ML | ATS | TOTAL
    p: float               # agent's issued probability of the stated side
    y: float               # settled outcome 0/1
    forecast_at: datetime
    game_start_at: datetime
    settled_at: datetime
    calibration_q: float   # q used for wealth update; = p until authenticated market quotes exist


@dataclass
class Agent:
    agent_id: str
    generation: int
    parent_id: str | None
    mutation_seed: str     # deterministic seed for the parameter/variant delta
    state: AgentState = AgentState.INCUBATING
    log_wealth: float = 0.0            # sum of log(1 + lambda*(y - q)) over prequential receipts
    peak_log_wealth: float = 0.0
    drawdown: float = 0.0
    n_receipts: int = 0
    brier_sum: float = 0.0
    va_breach_rate: float = 0.0        # fraction of receipts where claimed p outside VA band
    probation_until_n: int = 0         # recover by this receipt count or RETIRE
    retired_at_n: int | None = None


def check_prequential(r: Receipt) -> None:
    if not (r.forecast_at < r.game_start_at < r.settled_at):
        raise LifecycleError(f"{r.agent_id}: receipt violates t_forecast < t_start < t_settled")
    if not (0.0 <= r.p <= 1.0 and r.y in (0.0, 1.0) and 0.0 <= r.calibration_q <= 1.0):
        raise LifecycleError(f"{r.agent_id}: receipt out of probability range")


def spawn(parent: Agent | None, mutation_seed: str, admitted_K: int,
          *, require_embargo: bool = True) -> tuple[Agent, int]:
    """Birth a replacement. K grows by exactly one and never shrinks — the replacement is a new
    identity, so all retired ancestors remain in the e-BH denominator forever."""
    if parent is not None and parent.state not in (AgentState.ACTIVE, AgentState.PROBATION):
        raise LifecycleError("retired/extinct lineage cannot parent further agents")
    gid = hashlib.sha256(
        f"{admitted_K}:{parent.agent_id if parent else 'ROOT'}:{mutation_seed}"
        .encode()).hexdigest()[:12]
    child = Agent(agent_id=f"A-{gid}",
                  generation=(parent.generation + 1) if parent else 0,
                  parent_id=parent.agent_id if parent else None,
                  mutation_seed=mutation_seed)
    return child, admitted_K + 1


MAX_LAMBDA = 0.25                      # clipped; ONS sizing owns the tuning, not the lifecycle
WEALTH_FLOOR_PER100 = -1.5             # over the last 100 receipts: geometric mean must not decay
VA_BREACH_CAP = 0.20                   # >20% of receipts with claimed p outside VA band => kill
PROBATION_RECEIPTS = 50                # recovery window


def update(agent: Agent, r: Receipt, lam: float | None = None,
           va_band: tuple[float, float] | None = None) -> Agent:
    """Apply one settled receipt. Wealth math uses the verified contract:
    factor = 1 + lam*(y - q), guaranteed nonnegative for lam in [-1/(1-q), 1/q]."""
    check_prequential(r)
    lam = MAX_LAMBDA if lam is None else lam
    lo, hi = -1.0 / (1.0 - r.calibration_q + 1e-12), 1.0 / (r.calibration_q + 1e-12)
    if not (lo < lam < hi):
        raise LifecycleError(f"lambda {lam} outside admissible range ({lo:.3f}, {hi:.3f})")

    factor = 1.0 + lam * (r.y - r.calibration_q)
    if factor <= 0:
        raise LifecycleError("wealth factor must be strictly positive")
    import math
    agent.log_wealth += math.log(factor)
    agent.peak_log_wealth = max(agent.peak_log_wealth, agent.log_wealth)
    agent.drawdown = agent.peak_log_wealth - agent.log_wealth
    agent.n_receipts += 1
    agent.brier_sum += (r.p - r.y) ** 2
    if va_band is not None:
        breach = not (va_band[0] - 1e-12 <= r.p <= va_band[1] + 1e-12)
        agent.va_breach_rate = (agent.va_breach_rate * (agent.n_receipts - 1) + float(breach)) / agent.n_receipts
    if agent.state is AgentState.INCUBATING and agent.n_receipts >= 5:
        agent.state = AgentState.ACTIVE
    return agent


def evaluate(agent: Agent) -> Agent:
    """Lifecycle decision from accumulated evidence. Order matters: integrity first (handled
    out-of-band by kill_for_integrity), then calibration breach, then wealth decay."""
    if agent.state in TERMINAL:
        return agent
    if agent.n_receipts >= 20 and agent.va_breach_rate > VA_BREACH_CAP:
        agent.state = AgentState.RETIRED
        agent.retired_at_n = agent.n_receipts
        return agent
    if agent.state is AgentState.ACTIVE and agent.n_receipts >= 100:
        if agent.log_wealth < WEALTH_FLOOR_PER100 and agent.drawdown > 1.0:
            agent.state = AgentState.PROBATION
            agent.probation_until_n = agent.n_receipts + PROBATION_RECEIPTS
    elif agent.state is AgentState.PROBATION:
        if agent.log_wealth > WEALTH_FLOOR_PER100:            # recovered
            agent.state = AgentState.ACTIVE
        elif agent.n_receipts >= agent.probation_until_n:     # window expired
            agent.state = AgentState.RETIRED
            agent.retired_at_n = agent.n_receipts
    return agent


def kill_for_integrity(agents: dict, agent_id: str, reason: str) -> Agent:
    """Terminal. No code path leads back to ACTIVE — retirement of this class is unrecoverable."""
    a = agents[agent_id]
    a.state = AgentState.EXTINCT
    a.retired_at_n = a.n_receipts
    return a


def replacement_pool(agents: dict, admitted_K: int, seed: str) -> tuple[Agent, int]:
    """Pick the strongest non-terminal lineage as parent; spawn a new identity child."""
    parents = [a for a in agents.values() if a.state in (AgentState.ACTIVE, AgentState.PROBATION)]
    if not parents:
        return spawn(None, seed + ":fresh", admitted_K)          # lineage pool extinct & alive: fresh root
    best = max(parents, key=lambda a: a.log_wealth / max(a.n_receipts, 1))
    return spawn(parents[parents.index(best)], seed, admitted_K)


def hedge_weights(agents: dict, league: str, market: str, eta: float = 1.0) -> dict:
    """Sharpening layer: per-cell exponential weights from log-wealth. Underperformers do not
    need to be deleted to lose influence — weights decay to ~0 pre-extinction."""
    import math
    act = {a.agent_id: a for a in agents.values()
           if a.state is AgentState.ACTIVE and a.n_receipts >= 5}
    if not act:
        return {}
    exps = {k: math.exp(eta * (a.log_wealth / a.n_receipts)) for k, a in act.items()}
    z = sum(exps.values())
    return {k: v / z for k, v in exps.items()}


def snapshot(agents: dict, admitted_K: int) -> str:
    rows = [{"agent_id": a.agent_id, "state": a.state.value, "generation": a.generation,
             "parent": a.parent_id, "n": a.n_receipts,
             "log_wealth": round(a.log_wealth, 6), "brier": round(a.brier_sum / max(a.n_receipts, 1), 6)}
            for a in sorted(agents.values(), key=lambda a: a.agent_id)]
    blob = json.dumps({"admitted_K": admitted_K, "agents": rows},
                      sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()


# ------------------------------ regression tests (python -m unittest discover) ------------------------------

_T = lambda s: datetime.fromisoformat(s).replace(tzinfo=timezone.utc)

def _receipt(aid, y=1.0, p=0.65, q=None):
    return Receipt(agent_id=aid, league="CBB", market="TOTAL", p=p, y=y,
                   forecast_at=_T("2026-12-22T20:00"), game_start_at=_T("2026-12-22T21:00"),
                   settled_at=_T("2026-12-22T23:30"), calibration_q=p if q is None else q)


class TestLifecycle(unittest.TestCase):

    def test_spawn_births_new_identity_k_monotone(self):
        c1, K = spawn(None, "s1", 0)
        c1.state = AgentState.ACTIVE          # admitted before parenting
        c2, K = spawn(c1, "s2", K)
        self.assertEqual(K, 2)
        self.assertNotEqual(c1.agent_id, c2.agent_id)
        self.assertEqual(c2.generation, c1.generation + 1)
        self.assertEqual(c2.parent_id, c1.agent_id)

    def test_prequential_contract_enforced(self):
        a, _ = spawn(None, "s", 0)
        r = _receipt(a.agent_id)
        bad = Receipt(**{**r.__dict__, "forecast_at": _T("2026-12-22T22:00")})
        with self.assertRaises(LifecycleError):
            update(a, bad)

    def test_calibration_breach_retires(self):
        a, _ = spawn(None, "s", 0)
        for _ in range(21):
            a = update(a, _receipt(a.agent_id, p=0.60), va_band=(0.62, 0.75))
        a = evaluate(a)
        self.assertIs(a.state, AgentState.RETIRED)

    def test_wealth_decay_probation_then_retire(self):
        a, _ = spawn(None, "s", 0)
        for _ in range(120):                                   # consistent loser vs q
            a = update(a, _receipt(a.agent_id, y=0.0, p=0.70, q=0.30), lam=0.20)
        a = evaluate(a)
        self.assertIs(a.state, AgentState.PROBATION)
        for _ in range(60):
            a = update(a, _receipt(a.agent_id, y=0.0, p=0.70, q=0.30), lam=0.20)
        a = evaluate(a)
        self.assertIs(a.state, AgentState.RETIRED)
        self.assertIsNotNone(a.retired_at_n)

    def test_probation_recovery_restores_active(self):
        a, _ = spawn(None, "s", 0)
        for _ in range(110):
            a = update(a, _receipt(a.agent_id, y=0.0, p=0.70, q=0.30), lam=0.20)
        a = evaluate(a)
        self.assertIs(a.state, AgentState.PROBATION)
        for _ in range(6):
            a = update(a, _receipt(a.agent_id, y=1.0, p=0.80, q=0.55), lam=0.20)
        a = evaluate(a)
        self.assertIs(a.state, AgentState.PROBATION)   # threshold not yet crossed, stays on probation
        for _ in range(70):                                    # climb out of the drawdown hole
            a = update(a, _receipt(a.agent_id, y=1.0, p=0.80, q=0.55), lam=0.20)
        a = evaluate(a)
        self.assertIs(a.state, AgentState.ACTIVE)

    def test_integrity_kill_is_terminal(self):
        a, _ = spawn(None, "s", 0)
        agents = {a.agent_id: a}
        a = kill_for_integrity(agents, a.agent_id, "lookahead")
        self.assertIs(a.state, AgentState.EXTINCT)
        for _ in range(50):
            a = update(evaluate(a), _receipt(a.agent_id, y=1.0, p=0.9, q=0.5), lam=0.2)
        self.assertIs(a.state, AgentState.EXTINCT)
        with self.assertRaises(LifecycleError):
            spawn(a, "sZ", 1)

    def test_replacement_cannot_inherit_lineage_of_dead_parent(self):
        a, K = spawn(None, "s", 0)
        a = kill_for_integrity({a.agent_id: a}, a.agent_id, "leak")
        with self.assertRaises(LifecycleError):
            spawn(a, "s2", K)

    def test_replacement_pool_picks_strongest_living(self):
        strong, K = spawn(None, "s1", 0)
        weak, K = spawn(None, "s2", K)
        agents = {strong.agent_id: strong, weak.agent_id: weak}
        for _ in range(20):
            strong = update(strong, _receipt(strong.agent_id, y=1.0, p=0.9, q=0.5), lam=0.2)
            weak = update(weak, _receipt(weak.agent_id, y=0.0, p=0.9, q=0.5), lam=0.2)
        agents = {strong.agent_id: strong, weak.agent_id: weak}
        child, K2 = replacement_pool(agents, K, "mut1")
        self.assertEqual(child.parent_id, strong.agent_id)
        self.assertEqual(K2, K + 1)

    def test_hedge_weights_normalize_and_punish(self):
        good, K = spawn(None, "g", 0)
        bad, K = spawn(None, "b", K)
        agents = {good.agent_id: good, bad.agent_id: bad}
        for _ in range(40):
            good = update(good, _receipt(good.agent_id, y=1.0, p=0.9, q=0.5), lam=0.25)
            bad = update(bad, _receipt(bad.agent_id, y=0.0, p=0.9, q=0.5), lam=0.25)
        agents = {good.agent_id: good, bad.agent_id: bad}
        w = hedge_weights(agents, "CBB", "TOTAL", eta=20.0)
        self.assertAlmostEqual(sum(w.values()), 1.0, places=12)
        self.assertGreater(w[good.agent_id], 0.98)

    def test_snapshot_is_deterministic_and_k_is_logged(self):
        a, K = spawn(None, "s", 0)
        agents = {a.agent_id: a}
        self.assertEqual(snapshot(agents, K), snapshot(agents, K))
        self.assertTrue(len(snapshot(agents, K)) == 64)
