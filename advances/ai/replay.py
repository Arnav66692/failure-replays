"""Disjoint evaluation shards, independent reference and model-selection checks."""

import itertools
import math
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

import torch
from torch.nn import functional as F

Batch = tuple[torch.Tensor, torch.Tensor, torch.Tensor]
Candidate = tuple[str, list[Batch], dict | None]
Job = tuple[str, str, int, list[Batch]]

LIMIT = 1e-10
WORLD = 3
ORIGINAL = Path(__file__).resolve().parents[2] / "projects" / "ai"


def tiny() -> Iterator[Candidate]:
    """Three candidates on ten targets, packed into three partially empty batches."""
    for name, values in {
        "A": [-1] + [1] * 9,
        "B": [1] + [-1] * 3 + [1] * 6,
        "C": [10] + [1] * 9,
    }.items():
        cursor, batches = 0, []
        for lengths in ([1, 0], [4, 0], [2, 3]):
            x = torch.full((2, 4, 1), math.nan)
            y = torch.full_like(x, math.inf)
            for i, n in enumerate(lengths):
                x[i, :n, 0] = torch.tensor(values[cursor : cursor + n])
                y[i, :n] = 1
                cursor += n
            batches.append((x, y, torch.tensor(lengths)))
        yield name, batches, dense_reference(batches)


def neural() -> Iterator[Candidate]:
    """Train once in the parent with the existing recipe, then poison only padding."""
    sys.path.insert(0, str(ORIGINAL))
    try:
        import experiment
    finally:
        sys.path.pop(0)

    train = experiment.dataset(2026121101, 24)
    held = experiment.dataset(2026121103, 12)
    for seed in range(24):
        predictions, losses = experiment.train(seed, train, held)
        if len(losses) != 24 or not all(math.isfinite(loss) for loss in losses):
            raise ValueError(f"Incomplete training for seed {seed}")
        # Score the original 12 batches before either poisoning or repartitioning.
        oracle = dense_reference((b.values, b.target, b.lengths) for b in predictions)
        evaluation = [experiment.poison(batch) for batch in predictions]
        fields = [
            torch.cat([getattr(batch, field) for batch in evaluation]).split(7)
            for field in ("values", "target", "lengths")
        ]
        # Avoid serializing the backing storage of other ranks' slices.
        batches = [tuple(t.clone() for t in row) for row in zip(*fields, strict=True)]
        if [len(x) for x, _, _ in batches] != [7] * 20 + [4]:
            raise ValueError("Unexpected held-out chunk boundaries")
        yield str(seed), batches, oracle


def dense_reference(batches: Iterable[Batch]) -> dict | None:
    """Slice and concatenate prefixes in float64, independently of the distributed sums."""
    parts_x, parts_y = [], []
    for x, y, lengths in batches:
        for a, b, length in zip(x, y, lengths.tolist(), strict=True):
            if length:
                parts_x.append(a[:length])
                parts_y.append(b[:length])
    if not parts_x:
        return None
    x, y = torch.cat(parts_x).double(), torch.cat(parts_y).double()
    return {
        "valid_tokens": len(x),
        "cosine": F.cosine_similarity(x, y, dim=0, eps=0.0).tolist(),
        "mse": F.mse_loss(x, y, reduction="none").mean(0).tolist(),
    }


def prepare(full: bool) -> tuple[dict, list[list[Job]]]:
    """Make per-rank inputs and keep the unpartitioned reference only in the parent."""
    workloads = [("tiny", tiny(), [(1, 2, 0), (2, 1, 0)], 10, 3)]
    if full:
        workloads.append(("neural", neural(), [(1, 20, 0), (7, 7, 7), (0, 0, 21)], 3678, 24))
    jobs = [[] for _ in range(WORLD)]
    cases = {}
    for name, candidates, layouts, expected, models in workloads:
        for model, batches, oracle in candidates:
            if not oracle or oracle["valid_tokens"] != expected:
                raise ValueError(f"Wrong reference length for {name} {model}")
            for layout in layouts:
                key = name + "_" + "_".join(map(str, layout))
                if sum(layout) != len(batches):
                    raise ValueError(f"Incomplete partition {key}")
                bounds = list(itertools.accumulate(layout, initial=0))
                counts = []
                for rank, (a, b) in enumerate(itertools.pairwise(bounds)):
                    local = batches[a:b]
                    jobs[rank].append((key, model, len(oracle["mse"]), local))
                    counts.append(sum(int(n.sum()) for _, _, n in local))
                case = cases.setdefault(key, {"counts": counts, "oracle": {}, "models": models})
                if case["counts"] != counts or sum(counts) != expected:
                    raise ValueError(f"Token coverage changed for {key} {model}")
                case["oracle"][model] = oracle
    return cases, jobs


def comparison(reference: dict, values: dict, metric: str) -> dict:
    def sign(delta):
        return (delta > 0) - (delta < 0)

    changed = []
    for a, b in itertools.combinations(reference, 2):
        if sign(values[a] - values[b]) != sign(reference[a] - reference[b]):
            changed.append([a, b])
    best = max if metric == "cosine" else min
    return {
        "winner": best(values, key=values.get),
        "pairs": math.comb(len(values), 2),
        "changed": changed,
        "scores": values,
    }


def verify_case(case: dict, rows: dict) -> dict:
    """Check channels before averaging, then check every unrounded pair including ties."""
    oracle = case["oracle"]
    if len(oracle) != case["models"] or rows.keys() != oracle.keys():
        raise ValueError("Candidate set changed")
    report = {"rank_tokens": case["counts"]}
    for metric in ("cosine", "mse"):
        actual, reference, naive, weighted = {}, {}, {}, {}
        maximum = 0.0
        for name, expected in oracle.items():
            row = rows[name]
            score = row["pooled"]
            if score["valid_tokens"] != expected["valid_tokens"]:
                raise ValueError(f"Missing tokens for {name}")
            for x, y in zip(score[metric], expected[metric], strict=True):
                error = abs(x - y)
                if not math.isfinite(error) or error > LIMIT:
                    raise ValueError(f"Channel mismatch for {name} {metric}: {error}")
                maximum = max(maximum, error)
            actual[name] = sum(score[metric]) / len(score[metric])
            reference[name] = sum(expected[metric]) / len(expected[metric])
            naive[name] = row["rank_mean"][metric]
            weighted[name] = row["token_weighted"][metric]
            if not math.isfinite(naive[name]) or not math.isfinite(weighted[name]):
                raise ValueError("Nonfinite control")
            if metric == "mse" and abs(weighted[name] - reference[name]) > LIMIT:
                raise ValueError("Weighted local MSE failed its positive control")
        pooled = comparison(reference, actual, metric)
        if pooled["changed"]:
            raise ValueError(f"Changed {metric} pairs: {pooled['changed']}")
        report[metric] = {
            "reference": reference,
            "rank_mean": comparison(reference, naive, metric),
            "token_weighted": comparison(reference, weighted, metric),
            "pooled": pooled,
            "max_channel_error": maximum,
        }
    return report
