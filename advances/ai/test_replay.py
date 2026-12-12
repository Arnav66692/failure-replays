"""Run the real three-process experiment once, plus independent gate regressions."""

import json
import math
import subprocess
import sys
import time
import unittest

import demo
import replay


class DistributedReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = demo.run(full=True)

    def test_constructed_winners_and_analytical_scores(self):
        case = self.result["cases"]["tiny_1_2_0"]
        self.assertEqual(case["rank_tokens"], [1, 9, 0])
        mse, cosine = case["mse"], case["cosine"]
        self.assertEqual(mse["rank_mean"]["winner"], "B")
        self.assertEqual(mse["token_weighted"]["winner"], "A")
        self.assertEqual(cosine["rank_mean"]["winner"], "C")
        self.assertEqual(cosine["token_weighted"]["winner"], "C")
        self.assertAlmostEqual(mse["rank_mean"]["scores"]["A"], 2)
        self.assertAlmostEqual(mse["rank_mean"]["scores"]["B"], 2 / 3)
        for name, error, similarity in [
            ("A", 0.4, 0.8),
            ("B", 1.2, 0.4),
            ("C", 8.1, 19 / math.sqrt(1090)),
        ]:
            self.assertAlmostEqual(mse["pooled"]["scores"][name], error)
            self.assertAlmostEqual(cosine["pooled"]["scores"][name], similarity)

    def test_same_tokens_repartitioned(self):
        cases = self.result["cases"]
        balanced = cases["tiny_2_1_0"]
        self.assertEqual(balanced["rank_tokens"], [5, 5, 0])
        self.assertFalse(balanced["mse"]["rank_mean"]["changed"])
        self.assertTrue(balanced["cosine"]["token_weighted"]["changed"])
        for metric in ("mse", "cosine"):
            self.assertEqual(
                balanced[metric]["reference"], cases["tiny_1_2_0"][metric]["reference"]
            )
            self.assertEqual(balanced[metric]["pooled"]["winner"], "A")

    def test_all_neural_pairs_against_unsplit_reference(self):
        cases = self.result["cases"]
        layouts = {
            "neural_1_20_0": [246, 3432, 0],
            "neural_7_7_7": [1330, 1223, 1125],
            "neural_0_0_21": [0, 0, 3678],
        }
        self.assertEqual(set(cases), {*layouts, "tiny_1_2_0", "tiny_2_1_0"})
        for key, counts in layouts.items():
            self.assertEqual(cases[key]["rank_tokens"], counts)
            for field in ("mse", "cosine"):
                row = cases[key][field]
                self.assertEqual(len(row["reference"]), 24)
                self.assertEqual(row["reference"], cases["neural_0_0_21"][field]["reference"])
                self.assertLessEqual(row["max_channel_error"], 1e-10)
                self.assertEqual(row["pooled"]["pairs"], 276)
                self.assertEqual(row["pooled"]["changed"], [])
        self.assertEqual(json.loads(json.dumps(self.result, allow_nan=False)), self.result)

    def test_extreme_norms_survive_all_reduce_in_both_orders(self):
        for order in ("xy", "yx"):
            value = self.result["extreme_cosine"][order]
            self.assertGreater(value, 0.0)
            self.assertTrue(math.isclose(value, 2e-308, rel_tol=1e-14))

    def test_collective_failure_then_reuse_and_missing_participant(self):
        self.assertEqual(self.result["ranks"], 3)
        self.assertEqual(self.result["backend"], "gloo")
        self.assertEqual(
            set(self.result["rejected_on_all_ranks"]),
            {"invalid_length", "all_empty", "nan", "iterator", "width", "zero_norm"},
        )
        self.assertEqual(
            self.result["reused_group"], {"valid_tokens": 2, "cosine": [0.0], "mse": [1.0]}
        )
        self.assertEqual(self.result["absent_peer"], ["timed out", "timed out", "withheld"])


class GateTests(unittest.TestCase):
    def test_changed_ties_are_counted_in_both_directions(self):
        for a, b in [(0, 1e-14), (1e-14, 0), (-1e-14, 1e-14), (0, 0)]:
            row = replay.comparison({"x": a, "y": 0}, {"x": b, "y": 0}, "cosine")
            self.assertEqual(row["changed"], [["x", "y"]] if a != b else [])

    def test_one_bad_channel_or_dropped_token_fails_even_if_winner_is_unchanged(self):
        case = {
            "models": 1,
            "counts": [1, 0, 0],
            "oracle": {"A": {"valid_tokens": 1, "cosine": [0.5, 0.5], "mse": [1.0, 1.0]}},
        }
        for change in ({"valid_tokens": 0}, {"cosine": [0.4, 0.6]}, {"mse": [1.0, math.nan]}):
            control = {"cosine": 0.5, "mse": 1.0}
            row = {
                "pooled": {**case["oracle"]["A"], **change},
                "rank_mean": control,
                "token_weighted": control,
            }
            with self.assertRaises(ValueError):
                replay.verify_case(case, {"A": row})

    def test_parent_watchdog_reaps_stalled_worker(self):
        with subprocess.Popen([sys.executable, "-B", "-c", "import time; time.sleep(30)"]) as child:
            with self.assertRaises(TimeoutError):
                demo.wait_for_workers([child], time.monotonic() + 0.2)
            self.assertIsNotNone(child.poll())
            self.assertNotEqual(child.returncode, 0)

    def test_deadline_applies_even_if_success_is_observed_late(self):
        with subprocess.Popen([sys.executable, "-B", "-c", "pass"]) as child:
            self.assertEqual(child.wait(timeout=5), 0)
            with self.assertRaises(TimeoutError):
                demo.wait_for_workers([child], time.monotonic() - 1)
