"""Recursive fitted values for fixed linear models on regularly spaced panels."""

from collections import deque
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from math import fsum, isfinite, sqrt, ulp
from statistics import pstdev
from sys import float_info

TIE_LIMIT = 32


@dataclass(frozen=True)
class Model:
    """Coefficients in standardized space. Rolling mean ends at lag one."""

    intercept: float
    lags: tuple[tuple[int, float], ...]
    rolling: tuple[int, float] | None = None
    difference: bool = False

    def __post_init__(self) -> None:
        if not self.lags or type(self.difference) is not bool:
            raise ValueError("provide lags and a boolean first-difference flag")
        terms = self.lags if self.rolling is None else (*self.lags, self.rolling)
        for width, weight in terms:
            if type(width) is not int or width < 1 or not isfinite(weight):
                raise ValueError("expected a positive integer width and finite weight")
        if not isfinite(self.intercept):
            raise ValueError("intercept must be finite")

    @property
    def width(self) -> int:
        return max(
            max(lag for lag, _ in self.lags), self.rolling[0] if self.rolling else 0
        )


@dataclass
class Work:
    """Logical inputs and outputs, not CPU instructions or memory traffic."""

    history_rows: int = 0
    scaler_rows: int = 0
    standardized_rows: int = 0
    model_steps: int = 0
    boundary_rows: int = 0


@dataclass(frozen=True)
class Forecast:
    series: str
    origin: int
    target: int
    value: float


class _OrderedMean:
    """CoreForecast 0.0.20 sums groups of four, then adds leftovers to lane 0."""

    def __init__(self) -> None:
        self.lanes = [0.0] * 4
        self.pending: list[float] = []

    def add(self, value: float, count: int) -> float:
        self.pending.append(value)
        if len(self.pending) == 4:
            for i, x in enumerate(self.pending):
                self.lanes[i] += x
            self.pending.clear()
        a, b, c, d = self.lanes
        for x in self.pending:
            a += x
        return ((a + b) + (c + d)) / count


def _boundary_scale(prefix: list[float], center: float, ordered: bool) -> float:
    if not ordered:
        return pstdev(prefix)
    # Match the order of the upstream second pass at the discontinuity.
    squares = _OrderedMean()
    for i, value in enumerate(prefix, start=1):
        diff = value - center
        variance = squares.add(diff * diff, i)
    return sqrt(variance)


def replay(
    panel: Mapping[str, Sequence[float]],
    model: Model,
    h: int,
    work: Work,
    *,
    core_mean: bool = False,
) -> Iterator[Forecast]:
    """Emit completed h-step targets. core_mean opts into upstream mean rounding."""
    if type(h) is not int or h < 2:
        raise ValueError("recursive fitted replay requires an integer h >= 2")
    width = model.width
    for uid, values in panel.items():
        if len(values) < width + model.difference + h:
            continue
        tail: deque[float] = deque(maxlen=width)
        prefix: list[float] = []
        ordered = _OrderedMean() if core_mean else None
        previous = None
        n = 0
        mean = m2 = 0.0
        for origin in range(len(values) - h):
            observed = float(values[origin])
            work.history_rows += 1
            if not isfinite(observed):
                raise ValueError(f"nonfinite observation for {uid!r} at {origin}")
            x = observed
            if model.difference:
                if previous is None:
                    previous = observed
                    continue
                x = observed - previous
                previous = observed

            # Welford's update, centered on the first sample to limit roundoff.
            if not n:
                base = x
            n += 1
            if n <= TIE_LIMIT:
                prefix.append(x)
            work.scaler_rows += 1
            delta = (x - base) - mean
            mean += delta / n
            m2 += delta * ((x - base) - mean)
            if not isfinite(m2):
                raise ValueError(f"unrepresentable variance for {uid!r} at {origin}")
            center = base + mean
            variance = m2 / n
            if ordered is not None:
                center = ordered.add(x, n)
                # E[(X-c)^2] = Var(X) + (E[X]-c)^2. Keep the shifted
                # mean split, since base + mean may erase a sub-ulp change.
                shift = (base - center) + mean
                variance += shift * shift
                if not isfinite(variance):
                    raise ValueError(f"unrepresentable ordered mean for {uid!r}")
            tail.append(x)
            if len(tail) < width:
                continue

            # A new scale changes *all* the lags, including older observations.
            scale = sqrt(variance)
            # A rounding error here can change the effective scale by one.
            # Bound the exceptional work even for adversarial constant streams.
            if abs(scale - float_info.epsilon) <= 8 * n * ulp(float_info.epsilon):
                if n > TIE_LIMIT:
                    raise ValueError(
                        "ambiguous scale near epsilon, use full recomputation"
                    )
                scale = _boundary_scale(prefix, center, ordered is not None)
                work.boundary_rows += n
            if scale < float_info.epsilon:
                scale = 1.0
            z = [(v - center) / scale for v in tail]
            work.standardized_rows += len(z)
            level = observed
            for _ in range(h):
                out = model.intercept + fsum(w * z[-k] for k, w in model.lags)
                if model.rolling is not None:
                    window, weight = model.rolling
                    out += weight * (fsum(z[-window:]) / window)
                z.append(out)  # Recursive values never enter the observation state.
                raw = out * scale + center
                level = level + raw if model.difference else raw
                if not isfinite(level):
                    raise ValueError(f"nonfinite prediction for {uid!r} at {origin}")
                work.model_steps += 1
            yield Forecast(uid, origin, origin + h, level)
