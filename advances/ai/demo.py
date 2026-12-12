"""Three local Gloo ranks. Use --full for the 24-model replay or --json for the receipt."""

import argparse
import hashlib
import json
import math
import os
import platform
import subprocess
import sys
import time
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import torch
import torch.distributed as dist

import replay
from distributed_scores import distributed_scores

ROOT = Path(__file__).resolve().parent
DEADLINE = 60
TIMEOUT = 15
PEER_TIMEOUT = 2


def baselines(batches: list[replay.Batch]) -> dict:
    """Compare averaging local scores with weighting those scores by valid tokens."""
    local = replay.dense_reference(batches)
    values = torch.zeros((2, 3), dtype=torch.float64)
    if local:
        average = [sum(local[k]) / len(local[k]) for k in ("cosine", "mse")]
        values[0] = torch.tensor([*average, 1], dtype=torch.float64)
        values[1] = values[0] * local["valid_tokens"]
    dist.all_reduce(values, op=dist.ReduceOp.SUM)
    return {
        method: {"cosine": c / n, "mse": m / n}
        for method, (c, m, n) in zip(("rank_mean", "token_weighted"), values.tolist(), strict=True)
    }


def controls(rank: int) -> dict:
    """A single malformed shard must cause a coordinated failure, then permit reuse."""
    one = torch.ones(1, 1, 1)
    good = [(one, one, torch.tensor([1]))]

    def broken():
        yield from good
        raise RuntimeError("Interrupted data source")

    errors = {}
    for label, invalid, message in [
        ("all_empty", [], "No valid tokens"),
        ("invalid_length", [(one, one, torch.tensor([2]))], "Invalid lengths on rank 1"),
        ("nan", [(one * math.nan, one, torch.tensor([1]))], "Nonfinite valid data on rank 1"),
        ("iterator", broken(), "Invalid batch on rank 1"),
        ("width", [], "Channel count mismatch across ranks"),
        ("zero_norm", [(one * 0, one, torch.tensor([1]))], "Zero global norm"),
    ]:
        data = invalid if rank == 1 or label in ("all_empty", "zero_norm") else good
        try:
            distributed_scores(data, channels=2 if label == "width" and rank == 1 else 1)
        except ValueError as exc:
            if message not in str(exc):
                raise
            errors[label] = str(exc)
        else:
            raise ValueError(f"Rank {rank} accepted bad input {label}")

    # Rank 0 has zero prediction norm, rank 1 zero target norm and rank 2 only padding.
    x = one if rank == 1 else one * 0
    y = one if rank == 0 else one * 0
    n = torch.tensor([int(rank != 2)])
    score = distributed_scores([(x, y, n)], channels=1)
    if (score.valid_tokens, score.cosine, score.mse) != (2, (0.0,), (1.0,)):
        raise ValueError("Valid global score after bad shards failed")
    # Split the large norm and the small nonzero dot product across ranks.
    a, b = [(1e154, 0.0), (2e-154, 2e-154), (0.0, 0.0)][rank]
    extreme = {}
    for order, pair in (("xy", (a, b)), ("yx", (b, a))):
        left, right = torch.tensor(pair, dtype=torch.float64).reshape(2, 1, 1, 1)
        result = distributed_scores([(left, right, n)], channels=1)
        value = result.cosine[0]
        if result.valid_tokens != 2 or value <= 0 or not math.isclose(value, 2e-308, rel_tol=1e-14):
            raise ValueError(f"Extreme cosine failed for {order}: {value}")
        extreme[order] = value
    return {"rejected": errors, "reused_group": asdict(score), "extreme_cosine": extreme}


def absent_peer(rank: int) -> str:
    """Deliberately skip one collective on a disposable group, never on the main group."""
    isolated = dist.new_group(backend="gloo", timeout=timedelta(seconds=PEER_TIMEOUT))
    dist.barrier()
    result = "withheld"
    try:
        if rank != 2:
            try:
                distributed_scores([], channels=1, group=isolated)
            except RuntimeError as exc:
                if "timeout" not in str(exc).lower() and "timed out" not in str(exc).lower():
                    raise
                result = "timed out"
            else:
                raise ValueError("Collective completed without its third participant")
        dist.barrier()
    finally:
        dist.destroy_process_group(isolated)
    return result


def worker(work: Path, rank: int) -> None:
    torch.set_num_threads(1)
    jobs = torch.load(work / f"shard-{rank}.pt", weights_only=True)
    # FileStore takes a real path, including any spaces in the checkout.
    store = dist.FileStore(str(work / "rendezvous"), replay.WORLD)
    dist.init_process_group(
        "gloo",
        store=store,
        rank=rank,
        world_size=replay.WORLD,
        timeout=timedelta(seconds=TIMEOUT),
    )
    try:
        results = {}
        for key, model, channels, batches in jobs:
            pooled = distributed_scores(batches, channels=channels)
            results.setdefault(key, {})[model] = {
                "pooled": asdict(pooled),
                **baselines(batches),
            }
        report = {"scores": results, **controls(rank), "absent_peer": absent_peer(rank)}
        (work / f"rank-{rank}.json").write_text(json.dumps(report, allow_nan=False))
    finally:
        dist.destroy_process_group()


def wait_for_workers(children: list[subprocess.Popen], deadline: float) -> None:
    """All workers share one wall-clock deadline. Reap peers on error or interruption."""
    try:
        while True:
            statuses = [p.poll() for p in children]
            if any(status not in (None, 0) for status in statuses):
                raise RuntimeError(f"Worker exits {statuses}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Gloo worker deadline exceeded")
            if None not in statuses:
                return
            time.sleep(min(0.05, remaining))
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
        for child in children:
            child.wait(timeout=5)


def launch(work: Path, jobs: list[list[replay.Job]]) -> list[dict]:
    for rank, shard in enumerate(jobs):
        torch.save(shard, work / f"shard-{rank}.pt")
    interface = "lo0" if sys.platform == "darwin" else "lo"
    env = dict(os.environ, GLOO_SOCKET_IFNAME=interface, TMPDIR=str(work), OMP_NUM_THREADS="1")
    children = []
    deadline = time.monotonic() + DEADLINE
    try:
        for rank in range(replay.WORLD):
            with (work / f"worker-{rank}.log").open("w") as log:
                children.append(
                    subprocess.Popen(
                        [
                            sys.executable,
                            "-B",
                            str(ROOT / "demo.py"),
                            "--worker",
                            str(work),
                            str(rank),
                        ],
                        env=env,
                        cwd=work,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )
                )
        wait_for_workers(children, deadline)
    except BaseException:
        for child in children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
        for log in sorted(work.glob("worker-*.log")):
            print(log.name, log.read_text()[-1800:], file=sys.stderr)
        raise
    return [json.loads((work / f"rank-{i}.json").read_text()) for i in range(replay.WORLD)]


def check(cases: dict, reports: list[dict], full: bool) -> dict:
    if len(reports) != replay.WORLD:
        raise ValueError("Expected three rank reports")
    outcomes = [report["absent_peer"] for report in reports]
    if outcomes != ["timed out", "timed out", "withheld"]:
        raise ValueError(f"Missing peer did not time out as expected: {outcomes}")
    first = reports[0]
    for report in reports:
        if any(
            report[k] != first[k] for k in ("scores", "rejected", "reused_group", "extreme_cosine")
        ):
            raise ValueError("Ranks disagree")
    if first["scores"].keys() != cases.keys():
        raise ValueError("Workload mismatch")
    checked = {key: replay.verify_case(case, first["scores"][key]) for key, case in cases.items()}
    expected_counts = {"tiny_1_2_0": [1, 9, 0], "tiny_2_1_0": [5, 5, 0]}
    if full:
        expected_counts.update(
            {
                "neural_1_20_0": [246, 3432, 0],
                "neural_7_7_7": [1330, 1223, 1125],
                "neural_0_0_21": [0, 0, 3678],
            }
        )
    if {k: row["rank_tokens"] for k, row in checked.items()} != expected_counts:
        raise ValueError("Partition or token count changed")
    if len(first["rejected"]) != 6:
        raise ValueError("Incomplete coordinated rejection controls")
    tiny = checked["tiny_1_2_0"]
    for method, expected in [
        ("rank_mean", ("B", "C")),
        ("token_weighted", ("A", "C")),
        ("pooled", ("A", "A")),
    ]:
        if tuple(tiny[k][method]["winner"] for k in ("mse", "cosine")) != expected:
            raise ValueError(f"Unexpected {method} winners")
    return {
        "backend": "gloo",
        "ranks": len(reports),
        "torch": torch.__version__,
        "python": platform.python_version(),
        "system": platform.system(),
        "worker_deadline_seconds": DEADLINE,
        "group_timeout_seconds": TIMEOUT,
        "absent_peer_timeout_seconds": PEER_TIMEOUT,
        "absent_peer": outcomes,
        "rejected_on_all_ranks": first["rejected"],
        "reused_group": first["reused_group"],
        "extreme_cosine": first["extreme_cosine"],
        "cases": checked,
    }


def run(full: bool = False) -> dict:
    if not dist.is_available() or not dist.is_gloo_available():
        raise RuntimeError("This replay requires a PyTorch build with CPU Gloo")
    torch.set_num_threads(1)
    files = ["demo.py", "replay.py", "distributed_scores.py"]
    if full:
        files.extend(["../../projects/ai/experiment.py", "../../projects/ai/masked_metrics.py"])
    digests = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in files}
    cases, jobs = replay.prepare(full)
    with TemporaryDirectory(prefix="prefix-scores-") as directory:
        result = check(cases, launch(Path(directory).resolve(), jobs), full)
    result["source_sha256"] = digests
    return result


def show(report: dict) -> None:
    demo = report["cases"]["tiny_1_2_0"]
    print("Valid tokens by rank: 1 / 9 / 0. Same ten targets, three candidates.")
    print("Method                 MSE winner    Cosine winner")
    for method in ("rank_mean", "token_weighted", "pooled"):
        mse, cos = (demo[k][method] for k in ("mse", "cosine"))
        print(
            f"{method:22} {mse['winner']}  {min(mse['scores'].values()):.3f}      "
            f"{cos['winner']}  {max(cos['scores'].values()):.3f}"
        )
    for key, case in report["cases"].items():
        metric = case["cosine"]
        print(
            f"{key}  tokens {case['rank_tokens']}  cosine pairs changed vs reference "
            f"{len(metric['rank_mean']['changed'])} -> {len(metric['pooled']['changed'])}"
            f" of {metric['pooled']['pairs']}"
        )
    print("PASS all ranks agree, six errors rejected, group reused, two missing-peer timeouts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", nargs=2, help=argparse.SUPPRESS)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.worker:
        worker(Path(args.worker[0]), int(args.worker[1]))
    else:
        receipt = run(args.full)
        if args.json:
            print(json.dumps(receipt, indent=2, allow_nan=False))
        else:
            show(receipt)
