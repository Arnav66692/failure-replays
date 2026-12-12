"""Run from this directory with python -B -m unittest -v."""

import random
import unittest
from math import inf, nan, nextafter
from sys import float_info

from demo import ATOL, MODEL, H, experiment, panel
from reference import recompute
from replay import Forecast, Model, Work, replay


class ReplayTest(unittest.TestCase):
    def test_population_scale_and_singleton(self):
        # A zero-weight model returns mean + one population standard deviation.
        model = Model(1, ((1, 0),))
        rows = list(replay({"x": [2, 6, 10, 14]}, model, 2, Work()))
        self.assertEqual(rows, [Forecast("x", 0, 2, 3), Forecast("x", 1, 3, 6)])

    def test_tiny_scale_uses_strict_epsilon(self):
        model = Model(1, ((2, 0),))
        eps = float_info.epsilon
        tiny = {"below": [0, eps, 0, 0], "equal": [0, 2 * eps, 0, 0]}
        rows = list(replay(tiny, model, 2, Work()))
        self.assertEqual([r.value for r in rows], [1.0, 2 * eps])

    def test_coreforecast_rounding_changes_unit_scale_boundary(self):
        model = Model(1.0, ((1, 0.0),))
        for prefix in (
            [2.0, nextafter(2.0, 3.0), 2.0],
            [3.2] * 3,
            [99.9] * 3,
            [19.99] * 9,
        ):
            data = {"x": [*prefix, 0.0, 0.0]}
            stable = list(replay(data, model, 2, Work()))[-1].value
            ordered = list(replay(data, model, 2, Work(), core_mean=True))[-1].value
            raw = list(recompute(data, model, 2, Work()))[-1].value
            self.assertAlmostEqual(stable, raw, delta=ATOL)
            self.assertAlmostEqual(ordered, prefix[0], delta=ATOL)
            self.assertAlmostEqual(stable - ordered, 1.0, delta=ATOL)

    def test_ordered_mean_keeps_constant_work_per_new_row(self):
        data = panel(128)
        first, second = Work(), Work()
        stable = list(replay(data, MODEL, H, first))
        ordered = list(replay(data, MODEL, H, second, core_mean=True))
        self.assertEqual(first, second)
        for a, b in zip(stable, ordered, strict=True):
            self.assertAlmostEqual(a.value, b.value, delta=ATOL)

    def test_exact_epsilon_ties_use_bounded_second_pass(self):
        high = 1.0000000000000004
        for prefix in (
            [1.0, 1.0, high, high, 1.0, 1.0],
            [high] * 4 + [1.0] * 6 + [high] * 2,
        ):
            work = Work()
            data = {"a": [*prefix, 0.0, 0.0]}
            rows = list(replay(data, Model(1.0, ((1, 0.0),)), 2, work, core_mean=True))
            self.assertEqual(rows[-1].value, high)
            self.assertGreaterEqual(work.boundary_rows, len(prefix))

    def test_long_ambiguous_series_raises_instead_of_rescanning(self):
        data = {"x": [0.0, 2 * float_info.epsilon] * 17 + [0.0, 0.0]}
        for policy in (False, True):
            work = Work()
            with self.assertRaisesRegex(ValueError, "ambiguous scale"):
                list(replay(data, Model(1.0, ((1, 0.0),)), 2, work, core_mean=policy))
            self.assertLessEqual(work.boundary_rows, sum(range(1, 33)))

    def test_difference_inverts_each_recursive_change(self):
        model = Model(0, ((1, 1),), difference=True)
        data = {"a": [10, 13, 20, 99, 0, 0]}
        rows = list(replay(data, model, 3, Work()))
        self.assertEqual(rows, [Forecast("a", 1, 4, 22), Forecast("a", 2, 5, 41)])

    def test_widest_rolling_window_sets_first_origin(self):
        model = Model(0, ((1, 0),), rolling=(3, 1))
        rows = list(replay({"a": [1, 2, 6, 0, 0]}, model, 2, Work()))
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].origin, rows[0].target), (2, 4))
        self.assertAlmostEqual(rows[0].value, 11 / 3)

    def test_too_short_series_is_skipped(self):
        work = Work()
        self.assertEqual(list(replay({"a": [], "b": [1] * 10}, MODEL, H, work)), [])
        self.assertEqual(work, Work())

    def test_series_state_is_independent(self):
        data = panel(20)
        combined = list(replay(data, MODEL, H, Work()))
        for uid, values in reversed(data.items()):
            self.assertEqual(
                list(replay({uid: values}, MODEL, H, Work())),
                [r for r in combined if r.series == uid],
            )

    def test_no_lookahead_or_rescan(self):
        class Observations:
            def __init__(self):
                self.reads = []

            def __len__(self):
                return 80

            def __getitem__(self, index):
                self.reads.append(index)
                return index**2

        data = Observations()
        for row in replay({"x": data}, MODEL, H, Work()):
            self.assertEqual(data.reads, list(range(row.origin + 1)))
        self.assertEqual(data.reads, list(range(len(data) - H)))

    def test_late_change_does_not_affect_earlier_origins(self):
        data = panel(42)
        old = list(replay(data, MODEL, H, Work()))
        data["a"][20] += 1000
        new = list(replay(data, MODEL, H, Work()))
        for left, right in zip(old, new, strict=True):
            if left.origin < 20 or left.series != "a":
                self.assertEqual(left, right)
        self.assertNotEqual(old, new)

    def test_uneven_random_panels_match_raw_oracle(self):
        rng = random.Random(843)
        for difference in (False, True):
            for h in (2, 3, 9):
                for rolling in (None, (3, 0.17), (12, -0.1)):
                    data = {
                        uid: [rng.uniform(-200, 400) for _ in range(size)]
                        for uid, size in zip("abc", (6, 23, 42))
                    }
                    model = Model(-0.04, ((1, 0.33), (5, -0.2)), rolling, difference)
                    online = replay(data, model, h, Work())
                    full = recompute(data, model, h, Work())
                    for got, expected in zip(online, full, strict=True):
                        self.assertEqual(
                            (got.series, got.origin, got.target),
                            (expected.series, expected.origin, expected.target),
                        )
                        self.assertAlmostEqual(got.value, expected.value, delta=ATOL)

    def test_constant_prefix_and_large_offset(self):
        model = Model(0.25, ((1, 0.7),))
        data = {"a": [1e6] * 25 + [1e6 + i * 0.125 for i in range(20)]}
        for got, expected in zip(
            replay(data, model, 4, Work()),
            recompute(data, model, 4, Work()),
            strict=True,
        ):
            self.assertAlmostEqual(got.value, expected.value, delta=ATOL)

    def test_cost_matches_exact_prefix_counts(self):
        for n in (32, 64, 128):
            data = panel(n)
            full, online = Work(), Work()
            expected = list(recompute(data, MODEL, H, full))
            actual = list(replay(data, MODEL, H, online))
            count = sum(len(v) - 10 for v in data.values())
            self.assertEqual(len(actual), count)
            self.assertEqual(len(expected), count)
            self.assertEqual(online, Work(3 * n - 9, 3 * n - 12, 7 * count, H * count))
            self.assertEqual(
                full.history_rows,
                sum(sum(range(8, len(v) - H + 1)) for v in data.values()),
            )
            self.assertEqual(full.scaler_rows, full.history_rows - count)
            self.assertEqual(full.model_steps, online.model_steps)

    def test_stale_scale_is_detected(self):
        summary = experiment(64, 1)
        self.assertEqual((summary["frozen_mismatches"], summary["targets"]), (159, 162))
        self.assertLessEqual(summary["online_max_abs_error"], ATOL)

    def test_invalid_configurations(self):
        for h in (1, -1, 2.5, True):
            with self.assertRaises(ValueError):
                list(replay({}, MODEL, h, Work()))
        for lag, weight in ((0, 1), (True, 0), (1, nan), (2.5, 0), (1, inf)):
            with self.assertRaises(ValueError):
                Model(0, ((lag, weight),))
        with self.assertRaises(ValueError):
            Model(0, ())
        with self.assertRaises(ValueError):
            Model(0, ((1, 1),), rolling=(-1, 1))

    def test_nonfinite_inputs_and_overflow_fail(self):
        for data in ([nan, 0], [1, inf], [1e308, -1e308]):
            with self.assertRaises(ValueError):
                list(replay({"a": [*data, 1, 2]}, Model(0, ((1, 1),)), 2, Work()))
