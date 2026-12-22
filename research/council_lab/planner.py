"""Small exact planner for verified work under correlated failures.

A regime is a prior weight and a map of conditional verification probabilities.
Given a regime, each one-shot route succeeds independently. Update regime
weights after *every* outcome. Only a verified receipt adds the named evidence.
Run as a script for a deterministic synthetic benchmark.
"""
from dataclasses import dataclass
from functools import lru_cache
from itertools import permutations, product
from math import fsum, isfinite, prod
import json


@dataclass(frozen=True)
class Route:
    name: str
    gives: str
    needs: frozenset = frozenset()
    cost: int = 1


class Planner:
    def __init__(self, routes, goals, budget, regimes, initial=()):
        self.routes = tuple(routes)
        self.initial = frozenset(initial)  # already verified upstream
        self.goals = frozenset(goals)
        self.budget = budget
        self.names = tuple(r.name for r in self.routes)
        self.regimes = tuple((w, dict(p)) for w, p in regimes)
        if not self.goals or len(set(self.names)) != len(self.routes):
            raise ValueError("Need goals and unique route IDs")
        if type(budget) is not int or budget < 0 or any(
                type(r.cost) is not int or r.cost <= 0 for r in self.routes):
            raise ValueError("Invalid budget or route cost")
        if not self.regimes or any(
            not isfinite(w) or w <= 0 or set(p) != set(self.names)
            or any(not 0 < v < 1 for v in p.values()) for w, p in self.regimes
        ):
            raise ValueError("Use positive weights and smoothed probabilities in (0, 1)")
        self.solve = lru_cache(None)(self._solve)

    def _eligible(self, evidence, remaining, tried):
        return [r for r in self.routes if r.name not in tried
                and r.cost <= remaining and r.needs <= evidence and r.gives not in evidence]

    def probability(self, observations, route):
        weights = [w * prod(p[k] if ok else 1 - p[k] for k, ok in observations)
                   for w, p in self.regimes]
        return fsum(w * p[route.name] for w, (_, p) in zip(weights, self.regimes)) / fsum(weights)

    def _solve(self, observations):
        tried = dict(observations)
        evidence = self.initial.union(r.gives for r in self.routes if tried.get(r.name))
        spent = sum(r.cost for r in self.routes if r.name in tried)
        # Lexicographic utility. Stopping is a valid choice at any state.
        value = (int(self.goals <= evidence), len(self.goals & evidence), -spent)
        choice = None
        if value[0]:
            return value, choice
        for route in self._eligible(evidence, self.budget - spent, tried):
            q = self.probability(observations, route)
            success, failure = [self.solve(observations | {(route.name, ok)})[0]
                                for ok in (True, False)]
            score = tuple(q * a + (1 - q) * b for a, b in zip(success, failure))
            if tuple(round(v, 12) for v in score) > tuple(round(v, 12) for v in value):
                value, choice = score, route
        return value, choice

    def run(self, execute, verify, priority=None):
        """Callbacks receive a route, with verify also receiving its raw receipt.

        The executor owns timeouts and must reserve the stated maximum cost.
        Only literal True from the supplied verifier admits an evidence token.
        A fixed priority order is optional for control experiments.
        """
        observations, evidence, remaining, log = frozenset(), self.initial, self.budget, []
        while not self.goals <= evidence:
            if priority is None:
                route = self.solve(observations)[1]
            else:
                ready = self._eligible(evidence, remaining, dict(observations))
                route = min(ready, key=lambda r: priority.index(r.name), default=None)
            if route is None:
                break
            remaining -= route.cost
            try:
                ok = verify(route, execute(route)) is True
                reason = "verified" if ok else "unverified"
            except Exception as error:
                ok, reason = False, type(error).__name__
            observations |= {(route.name, ok)}
            if ok:
                evidence |= {route.gives}
            log.append((route.name, reason))
        return dict(complete=self.goals <= evidence, missing=sorted(self.goals - evidence),
                    spent=self.budget - remaining, log=log)


class RobustPair:
    """Choose a randomized mix of two policies for the best worst-case completion.

    Each planner supplies a policy and a possible environment. Optimizes only
    over mixtures of these two policies. Supply a seeded RNG to run().
    """
    def __init__(self, left, right):
        if (left.routes, left.goals, left.budget, left.initial) != (
                right.routes, right.goals, right.budget, right.initial):
            raise ValueError("Policies must address exactly the same task")
        self.policies = (left, right)

        def measure(policy, environment):
            @lru_cache(None)
            def walk(obs):
                route = policy.solve(obs)[1]
                if route is None:
                    return policy.solve(obs)[0][0]
                q = environment.probability(obs, route)
                return (q * walk(obs | {(route.name, True)}) +
                        (1-q) * walk(obs | {(route.name, False)}))
            return walk(frozenset())

        (a,b),(c,d) = self.matrix = tuple(tuple(measure(p,e) for e in self.policies)
                                          for p in self.policies)
        def floor(x):
            return min(c+x*(a-c), d+x*(b-d))
        candidates = [0., 1.]
        denominator = (a-c)-(b-d)
        if denominator:
            candidates.append(max(0., min(1., (d-c)/denominator)))
        self.left_probability = max(candidates, key=floor)
        self.floor = floor(self.left_probability)

    def run(self, execute, verify, rng):
        coin = rng.random()
        policy = 0 if coin < self.left_probability else 1
        result = self.policies[policy].run(execute, verify)
        return dict(result, policy=policy, coin=coin, left_probability=self.left_probability)


def benchmark():
    """Enumerate every world. Give both policies identical priors and observations."""
    jobs = ("summary", "table", "chart")
    routes = [Route("snapshot", "source")] + [
        Route(provider + job, job, frozenset({"source"}))
        for job in jobs for provider in "AB"]

    def regimes(invert=False):
        return [(0.5, {"snapshot": 0.98, **{
            r.name: 0.95 if (r.name[0] == healthy) ^ (invert and r.gives == "chart") else 0.1
            for r in routes[1:]}}) for healthy in "AB"]

    planner = Planner(routes, jobs, 5, regimes())
    # Exploratory sensitivity after seeing the reversal. Do not assume
    # chart availability is linked to the other products in either direction.
    reversed_policy = Planner(routes, jobs, 5, regimes(True))
    agnostic = Planner(routes, jobs, 5, regimes() + regimes(True))
    worlds = []
    for bits in product((False, True), repeat=len(routes)):
        def mass(mixture):
            return sum(w * prod(p[k] if b else 1 - p[k] for k, b in zip(planner.names, bits))
                       for w, p in mixture)
        worlds.append((dict(zip(planner.names, bits)), mass(regimes()), mass(regimes(True))))

    def evaluate(order, policy=planner):
        scores = [[[] for _ in range(3)] for _ in range(2)]
        for outcomes, normal, stress in worlds:
            result = policy.run(lambda r: outcomes[r.name], lambda r, x: x, order)
            for weight, score in zip((normal, stress), scores):
                score[0].append(weight * result["complete"])
                score[1].append(weight * (len(jobs) - len(result["missing"])))
                score[2].append(-weight * result["spent"])
        return tuple(tuple(round(fsum(v), 12) for v in score) for score in scores)

    # All 6! fixed priority policies can skip already satisfied or blocked work.
    # Select only on the specified design distribution, then freeze for stress.
    controls = [(evaluate(("snapshot",) + perm), perm)
                for perm in permutations(planner.names[1:])]
    fixed, order = max(controls, key=lambda x: x[0][0])
    tied = [trial[1][0] for trial, _ in controls if trial[0][0] == fixed[0][0]]
    # One fair coin per task, before routes are attempted. Evaluate both
    # policies exactly instead of adding simulation noise.
    normal, reverse = evaluate(None), evaluate(None, reversed_policy)
    pair = RobustPair(planner, reversed_policy)
    h = pair.left_probability
    hedge = [[h*x+(1-h)*y for x,y in zip(a,b)] for a,b in zip(normal,reverse)]
    return dict(worlds=len(worlds), budget=5, fixed_after_snapshot=order,
                tied_best=len(tied), stress_range=[min(tied),max(tied)],
                exploratory_hedge=hedge, left_probability=h, floor=pair.floor, reversed_policy=reverse,
                equal_prior_upper_bound=agnostic.solve(frozenset())[0][0],
                rows=["design", "chart_provider_reversed"],
                columns=["p_complete", "mean_jobs_verified", "negative_mean_cost"],
                adaptive=normal, fixed=fixed)


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
