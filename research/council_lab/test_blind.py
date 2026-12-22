"""Synthetic invariants for the adaptive shadow calibrator."""
import unittest
if __package__:
    from .blind import Switch, predict
else:
    from blind import Switch, predict


def examples(ys, p=.75):
    return [dict(p=p, y=y, event_id=i) for i, y in enumerate(ys)]


class BlindTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(p=.7, event_id="now")

    def test_cold_start_and_no_side_channels(self):
        self.assertEqual(predict([], self.row), .7)
        h = examples([0, 1, 1])
        self.assertEqual(predict(h, self.row),
                         predict([dict(x, market=.01) for x in h],
                                 dict(self.row, y=0, market=.99)))

    def test_reorient_all_sides(self):
        h = examples([1, 0, 1, 0, 0, 0])
        inverse = [dict(x, p=1-x["p"], y=1-x["y"]) for x in h]
        self.assertAlmostEqual(predict(h, self.row) +
                               predict(inverse, dict(self.row, p=.3)), 1.)

    def test_order_and_tails(self):
        h = examples([1, 0]*30)
        q = [predict(h, dict(self.row, p=p)) for p in (0., .1, .5, .75, .99, 1.)]
        self.assertTrue(0 < min(q) < max(q) < 1)
        self.assertEqual(q, sorted(q))
        self.assertLess(q[3], .75)

    def test_change_and_streaming_parity(self):
        h = examples([1]*60 + [0, 1]*40)
        s = Switch()
        for sample in h:
            s.observe(sample)
        before = predict(h[:60], self.row)
        after = s.predict(self.row)
        self.assertGreater(before, .7)
        self.assertLess(after, .7)
        self.assertEqual(after, predict(h, self.row))
        self.assertEqual(after, s.predict(self.row))

    def test_invalid_rows_and_reuse(self):
        h = examples([1])
        for p in [float("nan"), -1, 1.1, None, True]:
            with self.assertRaises(ValueError):
                predict(h, dict(self.row, p=p))
        for bad in [h+h, examples([None]), examples([.5]), [dict(h[0], event_id="")]]:
            with self.assertRaises(ValueError):
                predict(bad, self.row)
        with self.assertRaises(ValueError):
            predict(h, dict(self.row, event_id="0"))


if __name__ == "__main__":
    unittest.main()
