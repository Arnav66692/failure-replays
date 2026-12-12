"""Token-weighted loss and evaluation for right-padded PyTorch sequences."""

from dataclasses import dataclass

import torch
from torch import Tensor


@torch.no_grad()
def _square_may_underflow(x: Tensor, y: Tensor, divisor: int) -> bool:
    """Check magnitudes before multiplying, including the residual for MSE."""
    integer = torch.int32 if x.dtype == torch.float32 else torch.int64
    floor = (torch.finfo(x.dtype).tiny * divisor) ** 0.5
    cutoff = torch.tensor(floor, dtype=x.dtype, device="cpu").view(integer).item()
    # MPS can compare a subnormal float equal to zero. Unsigned magnitudes
    # preserve the ordering of IEEE floats and ignore the sign of both zeros.
    bits = torch.stack((x, y, x - y)).view(integer).bitwise_and(torch.iinfo(integer).max)
    return bool(((bits > 0) & (bits < cutoff)).any())


@dataclass(frozen=True)
class Scores:
    """One score per channel, pooled over all valid tokens."""

    valid_tokens: int
    cosine: tuple[float, ...]
    mse: tuple[float, ...]

    @property
    def mean_cosine(self) -> float:
        return sum(self.cosine) / len(self.cosine)


def _inputs(
    prediction: Tensor, target: Tensor, lengths: Tensor, *, evaluation: bool
) -> tuple[Tensor, Tensor, int]:
    if not all(isinstance(t, Tensor) for t in (prediction, target, lengths)):
        raise TypeError("Predictions, targets and lengths must be tensors")
    if prediction.ndim != 3 or prediction.shape != target.shape or prediction.size(2) == 0:
        raise ValueError("Expected matching (batch, time, channels) tensors with channels")
    if not (prediction.is_floating_point() and target.is_floating_point()):
        raise TypeError("Expected floating point predictions and targets")
    if prediction.device != target.device:
        raise ValueError("Predictions and targets must share a device")
    batch, time, _ = prediction.shape
    if lengths.shape != (batch,):
        raise ValueError("Expected one sequence length per example")
    if lengths.dtype not in (torch.int8, torch.uint8, torch.int16, torch.int32, torch.int64):
        raise TypeError("Lengths must be integers (int8/16/32/64 or uint8)")
    counts = lengths.to(device="cpu", dtype=torch.int64)
    if (counts < 0).any() or (counts > time).any():
        raise ValueError("A sequence length is outside [0, time]")
    tokens = int(counts.sum())
    if not tokens:
        raise ValueError("No valid tokens")
    device = prediction.device
    mask = torch.arange(time, device=device)[None, :] >= counts.to(device)[:, None]
    use_double = (evaluation and device.type == "cpu") or torch.float64 in (
        prediction.dtype, target.dtype
    )
    dtype = torch.float64 if use_double else torch.float32
    # Zero times NaN is still NaN. Replace padding before doing any arithmetic.
    x = prediction.to(dtype).masked_fill(mask[..., None], 0.0)
    y = target.to(dtype).masked_fill(mask[..., None], 0.0)
    # Streaming sums divide later on CPU. A training mean needs enough range
    # for even one nonzero residual after division by the element count.
    divisor = 1 if evaluation else tokens * x.size(-1)
    if _square_may_underflow(x, y, divisor):
        if dtype == torch.float64:
            raise ValueError("Valid values too small to square safely (float64 underflow)")
        # Preserve the autograd path when promoting a tiny training batch.
        x, y = x.cpu().double(), y.cpu().double()
    return x, y, tokens


def masked_mse(prediction: Tensor, target: Tensor, lengths: Tensor) -> Tensor:
    """Return the differentiable mean over valid tokens and channels.

    Inputs have shape (batch, time, channels). The integer length for each
    sequence counts a prefix. Empty examples are allowed in nonempty batches.
    A float32 underflow risk promotes the loss to a CPU float64 scalar.
    """
    x, y, count = _inputs(prediction, target, lengths, evaluation=False)
    loss = (x - y).square().sum() / (count * x.size(-1))
    if not torch.isfinite(loss):
        raise ValueError("Nonfinite valid input or loss overflow")
    return loss


class StreamingScores:
    """Pool disjoint batches in the same channel order, keeping four sums per channel.

    Batch reductions use float64 on CPU and at least float32 on accelerators.
    Only the resulting summaries are persisted, in float64 on the CPU.
    """

    def __init__(self) -> None:
        self._sums: Tensor | None = None
        self._count = 0

    def _add(self, sums: Tensor, count: int) -> None:
        if self._sums is not None and self._sums.shape != sums.shape:
            raise ValueError("Channel counts differ")
        updated = sums.clone() if self._sums is None else self._sums + sums
        if not torch.isfinite(updated).all():
            raise ValueError("Nonfinite valid input or accumulation overflow")
        self._sums = updated
        self._count += count

    @torch.no_grad()
    def update(self, prediction: Tensor, target: Tensor, lengths: Tensor) -> None:
        """Add a batch. Invalid values and overflow leave state unchanged."""
        x, y, count = _inputs(prediction, target, lengths, evaluation=True)
        sums = torch.stack([
            value.sum(dim=(0, 1))
            for value in (x.square(), y.square(), x * y, (x - y).square())
        ])
        self._add(sums.cpu().double(), count)

    def merge(self, other: "StreamingScores") -> None:
        """Add a disjoint worker's state, retaining an independent snapshot."""
        if not isinstance(other, StreamingScores):
            raise TypeError("Expected another StreamingScores accumulator")
        if self is other:
            raise ValueError("Cannot merge a scorer into itself")
        if other._sums is not None:
            self._add(other._sums, other._count)

    def compute(self) -> Scores:
        """Return scores. Both norms in every pooled channel must be nonzero."""
        if self._sums is None:
            raise ValueError("No valid tokens")
        xx, yy, xy, se = self._sums
        bad = ((xx <= 0) | (yy <= 0)).nonzero().flatten().tolist()
        if bad:
            raise ValueError(f"Zero norm in channels {bad}")
        # Dividing twice avoids overflow in the product of two squared norms.
        cosine = xy / xx.sqrt() / yy.sqrt()
        return Scores(self._count, tuple(cosine.tolist()), tuple((se / self._count).tolist()))
