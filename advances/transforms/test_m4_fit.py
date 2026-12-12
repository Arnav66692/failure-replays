"""Offline integrity, chronological and negative tests for the fixed M4 forecast."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from m4_fit import (
    IDS,
    ORIGIN,
    H,
    blend_weights,
    digest,
    error_metrics,
    expert_paths,
    fit,
    forecast_one,
    read_rows,
    source_digests,
)
from replay import RunningScale, Work


class ForecastTests(unittest.TestCase):
    @staticmethod
    def history():
        t = np.arange(700)
        return 20.0 + t / 50 + np.sin(t / 24) + 2 * np.cos(t / 168)

    def test_committed_forecasts_match_lock_and_shape(self):
        lock = json.loads((ORIGIN / "lock.json").read_text())
        path = ORIGIN / "forecasts.csv"
        self.assertEqual(lock["forecast_sha256"], digest(path))
        self.assertEqual(lock["sources_sha256"], source_digests())
        self.assertEqual(np.shape(read_rows(path, {H})), (414, 48))
        self.assertEqual(lock["full_prefix_audit"]["model_steps"], 414 * 7 * 16 * 48)

    def test_origin_statistics_advance_without_replaying_prior_prefixes(self):
        x, work = self.history(), Work()
        states = {key: RunningScale() for key in ("level", "change", "log")}
        expert_paths(x[:500], states, 0, work)
        paths, _, _, full = expert_paths(x, states, 500, work)
        self.assertEqual(work.scaler_rows, 3 * len(x) - 1)
        self.assertEqual(full, 3 * len(x) - 1)
        self.assertEqual(len(paths), 16)
        np.testing.assert_allclose(paths["day"], np.tile(x[-24:], 2))
        np.testing.assert_allclose(paths["week"], x[-168:-120])

    def test_last_training_block_cannot_change_earlier_validation(self):
        before = self.history()
        after = before.copy()
        after[-H:] += np.linspace(1, 12, H)
        p1, scores1, *_ = forecast_one(before, Work())
        p2, scores2, *_ = forecast_one(after, Work())
        self.assertEqual(scores1[:-1], scores2[:-1])
        self.assertNotEqual(scores1[-1], scores2[-1])
        self.assertFalse(np.allclose(p1, p2))

    def test_loss_weights_respond_to_prior_errors(self):
        errors = [[1.0, 2.0], [1.0, 2.0]]
        np.testing.assert_allclose(blend_weights(errors, 0), [0.5, 0.5])
        np.testing.assert_allclose(blend_weights(errors, 4), [16 / 17, 1 / 17])

    def test_unclipped_error_rejected(self):
        states = {"level": RunningScale()}
        with (
            patch("m4_fit.raw_path", return_value=np.full(H, np.inf)),
            self.assertRaisesRegex(ArithmeticError, "unclipped"),
        ):
            expert_paths(self.history(), states, 0, Work())

    def test_nonpositive_nonfinite_and_short_inputs_rejected(self):
        for bad in (np.ones(200), np.zeros(700), np.full(700, np.nan)):
            with self.assertRaises(ValueError):
                forecast_one(bad, Work())

    def test_undefined_scores_fail(self):
        for value, scale in ((0.0, 1.0), (1.0, 0.0), (1.0, np.nan), (np.inf, 1.0)):
            with self.assertRaises(ValueError):
                error_metrics(
                    np.array([1.0 if value else 0.0]), np.array([value]), scale
                )

    def test_input_changes_abort_before_forecasts_saved(self):
        with tempfile.TemporaryDirectory() as root:
            out = Path(root) / "artifacts"
            with (
                patch("m4_fit.training", return_value=[self.history()]),
                patch("m4_fit.source_digests", side_effect=[{}, {"changed": "true"}]),
                self.assertRaisesRegex(RuntimeError, "inputs changed"),
            ):
                fit(Path(root) / "train.csv", out)
            self.assertFalse(out.exists())

    def test_duplicate_missing_nonfinite_and_ragged_rows_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            csv = Path(root) / "rows.csv"
            for rows in ["H1,1\nH1,1", "H1,1", "H1,nan", "H1,1,2"]:
                csv.write_text("id,x\n" + rows + "\n")
                with self.assertRaises(ValueError):
                    read_rows(csv, {1})
            csv.write_text("id,x\n" + "".join(f"{uid},1\n" for uid in reversed(IDS)))
            self.assertEqual(len(read_rows(csv, {1})), len(IDS))
