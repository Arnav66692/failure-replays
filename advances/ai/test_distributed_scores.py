"""Local CPU checks for the scorer. Stub only the collective transport."""

import math
import unittest
from unittest.mock import patch

import torch

import distributed_scores as scoring


def singleton(x=1.0, y=1.0, length=1):
    return (
        torch.tensor([[[x]]], dtype=torch.float64),
        torch.tensor([[[y]]], dtype=torch.float64),
        torch.tensor([length]),
    )


class LocalScoresTests(unittest.TestCase):
    def setUp(self):
        transport = patch.object(scoring, "dist")
        self.dist = transport.start()
        self.addCleanup(transport.stop)
        self.group = object()
        self.dist.get_world_size.return_value = 1
        self.dist.all_gather.side_effect = self.gather
        self.dist.all_reduce.side_effect = self.reduce
        self.peer_header = self.peer_sums = None

    def gather(self, outputs, header, *, group):
        self.assertIs(group, self.group)
        self.assertFalse(any(t.is_inference() for t in outputs))
        self.assertEqual(
            (header.shape, header.dtype, header.device.type), ((3,), torch.int64, "cpu")
        )
        self.header = header.tolist()
        outputs[0].copy_(header)
        if self.peer_header is not None:
            outputs[1].copy_(torch.tensor(self.peer_header, dtype=torch.int64))

    def reduce(self, sums, *, op, group):
        self.assertIs(group, self.group)
        self.assertIs(op, self.dist.ReduceOp.SUM)
        self.assertEqual(
            (sums.shape, sums.dtype, sums.device.type), ((4, self.header[1]), torch.float64, "cpu")
        )
        self.assertFalse(sums.requires_grad)
        self.assertFalse(sums.is_inference())
        self.local_sums = sums.tolist()
        if self.peer_sums is not None:
            sums.add_(torch.tensor(self.peer_sums, dtype=torch.float64))

    def score(self, batches, channels=1, *, peer_header=None, peer_sums=None):
        self.peer_header, self.peer_sums = peer_header, peer_sums
        self.dist.get_world_size.return_value = 1 if peer_header is None else 2
        return scoring.distributed_scores(batches, channels=channels, group=self.group)

    def test_multiple_shapes_and_dtypes_pool_tokens_before_scoring(self):
        first = (
            torch.tensor([[[1.0, 1.0], [2.0, 1.0], [math.nan, math.inf]]], requires_grad=True),
            torch.tensor([[[1.0, -1.0], [3.0, -1.0], [math.inf, math.nan]]], dtype=torch.float16),
            torch.tensor([2], dtype=torch.uint8),
        )
        second = (
            torch.tensor([[[math.inf, math.nan]], [[3.0, 1.0]]]),
            torch.tensor([[[math.nan, math.inf]], [[3.0, -1.0]]]),
            torch.tensor([0, 1], dtype=torch.int32),
        )
        result = self.score(iter([first, second]), channels=2)
        self.dist.get_world_size.assert_called_once_with(self.group)
        self.dist.all_gather.assert_called_once()
        self.dist.all_reduce.assert_called_once()
        self.assertEqual(self.header, [0, 2, 3])
        self.assertEqual(self.local_sums, [[14, 3], [19, 3], [16, -3], [1, 12]])
        self.assertEqual(result.valid_tokens, 3)
        self.assertEqual(result.mse, (1 / 3, 4.0))
        self.assertAlmostEqual(result.cosine[0], 16 / math.sqrt(14 * 19))
        self.assertAlmostEqual(result.cosine[1], -1.0)
        self.assertAlmostEqual(result.mean_cosine, (16 / math.sqrt(14 * 19) - 1) / 2)

    def test_empty_or_all_padding_rank_participates_in_both_collectives(self):
        for batches in ([], [singleton(math.nan, math.inf, 0)]):
            result = self.score(batches, peer_header=[0, 1, 2], peer_sums=[[5], [10], [7], [1]])
            self.assertEqual(self.header, [0, 1, 0])
            self.assertEqual(self.local_sums, [[0]] * 4)
            self.assertEqual(result.valid_tokens, 2)
            self.assertAlmostEqual(result.cosine[0], 7 / math.sqrt(50))
            self.assertEqual(result.mse, (0.5,))

    def test_inference_context_keeps_collective_outputs_writable_by_worker_threads(self):
        with torch.inference_mode():
            self.assertEqual(self.score([singleton()]), scoring.Scores(1, (1.0,), (0.0,)))
            self.assertTrue(torch.is_inference_mode_enabled())

    def test_norms_are_defined_globally_even_when_undefined_locally(self):
        result = self.score(
            [singleton(0, 1)], peer_header=[0, 1, 1], peer_sums=[[1], [0], [0], [1]]
        )
        self.assertEqual(result, scoring.Scores(2, (0.0,), (1.0,)))
        with self.assertRaisesRegex(ValueError, "Zero global norm"):
            self.score([singleton(0, 1)])

    def test_empty_group_channel_mismatch_and_count_overflow_skip_sum(self):
        cases = [
            ([], [0, 1, 0], "No valid tokens"),
            ([singleton()], [0, 2, 1], "Channel count mismatch"),
            ([singleton()], [0, 1, 2**63 - 1], "Global token count overflow"),
        ]
        for batches, header, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.score(batches, peer_header=header)
        self.assertEqual(self.dist.all_gather.call_count, len(cases))
        self.dist.all_reduce.assert_not_called()

    def test_invalid_local_inputs_announce_an_error_without_reducing(self):
        x, y, length = singleton()
        invalid = [
            ((x, y), "Invalid batch"),
            ((x, y[:, :0], length), "Invalid batch"),
            ((x.int(), y, length), "Invalid batch"),
            ((x, y, torch.tensor([True])), "Invalid lengths"),
            ((x, y, torch.tensor([1.0])), "Invalid lengths"),
            ((x, y, torch.tensor([[1]])), "Invalid lengths"),
            (singleton(length=-1), "Invalid lengths"),
            (singleton(length=2), "Invalid lengths"),
            (singleton(x=math.nan), "Nonfinite valid data"),
            (singleton(y=-math.inf), "Nonfinite valid data"),
        ]
        for batch, reason in invalid:
            with (
                self.subTest(reason=reason),
                self.assertRaisesRegex(ValueError, reason + " on rank 0"),
            ):
                self.score([singleton(), batch])
            self.assertNotEqual(self.header[0], 0)
        for channels in (True, 0, -1, 1.5, 2**63):
            with (
                self.subTest(channels=channels),
                self.assertRaisesRegex(ValueError, "Invalid channels"),
            ):
                self.score([], channels=channels)
        self.dist.all_reduce.assert_not_called()

    def test_valid_rank_gets_the_same_error_as_an_invalid_peer(self):
        with self.assertRaisesRegex(ValueError, "Nonfinite valid data on rank 0"):
            self.score([singleton(x=math.nan)])
        with self.assertRaisesRegex(ValueError, "Nonfinite valid data on rank 1"):
            self.score([singleton()], peer_header=self.header)
        self.dist.all_reduce.assert_not_called()

    def test_generator_failure_still_enters_the_header_exchange(self):
        def failing_input():
            yield singleton()
            raise RuntimeError("loader stopped")

        with self.assertRaisesRegex(ValueError, "Invalid batch on rank 0") as failure:
            self.score(failing_input())
        self.assertIsInstance(failure.exception.__cause__, RuntimeError)
        self.dist.all_gather.assert_called_once()
        self.dist.all_reduce.assert_not_called()

    def test_float64_reductions_preserve_tiny_float32_values_and_large_norms(self):
        x, y, n = singleton(1e-30, 2e-30)
        tiny = self.score([(x.float(), y.float(), n)])
        self.assertTrue(math.isclose(tiny.mse[0], 1e-60, rel_tol=1e-6))
        self.assertAlmostEqual(tiny.cosine[0], 1.0)
        large = self.score([singleton(1e150, -2e150)])
        self.assertAlmostEqual(large.cosine[0], -1.0)
        self.assertTrue(math.isclose(large.mse[0], 9e300))

    def test_extreme_norm_ratio_preserves_positive_cosine_in_both_orders(self):
        x = torch.tensor([1e154, 2e-154], dtype=torch.float64).reshape(1, 2, 1)
        y = torch.tensor([0.0, 2e-154], dtype=torch.float64).reshape(1, 2, 1)
        for prediction, target in ((x, y), (y, x)):
            result = self.score([(prediction, target, torch.tensor([2]))])
            self.assertGreater(result.cosine[0], 0.0)
            self.assertTrue(math.isclose(result.cosine[0], 2e-308, rel_tol=1e-14))

    def test_valid_float32_subnormals_fail_before_conversion_but_padding_is_ignored(self):
        # Construct the actual bit patterns of 1e-38 and 2e-38, independent of
        # how the process converts a Python float to a subnormal tensor element.
        small, normal = 0x006CE3EE, 0x00D9C7DD
        for sign in (0, -(1 << 31)):
            bits = torch.tensor(
                [[small + sign, normal], [small + sign, normal - (1 << 31)]],
                dtype=torch.int32,
            )
            x, y = bits.view(torch.float32).reshape(2, 1, 2, 1)
            with self.assertRaisesRegex(ValueError, "Subnormal input risks underflow on rank 0"):
                self.score([(x, y, torch.tensor([2]))])
            result = self.score([(x.flip(1), y.flip(1), torch.tensor([1]))])
            self.assertAlmostEqual(result.cosine[0], -1.0)
            self.assertTrue(math.isclose(result.mse[0], 16e-76, rel_tol=1e-6))

    def test_subnormal_squares_and_local_or_global_overflow_are_rejected(self):
        for x, y in ((2e-162, 3e-162), (1e-150, math.nextafter(1e-150, math.inf))):
            with self.subTest(x=x), self.assertRaisesRegex(ValueError, "underflow"):
                self.score([singleton(x, y)])
        with self.assertRaisesRegex(ValueError, "Local statistics overflow"):
            self.score([singleton(1e200, 1e200)])
        self.dist.all_reduce.assert_not_called()
        with self.assertRaisesRegex(ValueError, "Global statistics overflow"):
            self.score(
                [singleton(1e154, 1e154)],
                peer_header=[0, 1, 1],
                peer_sums=[[1e308], [1e308], [1e308], [0]],
            )
        self.dist.all_reduce.assert_called_once()


if __name__ == "__main__":
    unittest.main()
