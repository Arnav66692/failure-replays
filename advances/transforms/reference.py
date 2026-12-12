"""Slow independent check. Rebuild each prefix and recurse in original units."""

from collections.abc import Iterator, Mapping, Sequence
from itertools import pairwise
from math import fsum
from statistics import fmean, pstdev
from sys import float_info

from replay import Forecast, Model, Work


def recompute(
    panel: Mapping[str, Sequence[float]],
    model: Model,
    h: int,
    work: Work,
    *,
    freeze: bool = False,
) -> Iterator[Forecast]:
    """freeze=True deliberately keeps the first origin's location and scale."""
    required = max(lag for lag, _ in model.lags)
    coefficients = [w for _, w in model.lags]
    if model.rolling:
        required = max(required, model.rolling[0])
        coefficients.append(model.rolling[1])
    for uid, values in panel.items():
        first_target = required + int(model.difference) + h - 1
        for target in range(first_target, len(values)):
            end = target - h + 1
            history = list(values[:end])
            work.history_rows += len(history)
            if model.difference:
                samples = [b - a for a, b in pairwise(history)]
            else:
                samples = history.copy()
            if not freeze or target == first_target:
                work.scaler_rows += len(samples)
                mean, sigma = fmean(samples), pstdev(samples)
                if sigma < float_info.epsilon:
                    sigma = 1.0
            # Eliminate standardization algebraically. Unlike the online path,
            # only raw values (or raw changes) are used for recursive lags.
            offset = sigma * model.intercept + (1 - fsum(coefficients)) * mean
            for _ in range(h):
                terms = [weight * samples[-lag] for lag, weight in model.lags]
                if model.rolling:
                    window, weight = model.rolling
                    terms.append(weight * fmean(samples[-window:]))
                change = fsum([offset, *terms])
                history.append(history[-1] + change if model.difference else change)
                samples.append(change)
                work.model_steps += 1
            yield Forecast(uid, end - 1, target, history[-1])
