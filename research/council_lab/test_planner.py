import unittest

if __package__:
    from .planner import Planner, Route, benchmark
else:
    from planner import Planner, Route, benchmark


class PlannerTest(unittest.TestCase):
    def test_prerequisites_and_sharing(self):
        routes = [Route("a", "a", frozenset({"source"})),
                  Route("b", "b", frozenset({"source"})), Route("fetch", "source")]
        p = Planner(routes, {"a", "b"}, 3, [(1, {"a": .5, "b": .5, "fetch": .9})])
        result = p.run(lambda r: r.gives, lambda r, receipt: receipt == r.gives)
        self.assertTrue(result["complete"])
        self.assertEqual(result["log"][0], ("fetch", "verified"))
        self.assertEqual(result["spent"], 3)
        failure = p.run(lambda r: "wrong", lambda r, receipt: receipt == r.gives)
        self.assertEqual(failure["log"], [("fetch", "unverified")])
        self.assertEqual(failure["missing"], ["a", "b"])

    def test_timeout_recovery_and_hard_budget(self):
        def execute(route):
            if route.name == "primary":
                raise TimeoutError
            return "proof"

        for budget in (1, 3):
            p = Planner([Route("primary", "a"), Route("backup", "a", cost=2)],
                        {"a"}, budget, [(1, {"primary": .9, "backup": .7})])
            result = p.run(execute, lambda r, receipt: receipt == "proof")
            self.assertEqual(result["complete"], budget == 3)
            self.assertEqual(result["spent"], budget)
            self.assertEqual(result["log"][0], ("primary", "TimeoutError"))
            self.assertFalse(p.run(execute, lambda r, receipt: "true")["complete"])

    def test_cyclic_dependencies_and_independent_work(self):
        routes = [Route("a", "a", frozenset({"b"})), Route("b", "b", frozenset({"a"})),
                  Route("c", "c")]
        p = Planner(routes, {"a", "b", "c"}, 5, [(1, dict(a=.9, b=.8, c=.5))])
        result = p.run(lambda r: True, lambda r, receipt: receipt)
        self.assertEqual(result["missing"], ["a", "b"])
        self.assertEqual(result["spent"], 1)
        self.assertFalse(result["complete"])

    def test_regime_switch(self):
        routes = [Route("probe", "signal"), Route("first", "done", frozenset({"signal"})),
                  Route("second", "done", frozenset({"signal"}))]
        p = Planner(routes, {"done"}, 2, [(1, dict(probe=.1, first=.9, second=.1)),
                                          (1, dict(probe=.9, first=.1, second=.9))])
        self.assertAlmostEqual(p.solve(frozenset())[0][0], .41)
        result = p.run(lambda r: True, lambda r, receipt: receipt)
        self.assertEqual(result["log"][-1], ("second", "verified"))

    def test_benchmark(self):
        report = benchmark()
        self.assertEqual(report["worlds"], 128)
        self.assertAlmostEqual(report["adaptive"][0][0], .84516425)
        self.assertAlmostEqual(report["fixed"][0][0], .50707037)
        self.assertLess(report["adaptive"][1][0], report["adaptive"][0][0])
        self.assertAlmostEqual(report["floor"],report["equal_prior_upper_bound"])
        self.assertAlmostEqual(report["left_probability"],.5)
