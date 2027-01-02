"""Offline synthetic parity and performance probe for the paired shadow path only."""
import hashlib
import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
import tempfile
from pathlib import Path
from time import perf_counter_ns
import unittest

import numpy as np
from scripts import slate_draws as d, slate_panels as panels


def reference_bundle(h, a):
    # Unweighted, exact-line specialization of 1d2bfae's grouping.
    k = np.ones_like(h)
    if not all(np.isfinite(x).all() and x.min() >= 0 and x.max() <= 2**30
               and (x == np.floor(x)).all() for x in (h, a, k)):
        raise ValueError()
    h, a, k = (x.astype('int64') for x in (h, a, k))
    stride = int(a.max()) + 1
    keys, inverse = np.unique(h * stride + a, return_inverse=True)
    counts = np.bincount(inverse, weights=k).astype('int64')
    return dict(n=int(k.sum()), pairs=np.column_stack(
        (keys // stride, keys % stride, counts)).tolist(), line=-3, total=48.5)


def timed(f):
    t = perf_counter_ns()
    result = f()
    return result, (perf_counter_ns() - t) / 1e6


def probe(pool, p, seed, fast):
    if fast:
        idx, sample = timed(lambda: d._sample_indices(p, seed, d.N))
        (h, a), gather = timed(lambda: pool.take(idx, axis=0).T)
    else:
        idx, sample = timed(lambda: np.random.default_rng(seed).choice(len(p), size=d.N, p=p))
        (h, a), gather = timed(lambda: pool[idx].T)
    buf = io.BytesIO()
    _, archive = timed(lambda: np.savez_compressed(buf, home=h, away=a))
    packed, group = timed(lambda: panels.bundle(h, a, -3, 48.5) if fast else reference_bundle(h, a))
    # Independent draw-level versus grouped settlements, retaining pushes/ties.
    if fast:
        x, y, w = np.asarray(packed['pairs']).T
    else:
        x, y, w = h, a, np.ones(len(h), dtype=np.int64)
    settlements = [(int(w[v > 0].sum()), int(w[v == 0].sum()), int(w[v < 0].sum()))
                   for v in (x-y, x-y-3, x+y-48.5)]
    return (idx, hashlib.sha256(buf.getbuffer()).hexdigest(), packed, settlements), [
        sample, gather, archive, group, sample + gather + archive + group]


class PairedParity(unittest.TestCase):
    def test_boundaries(self):
        for size in (2, 21, 512, 4096, 16384, 16385):
            p = np.random.default_rng(size).random(size)**6
            p[::3] = 0
            p /= p.sum()
            for seed in (0, 711):
                np.testing.assert_array_equal(d._sample_indices(p, seed, d.N),
                    np.random.default_rng(seed).choice(size, size=d.N, p=p))
        for v in (0, 2**30):
            self.assertEqual(panels.bundle([v]*8, [0]*8, None, None, [2]*8)['pairs'], [[v, 0, 16]])
        for v in (-1, np.nan, np.inf, .5, 2**30+1):
            with self.assertRaises(ValueError):
                panels.bundle([v], [0], None, None)

    def test_nine_pools(self):
        print('PAIRED_ENV', os.cpu_count(), np.__version__, flush=True)
        # Compare the mandatory 600 kB pair read with a streaming copy.
        x = np.arange(300000, dtype=np.int16)
        y = np.empty_like(x)
        np.copyto(y, x)
        ms = min(timed(lambda: np.copyto(y, x))[1] for _ in range(30))
        print('COPY_GB_S', 2*x.nbytes/ms/1e6, flush=True)
        # Timings are medians of interleaved runs. Never use speed as a CI assertion.
        means = dict(NFL=23, FBS=29, FCS=26, NBA=114, CBB=74, WNBA=82, NHL=3, MLB=5, MLS=1.5)
        self.assertEqual(d.N, 150000)
        for i, (lg, mean) in enumerate(means.items()):
            rng = np.random.default_rng(700+i)
            history = [('A','B',int(x),int(y),False,'') for x,y in rng.poisson(mean,(512,2))]
            fit = d.fit(lg, history, {'A','B'})
            g = dict(hid='A', aid='B', id=str(i), league=lg, neutral=False, start='2030-01-01T00:00:00Z')
            center, pool, *_ = fit(g)
            p = d.tilt(pool, center)
            seed = 901+i
            if lg not in ('FBS','FCS'):
                with tempfile.TemporaryDirectory() as folder:
                    receipt = d.simulate(g, fit, 'synthetic', Path(folder))
                    seed = receipt['seed']
            times = [[], []]
            for rep in range(6):
                outputs = {}
                for fast in (rep % 2, 1-rep % 2):
                    outputs[fast], elapsed = probe(pool, p, seed, fast)
                    if rep:
                        times[fast].append(elapsed)
                old, new = outputs[0], outputs[1]
                np.testing.assert_array_equal(old[0], new[0])
                self.assertEqual(old[1:], new[1:])
                if rep:
                    self.assertEqual(old[1], first)
                first = old[1]
                if lg not in ('FBS','FCS'):
                    self.assertEqual(receipt['sha256'], first)
            print('PAIRED_MS', lg, seed, first,
                  json.dumps(np.median(times, axis=1).round(3).tolist()), flush=True)

    def test_workers(self):
        history = [('A','B',int(x),int(y),False,'') for x,y in
                   np.random.default_rng(18).poisson(76,(512,2))]
        fit = d.fit('CBB', history, {'A','B'})
        games = [dict(hid='A',aid='B',id=str(i),league='CBB',neutral=False,
                      start='2030-01-01T00:00:00Z') for i in range(8)]
        def batch(workers):
            with tempfile.TemporaryDirectory() as folder:
                def run(g):
                    return d.simulate(g,fit,'synthetic',Path(folder))['sha256']
                if workers == 1:
                    return list(map(run,games))
                if workers == 4:
                    outcomes = d._simulate_slate(games, fit, 'synthetic', Path(folder),
                                                 d.stamp("2026-01-01T00:00:00Z"))
                    self.assertTrue(all(err is None for _, err in outcomes))
                    return [result['sha256'] for result, _ in outcomes]
                with ThreadPoolExecutor(workers) as executor:
                    return list(executor.map(run,games))
        with tempfile.TemporaryDirectory() as folder:
            mixed = [games[0], dict(games[1], start='2025-01-01T00:00:00Z')]
            outcomes = d._simulate_slate(mixed, fit, 'synthetic', Path(folder),
                                         d.stamp('2026-01-01T00:00:00Z'))
            self.assertIsNone(outcomes[0][1])
            self.assertEqual(outcomes[1], (None, 'History cutoff after scheduled start'))
        expected = batch(1)
        for workers in (1,2,4,8,8,4,2,1,2,4,1,8,4,8,1,2):
            hashes, ms = timed(lambda: batch(workers))
            self.assertEqual(expected, hashes)
            print('BATCH_MS', workers, round(ms,2), flush=True)
