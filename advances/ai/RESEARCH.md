# When can a different rank split select a different model?

December 11, 2026 · Evidence review and local experiment · [Test protocol](PROTOCOL.md) · [Measurements](results.json)

A training engineer wants to pool valid-token errors and correlations across evaluation workers. Two decisions are easy to confuse. The first is how much weight to give each worker. The second is when to divide by a vector norm. The ten-token example isolates both. The 24-model experiment then tests whether either decision matters on an existing workload.

## 1. Which quantities should ranks combine?

**Published context.** Detlefsen et al. describe how differences in metric implementations can change machine learning experiments in [TorchMetrics, JOSS 2022](https://joss.theoj.org/papers/10.21105/joss.04101). In particular, the authors' [summary](https://github.com/Lightning-AI/torchmetrics/blob/1802f1d2798181cb3deca1fb9c406e0c1dcd4b52/CITATION.cff) connects metric variation to checkpoint selection. It does not measure the failure rate of this example.

**Existing implementations.** TorchMetrics [registers both squared-error sum and observation count for summation](https://github.com/Lightning-AI/torchmetrics/blob/1802f1d2798181cb3deca1fb9c406e0c1dcd4b52/src/torchmetrics/regression/mse.py#L98-L110). Its [functional implementation](https://github.com/Lightning-AI/torchmetrics/blob/1802f1d2798181cb3deca1fb9c406e0c1dcd4b52/src/torchmetrics/functional/regression/mse.py#L34-L58) divides after accumulating. The library's [cosine metric](https://github.com/Lightning-AI/torchmetrics/blob/1802f1d2798181cb3deca1fb9c406e0c1dcd4b52/src/torchmetrics/regression/cosine_similarity.py#L36-L98) accepts rows of vectors, keeps predictions and targets, and offers reductions over examples. Here the vector for each channel runs along the **token axis**, across ranks. The two conventions answer different questions. Hugging Face also maintains a [two-mode loss-averaging test](https://github.com/huggingface/transformers/blob/228fb4590c2bb124b01671631881fe1e2b120884/tests/trainer/distributed/scripts/loss_averaging.py#L97-L118) for training. It motivates a paired control but does not evaluate this cosine.

**Derivation for this project.** For each channel let each worker retain four sums over its valid tokens. Sum these across ranks to get X = Σx², Y = Σy², D = Σxy and E = Σ(x−y)². Let N be the sum of the valid counts. Then MSE = E/N and cosine = D/(√X √Y). Both are unchanged by a disjoint repartition in exact arithmetic. I compute the two divisions separately to avoid multiplying extreme norms. Floating-point comparisons still need an error limit and a separate tie check.

The example's target is ten ones. C predicts 10 on the singleton rank and 1 elsewhere. Both active ranks see cosine 1, yet the pooled cosine is 19/√1090 ≈ 0.5755. No weighting of those two identical local cosines can recover it. A gets just the first sign wrong and scores 0.8 globally. By contrast, multiplying a local MSE by its valid count recovers exactly the local squared-error sum in real arithmetic.

## 2. How can empty workers participate safely?

Li et al. describe equal-size inputs, collective participation and a shared reduction result in [PyTorch Distributed, section 2.3](https://arxiv.org/html/2006.15704v1#S2.SS3). PyTorch's [all_reduce documentation in source](https://github.com/pytorch/pytorch/blob/baee9fdf968b24ba0c29f1c3cdd4741af43af78e/torch/distributed/distributed_c10d.py#L3867-L3896) specifies in-place reduction. The [Join tutorial](https://github.com/pytorch/tutorials/blob/5277794075fd393cf24f139ac978f96bc06b5aa3/advanced_source/generic_join.rst#L327-L332) shows an exhausted worker contributing zeros to match a sum. Join addresses uneven per-step communication. This scorer can defer all communication until each worker has finished its local iterator.

**Historical evidence.** The [PyTorch uneven-input RFC](https://github.com/pytorch/pytorch/issues/38174) describes a peer failure when training processes finish at different times. TorchMetrics [issue 2463](https://github.com/Lightning-AI/torchmetrics/issues/2463) and [merged fix 2468](https://github.com/Lightning-AI/torchmetrics/pull/2468) concerned partly empty concatenated lists. A distinct [unequal-list report](https://github.com/Lightning-AI/torchmetrics/issues/3336) led to [PR 3503](https://github.com/Lightning-AI/torchmetrics/pull/3503), merged November 24, 2026. It checks list lengths and raises on incompatible states. Those histories motivate failure tests. They do not establish a defect in a current release.

**Design decision.** A valid empty worker contributes zero. Every rank first exchanges three int64 values for status, channel count and valid count. Incompatible shapes, malformed local input and a globally empty workload can therefore fail before the variable-width sum. A healthy call uses one further collective, a SUM over four float64 vectors. A worker that never enters the header exchange is a different failure. Inspired by the [PyTorch missing-rank diagnostics](https://github.com/pytorch/pytorch/blob/baee9fdf968b24ba0c29f1c3cdd4741af43af78e/docs/source/distributed.md#L1178-L1206), the demo tests that failure on a separate group. The process supervisor independently bounds the worker phase.

## 3. Gather examples, change the sampler or reduce statistics?

| Option | Evidence and scope | Decision |
| --- | --- | --- |
| Gather examples and slice globally | Accelerate's [evaluation guide](https://github.com/huggingface/accelerate/blob/bcc1fe6c8a53945effd3987caf6ee2069148ae84/docs/source/quicktour.md#L129-L143) describes aligning shapes and removing repeated final examples. | Useful for inspecting individual records. Keep a dense reference in the parent. Avoid communicating raw examples through the scorer. |
| Change data ownership | PyTorch's [DistributedSampler](https://github.com/pytorch/pytorch/blob/baee9fdf968b24ba0c29f1c3cdd4741af43af78e/torch/utils/data/distributed.py#L115-L139) can repeat or drop indices. A [Transformers evaluation report](https://github.com/huggingface/transformers/issues/49979) illustrates the risk of losing sample identity inside a scalar loss. | Require disjoint exhaustive shards. A count alone cannot reveal a duplicate replacing a same-length example. I did not reproduce that issue or implement a sampler. |
| Average local metrics | The [paired local controls](demo.py) give each active rank equal weight or weight by valid count. | Keep both as diagnostics. Only count weighting recovers pooled MSE in general. Neither strategy reconstructs pooled cosine. |
| Reduce additive statistics | The [original scorer](../../projects/ai/masked_metrics.py) already pools four sums within one process. | Extend that mathematical contract to real CPU collectives and test the effect on model choice. The reusable scorer needs PyTorch alone. |

**Local evidence and limits.** See [the result table](README.md#measured-results) and [per-model scores](results.json). The comparison tests my deliberately defined baselines. I did not benchmark the named libraries. The protocol fixes counts and gates before execution, including a constructed reversal. Training data are synthetic, and shared candidate pairs are dependent. The local result does not estimate population frequency, cluster reliability, wire traffic, training performance or adoption.

## Contribution route

A useful proposal would be a concise distributed regression example about **when to normalize**, including the three-candidate counterexample and the independent oracle. Existing [empty-rank test work](https://github.com/Lightning-AI/torchmetrics/pull/3524) already covers a different list-based case. First ask maintainers whether an example fits the documentation under the [TorchMetrics contribution guidance](https://github.com/Lightning-AI/torchmetrics/blob/1802f1d2798181cb3deca1fb9c406e0c1dcd4b52/.github/CONTRIBUTING.md#L30-L40). Only after agreement would it make sense to adapt this into a small documentation and test contribution.

## Method

I searched public GitHub code and issue histories for MSE state updates, cosine reduction, token averaging, gathering uneven batches, distributed sampling, empty ranks and collective timeouts. The source links identify specific revisions. The installed PyTorch build may differ.
