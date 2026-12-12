"""Offline fixtures for M4 scoring, archive alignment and the publication lock."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from m4_fetch import check_csv, fetch
from m4_fit import ORIGIN, H, error_metrics
from m4_score import archived, locked_forecasts, matches, owa, resample, wins


class ScoreTests(unittest.TestCase):
    def test_hand_worked_metrics_and_aggregate_ratios(self):
        y = np.array([[2, 4], [3, 3]])
        f = np.array([[2, 6], [1, 3]])
        s, m = error_metrics(y, f, np.array([2, 1]))
        np.testing.assert_array_equal(s, [20, 50])
        np.testing.assert_array_equal(m, [0.5, 1.0])
        model = np.column_stack((s, m))
        base = np.array([[10, 1], [90, 2]])
        self.assertAlmostEqual(owa(model.mean(0), base.mean(0)), 0.6)
        self.assertNotAlmostEqual(owa(model, base).mean(), 0.6)

    def test_invalid_owa_rejected(self):
        for bad in [0, -1, np.inf, np.nan]:
            with self.assertRaisesRegex(ValueError, "undefined OWA"):
                owa(np.ones(2), np.array([1, bad]))

    def test_bootstrap_draws_keep_models_and_baseline_paired(self):
        base = np.array([[1, 10], [22, 3], [50, 16]])
        ci, gap = resample(base / 4, base, base / 2)
        np.testing.assert_allclose(ci, [0.25, 0.25])
        np.testing.assert_allclose(gap, [-0.25, -0.25])
        self.assertEqual(
            wins(np.array([0, 1, 2, 3]), np.ones(4)),
            {"wins": 1, "ties": 1, "losses": 2},
        )

    def test_archive_order_and_errors(self):
        header = "id," + ",".join(f"F{i}" for i in range(1, H + 1)) + "\n"
        first, second = "H1" + ",1" * H, "H2" + ",2" * H
        with tempfile.TemporaryDirectory() as root, patch("m4_score.IDS", ("H1", "H2")):
            path = Path(root) / "archive.csv"
            path.write_text(header + "Y1,22\n" + second + "\n" + first)
            np.testing.assert_array_equal(archived(path)[:, 0], [1, 2])
            for rows in [
                [first],
                [first, second, second],
                [first, "H2,2"],
                [first, second[:-1] + "nan"],
                [first, second, second.replace("H2", "H3")],
            ]:
                path.write_text(header + "\n".join(rows))
                with self.assertRaises(ValueError):
                    archived(path)

    def test_cached_training_must_match_and_fetch_stays_train_only(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch("m4_fetch.urlopen") as request,
        ):
            path = Path(root) / "train.csv"
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "pinned"):
                fetch(path.parent, train_only=True)
            request.assert_not_called()
            with self.assertRaisesRegex(ValueError, "checksum"):
                check_csv(path)

    def test_lock_and_committed_forecasts_cannot_change(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch("m4_score.ORIGIN", Path(root)),
        ):
            lock = Path(root) / "lock.json"
            lock.write_text("{}")
            with self.assertRaisesRegex(ValueError, "lock has changed"):
                locked_forecasts()
            lock.write_bytes((ORIGIN / "lock.json").read_bytes())
            (Path(root) / "forecasts.csv").write_text("changed")
            with self.assertRaisesRegex(ValueError, "CSV differs"):
                locked_forecasts()

    def test_solver_rounding_tolerance_does_not_replace_committed_values(self):
        original, _ = locked_forecasts()
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "forecasts.csv"
            lines = (ORIGIN / path.name).read_text().splitlines()
            row = lines[1].split(",")
            for offset in (0.0001, 0.0002):
                row[1] = f"{original[0, 0] + offset:.4f}"
                lines[1] = ",".join(row)
                path.write_text("\n".join(lines))
                if offset == 0.0001:
                    np.testing.assert_array_equal(
                        locked_forecasts(path.parent)[0], original
                    )
                else:
                    with self.assertRaises(AssertionError):
                        locked_forecasts(path.parent)

    def test_receipt_accepts_only_finite_float_noise(self):
        expected = {"rows": [True, 1, 1.0]}
        self.assertTrue(matches({"rows": [True, 1, 1.0 + 1e-14]}, expected))
        for row in [
            [True, 1, 1.0 + 1e-11],
            [True, 1, 1],
            [1, 1, 1.0],
            [True, 1],
            [True, 1, np.inf],
            [True, 1, float("nan")],
        ]:
            self.assertFalse(matches({"rows": row}, expected))
        self.assertFalse(matches(float("inf"), float("inf")))
        self.assertFalse(matches({}, expected))

    def test_recorded_comparison_covers_all_published_numeric_entries(self):
        record = json.loads((ORIGIN / "scores.json").read_text())["workbook"]
        entries = record["hourly_by_owa"]
        self.assertEqual(len(entries), 49)
        self.assertEqual(len({e["id"] for e in entries}), 49)
        self.assertEqual(entries, sorted(entries, key=lambda e: e["owa"]))
        self.assertEqual(entries[0]["owa"], record["best_hourly_owa"])
        lower = sum(record["model_owa_rounded_inputs"] < e["owa"] for e in entries)
        self.assertEqual(lower, record["model_below"])
