"""The room model has to earn its verdict: structure passes, noise and stillness don't."""
import unittest

import numpy as np

from avi_bot.perception import room_model as R

DAY = 86400.0


def room(n=9000, step=15.0, dim=64, noise=0.05, signal=1.0, seed=0, walk=0.0):
    """Latents on a schedule. `signal` scales a daily pattern that time of day predicts."""
    rng = np.random.default_rng(seed)
    ts = 1_700_000_000.0 + np.arange(n) * step
    basis = rng.normal(size=(2, dim))
    phase = ts * 2 * np.pi / DAY
    x = signal * (np.sin(phase)[:, None] * basis[0] + np.cos(phase)[:, None] * basis[1])
    if walk:
        x = x + np.cumsum(rng.normal(size=(n, dim)), axis=0) * walk
    return ts, (x + rng.normal(scale=noise, size=(n, dim))).astype(np.float32)


class Verdicts(unittest.TestCase):
    def test_too_little_data_says_so(self):
        ts, x = room(n=500)
        report, fitted = R.train(ts=ts, x=x)
        self.assertEqual(report["verdict"], "not_enough_data")
        self.assertIsNone(fitted)

    def test_a_constant_room_with_noise_does_not_pass(self):
        ts, x = room(signal=0.0, noise=0.1)
        report, fitted = R.train(ts=ts, x=x)
        self.assertEqual(report["verdict"], "no_better_than_null")
        self.assertIsNone(fitted)

    def test_pure_noise_does_not_pass(self):
        rng = np.random.default_rng(1)
        ts = 1_700_000_000.0 + np.arange(9000) * 15.0
        report, _ = R.train(ts=ts, x=rng.normal(size=(9000, 64)).astype(np.float32))
        self.assertEqual(report["verdict"], "no_better_than_null")

    def test_a_random_walk_can_not_be_predicted(self):
        ts, x = room(signal=0.0, noise=0.0, walk=0.05)
        report, _ = R.train(ts=ts, x=x)
        self.assertEqual(report["verdict"], "no_better_than_null")

    def test_a_room_with_a_real_daily_pattern_passes(self):
        ts, x = room(n=30000, step=30.0, noise=0.6, signal=2.0)
        report, fitted = R.train(ts=ts, x=x, horizons=(1800.0,))
        self.assertEqual(report["verdict"], "beats_null", report)
        self.assertIsNotNone(fitted)
        self.assertGreater(report["horizons"][0]["skill"], R.MARGIN)


class Loading(unittest.TestCase):
    def test_it_reads_both_ways_latents_were_saved(self):
        import os
        import sqlite3
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "l.db")
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE latents (ts REAL, dim INTEGER, vec BLOB)")
            v = np.array([1.5, -2.0], dtype=np.float32)
            db.execute("INSERT INTO latents VALUES (2, 2, ?)", (v.astype("float16").tobytes(),))
            db.execute("INSERT INTO latents VALUES (1, 2, ?)", (v.tobytes(),))
            db.commit()
            db.close()
            ts, x = R.load(path)
        self.assertEqual(list(ts), [1.0, 2.0])
        self.assertEqual(x.tolist(), [[1.5, -2.0], [1.5, -2.0]])


class Honesty(unittest.TestCase):
    def test_the_test_data_is_later_than_the_training_data(self):
        ts = 1_700_000_000.0 + np.arange(40000) * 60.0
        cut = R.split_time(ts)
        self.assertGreater(cut, ts[0])
        a, b = R.pairs(ts, 300.0)
        train, test = ts[b] < cut, ts[a] >= cut
        self.assertTrue(train.sum() and test.sum())
        self.assertLess(ts[b[train]].max(), ts[a[test]].min())

    def test_gaps_make_no_pairs(self):
        ts = np.array([0.0, 15.0, 30.0, 10000.0, 10015.0])
        a, b = R.pairs(ts, 15.0, tolerance_s=1.0)
        self.assertEqual(list(zip(a, b)), [(0, 1), (1, 2), (3, 4)])

    def test_no_surprise_without_a_model_that_passed(self):
        self.assertIsNone(R.surprise(None, [0.0], 0.0, [0.0]))

    def test_the_report_says_it_plainly(self):
        ts, x = room(signal=0.0, noise=0.1)
        report, _ = R.train(ts=ts, x=x)
        self.assertIn("no better than its null tests", R.words(report))
        self.assertIn("not enough data", R.words({"verdict": "not_enough_data", "rows": 3, "span_h": 1}))


if __name__ == "__main__":
    unittest.main()
