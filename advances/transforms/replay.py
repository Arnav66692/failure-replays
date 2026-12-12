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


class RunningScale:
    """A prefix's moments, advanced only by observed transformed samples."""

    def __init__(self, *, core_mean: bool = False) -> None:
        self.ordered = _OrderedMean() if core_mean else None
        self.prefix: list[float] = []
        self.n = 0
        self.mean = self.m2 = self.base = self.center = self.variance = 0.0

    def add(self, x: float) -> None:
        # Welford's update, centered on the first sample to limit roundoff.
        if not self.n:
            self.base = x
        self.n += 1
        if self.n <= TIE_LIMIT:
            self.prefix.append(x)
        delta = (x - self.base) - self.mean
        self.mean += delta / self.n
        self.m2 += delta * ((x - self.base) - self.mean)
        self.center = self.base + self.mean
        self.variance = self.m2 / self.n
        if self.ordered is not None:
            self.center = self.ordered.add(x, self.n)
            # E[(X-c)^2] = Var(X) + (E[X]-c)^2. Keep the shifted
            # mean split, since base + mean may erase a sub-ulp change.
            shift = (self.base - self.center) + self.mean
            self.variance += shift * shift
        if not isfinite(self.variance):
            raise ValueError("unrepresentable variance")

    def parameters(self, work: Work) -> tuple[float, float]:
        if not self.n:
            raise ValueError("scaling requires a nonempty prefix")
        scale = sqrt(self.variance)
        # Bound exceptional work at the discontinuity in the unit-scale rule.
        if abs(scale - float_info.epsilon) <= 8 * self.n * ulp(float_info.epsilon):
            if self.n > TIE_LIMIT:
                raise ValueError("ambiguous scale near epsilon, use full recomputation")
            scale = _boundary_scale(self.prefix, self.center, self.ordered is not None)
            work.boundary_rows += self.n
        return self.center, 1.0 if scale < float_info.epsilon else scale


def recursive_path(
    model: Model,
    h: int,
    tail: Sequence[float],
    level: float,
    center: float,
    scale: float,
    work: Work,
) -> list[float]:
    """Use one origin's raw lag buffer and fixed scale to produce the entire path."""
    if type(h) is not int or h < 1 or len(tail) < model.width:
        raise ValueError("expected a positive horizon and sufficient lag history")
    if not isfinite(scale) or scale <= 0:
        raise ValueError("expected a finite, positive scale")
    z = [(v - center) / scale for v in tail]
    work.standardized_rows += len(z)
    path = []
    for _ in range(h):
        out = model.intercept + fsum(w * z[-k] for k, w in model.lags)
        if model.rolling is not None:
            window, weight = model.rolling
            out += weight * (fsum(z[-window:]) / window)
        z.append(out)
        raw = out * scale + center
        level = level + raw if model.difference else raw
        if not isfinite(level):
            raise ValueError("nonfinite recursive prediction")
        path.append(level)
        work.model_steps += 1
    return path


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
        moments = RunningScale(core_mean=core_mean)
        previous = None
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
            moments.add(x)
            work.scaler_rows += 1
            tail.append(x)
            if len(tail) < width:
                continue
            center, scale = moments.parameters(work)
            path = recursive_path(model, h, tail, observed, center, scale, work)
            yield Forecast(uid, origin, origin + h, path[-1])
