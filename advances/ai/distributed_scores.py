"""Token-weighted cosine and MSE for an existing CPU Gloo process group."""

from collections.abc import Iterable
from dataclasses import dataclass

import torch
import torch.distributed as dist
from torch import Tensor


@dataclass(frozen=True)
class Scores:
    valid_tokens: int
    cosine: tuple[float, ...]
    mse: tuple[float, ...]

    @property
    def mean_cosine(self) -> float:
        return sum(self.cosine) / len(self.cosine)


_CHANNELS, _BATCH, _LENGTHS, _NONFINITE, _OVERFLOW, _UNDERFLOW, _COUNT, _SUBNORMAL = range(1, 9)
_MESSAGES = {
    _CHANNELS: "Invalid channels",
    _BATCH: "Invalid batch",
    _LENGTHS: "Invalid lengths",
    _NONFINITE: "Nonfinite valid data",
    _OVERFLOW: "Local statistics overflow",
    _UNDERFLOW: "Possible float64 square underflow",
    _COUNT: "Local token count overflow",
    _SUBNORMAL: "Subnormal input risks underflow",
}
_MAX_COUNT = torch.iinfo(torch.int64).max
_MIN_MAGNITUDE = torch.finfo(torch.float64).tiny ** 0.5


class _Invalid(Exception):
    """Local validation status to exchange before any rank raises."""


def _promote(values: Tensor) -> Tensor:
    # A floating comparison or conversion can flush a subnormal to zero. Check
    # the original magnitude bits against the smallest normal representation.
    integer = {1: torch.int8, 2: torch.int16, 4: torch.int32, 8: torch.int64}[values.element_size()]
    bits = values.view(integer).bitwise_and(torch.iinfo(integer).max)
    tiny = torch.tensor(torch.finfo(values.dtype).tiny, dtype=values.dtype, device="cpu")
    if ((bits != 0) & (bits < tiny.view(integer))).any():
        raise _Invalid(_SUBNORMAL)
    return values.double()


def _local_sums(batches, channels: int) -> tuple[int, Tensor | None]:
    count, sums = 0, None
    for prediction, target, lengths in batches:
        if (
            not all(
                isinstance(t, Tensor) and t.device.type == "cpu" and t.layout == torch.strided
                for t in (prediction, target, lengths)
            )
            or prediction.ndim != 3
            or prediction.shape != target.shape
            or prediction.size(2) != channels
            or not prediction.is_floating_point()
            or not target.is_floating_point()
        ):
            raise _Invalid(_BATCH)
        if (
            lengths.shape != (prediction.size(0),)
            or lengths.dtype == torch.bool
            or lengths.is_floating_point()
            or lengths.is_complex()
            or lengths.is_quantized
        ):
            raise _Invalid(_LENGTHS)
        n = lengths.to(torch.int64)
        if (n < 0).any() or (n > prediction.size(1)).any():
            raise _Invalid(_LENGTHS)
        if not n.any():
            continue

        # Select valid entries before even subtracting, so arbitrary padding is harmless.
        valid = torch.arange(prediction.size(1), device="cpu") < n[:, None]
        x, y = _promote(prediction[valid]), _promote(target[valid])
        count += len(x)
        if count > _MAX_COUNT:
            raise _Invalid(_COUNT)
        if not x.isfinite().all() or not y.isfinite().all():
            raise _Invalid(_NONFINITE)
        residual = x - y
        for values in (x, y, residual):
            if ((values != 0) & (values.abs() < _MIN_MAGNITUDE)).any():
                raise _Invalid(_UNDERFLOW)
        update = torch.stack(
            [v.sum(dim=0) for v in (x.square(), y.square(), x * y, residual.square())]
        )
        sums = update if sums is None else sums.add_(update)
        if not sums.isfinite().all():
            raise _Invalid(_OVERFLOW)
    return count, sums


# Gloo may write outputs on a worker thread outside a caller's inference context.
@torch.inference_mode(False)
@torch.no_grad()
def distributed_scores(
    batches: Iterable[tuple[Tensor, Tensor, Tensor]],
    *,
    channels: int,
    group: dist.ProcessGroup | None = None,
) -> Scores:
    """Score disjoint batches on all members of an initialized CPU Gloo group.

    Each rank calls once, including ranks with no data. Predictions and targets
    are floating [batch, time, channels] CPU tensors. Integer lengths select
    right-padded prefixes. Channel order must agree across ranks. Invalid input
    on any rank causes a ValueError everywhere before the statistics reduction.
    Use IEEE gradual underflow. Subnormal valid inputs and values too small
    to square normally in float64 are rejected. Padding is always excluded.
    The caller owns process group initialization, lifetime and data partitioning.
    """
    status, count, sums = 0, 0, None
    local_error = None
    if type(channels) is not int or not 0 < channels <= _MAX_COUNT:
        status, channels = _CHANNELS, 0
    else:
        try:
            count, sums = _local_sums(batches, channels)
        except _Invalid as error:
            status = error.args[0]
        except Exception as error:  # noqa: BLE001 - any loader failure must reach the peers
            # Unpacking malformed batches and consuming a failing iterator can
            # both raise locally. Peers must still see a fixed-size header.
            status = _BATCH
            local_error = error

    header = torch.tensor([status, channels, count], dtype=torch.int64, device="cpu")
    headers = [torch.empty_like(header) for _ in range(dist.get_world_size(group))]
    dist.all_gather(headers, header, group=group)
    metadata = [item.tolist() for item in headers]
    for rank, (code, _, _) in enumerate(metadata):
        if code:
            raise ValueError(f"{_MESSAGES[code]} on rank {rank}") from (
                local_error if code == status else None
            )
    if any(width != channels for _, width, _ in metadata):
        raise ValueError("Channel count mismatch across ranks")
    total = sum(tokens for _, _, tokens in metadata)
    if total == 0:
        raise ValueError("No valid tokens")
    if total > _MAX_COUNT:
        raise ValueError("Global token count overflow")

    if sums is None:
        sums = torch.zeros((4, channels), dtype=torch.float64, device="cpu")
    dist.all_reduce(sums, op=dist.ReduceOp.SUM, group=group)
    if not sums.isfinite().all():
        raise ValueError("Global statistics overflow")
    xx, yy, xy, squared_error = sums
    if (xx <= 0).any() or (yy <= 0).any():
        raise ValueError("Zero global norm")
    # Avoid an overflowing norm product and a prematurely underflowing quotient.
    nx, ny = xx.sqrt(), yy.sqrt()
    cosine = xy / torch.minimum(nx, ny) / torch.maximum(nx, ny)
    mse = squared_error / total
    if not cosine.isfinite().all() or not mse.isfinite().all():
        raise ValueError("Global score overflow")
    if ((xy != 0) & (cosine == 0)).any():
        raise ValueError("Global cosine underflow")
    if ((squared_error > 0) & (mse == 0)).any():
        raise ValueError("Global MSE underflow")
    return Scores(total, tuple(cosine.tolist()), tuple(mse.tolist()))
