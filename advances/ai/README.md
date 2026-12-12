# Three workers, two wrong winners

I split ten targets across three PyTorch workers. One worker saw a single valid token, another saw nine, and the third had no data. Averaging local scores picked **B for mean squared error and C for cosine**. Scoring all ten tokens together picked **A for both**.

I fixed the reduction order. Each worker sends sums and a token count. The group divides after combining them. Weighting local scores by count fixes MSE alone. C scored a perfect local cosine on both workers, so no weighting can recover its global cosine of 0.57549.

[Scorer](distributed_scores.py) · [Test protocol](PROTOCOL.md) · [Derivation and prior art](RESEARCH.md) · [Per-model results](results.json)

## Reproduce

From `advances/ai`, use Python 3.12 and PyTorch with CPU Gloo. The demo starts three processes on the loopback interface. No GPU or external dataset is required.

```sh
work="$(mktemp -d)"
python3.12 -m venv "$work/venv"
py="$work/venv/bin/python"
"$py" -m pip install torch==2.15.0
"$py" -B demo.py
"$py" -B -m unittest discover -v
"$py" -B demo.py --full --json > "$work/report.json"
```

On Linux x86-64, append `--index-url https://download.pytorch.org/whl/cpu` to the install command for the CPU wheel. The full run uses the [training recipe](../../projects/ai/experiment.py) and [masked loss](../../projects/ai/masked_metrics.py) in this repository. I recorded the numbers below with Python 3.12.13 and PyTorch 2.15.0 on macOS.

## Measured results

The targets are all +1. A gets the first sign wrong, B gets signs 2 through 4 wrong, and C predicts 10 on the first token. Every other prediction is +1.

| Reduction with 1 / 9 / 0 tokens | Lowest MSE | Highest cosine |
|---|---:|---:|
| Average the active workers | B · 0.6667 | C · 1.0000 |
| Weight local scores by valid count | A · 0.4000 | C · 1.0000 |
| Pool sums before dividing | A · 0.4000 | A · 0.8000 |
| Score concatenated tokens directly | A · 0.4000 | A · 0.8000 |

Splitting the same data 5 / 5 / 0 removes the MSE reversal. The local cosine still favors C.

I trained 24 synthetic networks for 24 CPU updates each. I used a separate held-out split, replaced padding with nonfinite values and divided the same 3,678 valid tokens three ways. Each score produces 276 model pairs. A changed tie counts as a disagreement.

| Valid tokens by worker | Wrong cosine pairs before | Wrong MSE pairs before | Wrong pairs after, cosine / MSE |
|---|---:|---:|---:|
| 246 / 3,432 / 0 | 5 | 4 | 0 / 0 |
| 1,330 / 1,223 / 1,125 | 0 | 1 | 0 / 0 |
| 0 / 0 / 3,678 | 0 | 0 | 0 / 0 |

Seed 22 still won both neural metrics under every rule. Only the ten-token example changed the winner. Across 1,656 neural pair comparisons, the pooled scores agreed with an independent float64 reference. Maximum absolute channel differences were 6.22e-15 for cosine and 5.56e-17 for MSE, below the 1e-10 limit.

## Use the scorer

After initializing CPU Gloo, call this on **every** worker once per candidate, in the same order. Pass an empty iterable on workers without data.

```python
from distributed_scores import distributed_scores

score = distributed_scores(local_batches, channels=8)
print(score.valid_tokens, score.mean_cosine, score.mse)
```

Each batch contains floating CPU prediction and target tensors of shape `[batch, time, channels]` and a vector of integer prefix lengths. The scorer exchanges status, channel width and token count, then sums four float64 values per channel. It assumes disjoint samples and consistent channel identity. It cannot recognize a duplicate or a silent reorder.

## Failure controls

The [local tests](test_distributed_scores.py) and [replay tests](test_replay.py) cover 21 cases. All ranks rejected six bad inputs and reused the group successfully. An empty rank participates. A missing rank caused both waiting peers to time out in two seconds on a separate group. A parent watchdog limits the worker phase to 60 seconds.

The extreme-norm control preserved a cosine of `2e-308` in both argument orders. It requires gradual underflow. The scorer rejects subnormal inputs and values too small to square normally in float64. These checks cover local CPU evaluation. Multi-host recovery, GPU collectives and gradient synchronization remain untested.
