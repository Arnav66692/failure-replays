"""Reproduce the frozen variable-length model selection experiment."""

import argparse
import csv
import hashlib
import itertools
import json
import platform
from dataclasses import asdict, dataclass
from pathlib import Path

import torch
from torch import Tensor, nn
from torch.nn import functional as F

from masked_metrics import StreamingScores, masked_mse

ROOT = Path(__file__).resolve().parent
PLAN_HASH = "cd2e537d5cfd3b2bfa7e61341150f83072de5607a7c3f08800404d65982e7d8a"
SEEDS = range(24)
TRAIN_SEED, TEST_SEED = 2026121101, 2026121102
BATCH, TIME, CHANNELS = 12, 48, 8
CPU_LIMIT, ACCELERATOR_LIMIT = 1e-10, 2e-5


@dataclass(frozen=True)
class Batch:
    values: Tensor
    target: Tensor
    lengths: Tensor

    def to(self, device: str) -> "Batch":
        return Batch(self.values.to(device), self.target.to(device), self.lengths.to(device))


def dataset(seed: int, count: int) -> list[Batch]:
    generator = torch.Generator(device="cpu").manual_seed(seed)
    batches = []
    for _ in range(count):
        lengths = torch.randint(1, TIME + 1, (BATCH,), generator=generator)
        raw = torch.randn(BATCH, TIME + 1, CHANNELS, generator=generator)
        previous, current = raw[:, :-1], raw[:, 1:]
        y = torch.tanh(
            0.65 * current + 0.35 * previous
            + 0.20 * previous.roll(1, -1) * current.roll(-1, -1)
        )
        batches.append(Batch(torch.cat([previous, current], dim=-1), y, lengths))
    return batches


def train(seed: int, batches: list[Batch], held_out: list[Batch]) -> tuple[list[Batch], list]:
    torch.manual_seed(seed)
    model = nn.Sequential(nn.Linear(16, 32), nn.Tanh(), nn.Linear(32, 8))
    optimizer = torch.optim.AdamW(model.parameters(), lr=0.003)
    losses = []
    for b in batches:
        optimizer.zero_grad()
        loss = masked_mse(model(b.values), b.target, b.lengths)
        loss.backward()
        optimizer.step()
        losses.append(loss.item())
    model.eval()
    with torch.no_grad():
        predictions = [Batch(model(b.values), b.target, b.lengths) for b in held_out]
    return predictions, losses


def direct(batches: list[Batch], *, include_padding: bool = False) -> dict:
    """Independent CPU oracle. No reduction or masking code from the library."""
    def collect(field: str) -> Tensor:
        parts = []
        for batch in batches:
            data = getattr(batch, field)
            if include_padding:
                parts.append(data.flatten(0, 1))
            else:
                parts.extend(row[:n] for row, n in zip(data, batch.lengths.tolist(), strict=True))
        return torch.cat(parts).cpu().double()

    prediction, target = collect("values"), collect("target")
    if prediction.size(0) == 0:
        raise ValueError("No valid tokens")
    if not torch.isfinite(prediction).all() or not torch.isfinite(target).all():
        raise ValueError("Nonfinite reference input")
    for data in (prediction, target):
        if (torch.linalg.vector_norm(data, dim=0) == 0).any():
            raise ValueError("Undefined reference cosine")
    cosine = F.cosine_similarity(prediction, target, dim=0, eps=0.0)
    mse = F.mse_loss(prediction, target, reduction="none").mean(dim=0)
    return {
        "valid_tokens": prediction.size(0),
        "cosine": cosine.tolist(), "mse": mse.tolist(),
        "mean_cosine": cosine.mean().item(),
    }


def poison(batch: Batch) -> Batch:
    steps = torch.arange(batch.values.size(1), device=batch.values.device)
    mask = steps[None, :] >= batch.lengths[:, None]
    infinity = torch.where(steps % 2 == 0, float("inf"), -float("inf"))
    return Batch(
        batch.values.masked_fill(mask[..., None], float("nan")),
        torch.where(mask[..., None], infinity[None, :, None], batch.target),
        batch.lengths,
    )


def replay(batches: list[Batch], device: str) -> dict:
    """Replay identical predictions with independent streaming and merge paths."""
    stream, merged, poisoned = StreamingScores(), StreamingScores(), StreamingScores()
    workers = [StreamingScores() for _ in range(3)]
    for index, source in enumerate(batches):
        b = source.to(device)
        stream.update(b.values, b.target, b.lengths)
        workers[index % 3].update(b.values, b.target, b.lengths)
        bad = poison(b)
        poisoned.update(bad.values, bad.target, bad.lengths)
    for worker in workers:
        merged.merge(worker)
    paths = {"stream": stream, "merge": merged, "poison": poisoned}
    scores = {}
    for path, accumulator in paths.items():
        score = accumulator.compute()
        scores[f"{device}_{path}"] = {**asdict(score), "mean_cosine": score.mean_cosine}
    return scores


def evaluate(batches: list[Batch], devices: list[str]) -> dict:
    scores = {"oracle": direct(batches), "baseline": direct(batches, include_padding=True)}
    for device in devices:
        scores.update(replay(batches, device))
    return scores


def positive_control(devices: list[str]) -> dict:
    target, lengths = torch.ones(1, 8, 1), torch.tensor([2])
    a, b = target.clone(), target.clone()
    a[:, 2:] = -1
    b[:, 0] = -1
    scores = {
        name: evaluate([Batch(x, target, lengths)], devices)
        for name, x in (("A", a), ("B", b))
    }
    winners = {}
    for method in scores["A"]:
        delta = scores["A"][method]["mean_cosine"] - scores["B"][method]["mean_cosine"]
        winners[method] = "A" if delta > 0 else "B" if delta < 0 else "tie"
    passed = all(winner == ("B" if method == "baseline" else "A")
                 for method, winner in winners.items())
    return {"candidates": scores, "winners": winners, "passed": passed}


def compare(rows: list[dict]) -> tuple[dict, list]:
    """Keep the signed score difference for every seed pair, including ties."""
    names = list(rows[0]["scores"])
    pairs = []
    for a, b in itertools.combinations(rows, 2):
        margins = {name: a["scores"][name]["mean_cosine"] - b["scores"][name]["mean_cosine"]
                   for name in names}
        pairs.append({"a": a["seed"], "b": b["seed"], "a_minus_b": margins})

    report = {}
    for name in names:
        ordered = sorted(rows, key=lambda row: (-row["scores"][name]["mean_cosine"], row["seed"]))
        deltas = [(p["a_minus_b"]["oracle"], p["a_minus_b"][name]) for p in pairs]
        discordant = sum((a > 0 > b) or (a < 0 < b) for a, b in deltas)
        new_ties = sum(a != 0 and b == 0 for a, b in deltas)
        broken_ties = sum(a == 0 and b != 0 for a, b in deltas)
        matches = [(r["scores"]["oracle"], r["scores"][name]) for r in rows]
        counts_match = all(a["valid_tokens"] == b["valid_tokens"] for a, b in matches)
        errors = {
            field: max(abs(x - y) for a, b in matches
                       for x, y in zip(a[field], b[field], strict=True))
            for field in ("cosine", "mse")
        }
        report[name] = {
            "winner": ordered[0]["seed"], "order": [r["seed"] for r in ordered],
            "pairs": len(pairs), "discordant": discordant,
            "ties": sum(b == 0 for _, b in deltas),
            "new_ties": new_ties, "broken_ties": broken_ties,
            "token_counts_match_oracle": counts_match,
            "max_abs_error": errors,
        }
        if name not in ("oracle", "baseline"):
            limit = CPU_LIMIT if name.startswith("cpu_") else ACCELERATOR_LIMIT
            report[name]["limit"] = limit
            report[name]["passed"] = (
                counts_match and max(errors.values()) <= limit
                and discordant == new_ties == broken_ties == 0
            )
    return report, pairs


def describe(seed: int, batches: list[Batch]) -> dict:
    counts = [b.lengths.sum().item() for b in batches]
    return {
        "seed": seed, "batches": len(batches), "valid_tokens": sum(counts),
        "slots": BATCH * TIME * len(batches), "tokens_per_batch": counts,
        "lengths": [b.lengths.tolist() for b in batches],
    }


def run() -> dict:
    files = ["PLAN.md", "PROTOCOL.md", "masked_metrics.py", "experiment.py"]
    hashes = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in files}
    if hashes["PLAN.md"] != PLAN_HASH:
        raise ValueError("The frozen plan changed. Check the experiment inputs.")
    torch.set_num_threads(1)
    available = {"cpu": True, "mps": torch.backends.mps.is_available(),
                 "cuda": torch.cuda.is_available()}
    devices = [name for name, enabled in available.items() if enabled]
    train_batches, held_out = dataset(TRAIN_SEED, 24), dataset(TEST_SEED, 12)
    control = positive_control(devices)
    rows = []
    for seed in SEEDS:
        predictions, losses = train(seed, train_batches, held_out)
        scores = evaluate(predictions, devices)
        rows.append({"seed": seed, "training_mse": losses, "scores": scores})
    methods, pairs = compare(rows)
    passed = control["passed"] and all(
        m["passed"] for name, m in methods.items() if name not in ("oracle", "baseline")
    )
    return {
        "schema_version": 1, "source_sha256": hashes,
        "environment": {
            "python": platform.python_version(), "torch": torch.__version__,
            "platform": platform.platform(), "threads": torch.get_num_threads(),
            "available": available, "training_device": "cpu",
        },
        "training": describe(TRAIN_SEED, train_batches), "held_out": describe(TEST_SEED, held_out),
        "control": control, "methods": methods, "models": rows, "comparisons": pairs,
        "passed": passed,
    }


def save(result: dict, destination: Path) -> None:
    payload = json.dumps(result, indent=2, allow_nan=False) + "\n"
    destination.mkdir(parents=True, exist_ok=False)
    with (destination / "results.json").open("x", encoding="utf-8") as f:
        f.write(payload)
    with (destination / "rankings.csv").open("x", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        names = list(result["methods"])
        writer.writerow(["seed", "oracle_rank", "baseline_rank", *names])
        for row in result["models"]:
            ranks = [result["methods"][m]["order"].index(row["seed"]) + 1
                     for m in ("oracle", "baseline")]
            writer.writerow([row["seed"], *ranks, *(row["scores"][m]["mean_cosine"] for m in names)])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New directory for results and rankings")
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error("--output must be a new directory")
    result = run()
    save(result, args.output)
    held = result["held_out"]
    print(f"{len(result['models'])} models, {held['valid_tokens']}/{held['slots']} held-out tokens")
    print("method        winner  flipped   ties     max |Δcos|      max |ΔMSE|")
    for name, m in result["methods"].items():
        err = m["max_abs_error"]
        print(f"{name:<13} {m['winner']:>6}  {m['discordant']:>7}  {m['ties']:>5}  "
              f"{err['cosine']:>13.6g}  {err['mse']:>13.6g}")
    print("Control winners", result["control"]["winners"])
    print("Experiment", "PASS" if result["passed"] else "FAIL")
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
