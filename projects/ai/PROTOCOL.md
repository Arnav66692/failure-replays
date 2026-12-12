# Implementation choices before the first training run

The [frozen plan](PLAN.md) specifies the acceptance thresholds. Its SHA-256 is
`cd2e537d5cfd3b2bfa7e61341150f83072de5607a7c3f08800404d65982e7d8a`.
This note records the remaining choices. No model or seed is excluded.

1. For each batch, draw lengths first. Draw 49 independent standard normal
   eight-vectors per sequence in one CPU float32 call. At each position let
   `p` be the earlier vector and `q` the later vector. Concatenate them in
   that order. The target is
   `tanh(0.65*q + 0.35*p + 0.20*roll(p, 1)*roll(q, -1))`
   with circular rolls along channels. Nothing is zeroed after sequence end.
2. Train a 16 → 32 → 8 network with tanh between affine layers. Use one
   valid-token mean squared error update per batch. Score the final weights
   once per seed on the same 12 held-out batches without gradient tracking.
3. Compute baseline and reference in CPU float64 using PyTorch cosine
   similarity along the token dimension and unreduced squared error averaged
   over tokens. The reference concatenates individual prefixes. The baseline
   flattens every slot. Compute the ranking from unrounded channel values.
4. In each device replay, stream batches in order, merge three disjoint
   accumulators assigned by batch index modulo three, and run a third
   stream replacing padded predictions by NaN and padded targets by
   positive or negative infinity. Keep CPU float64 accumulators for
   combining per-batch summaries. Only replay reductions use the accelerator.
5. Keep per-channel values, signed pairwise margins, exact ties and winner
   under each method. A changed tie in either direction is reported.
   Record training loss at the first and final steps as diagnostics only.
6. Run an additional deterministic positive control separately from the
   trained models. One sequence has two valid targets of +1 and six +1
   filler slots. Candidate A predicts both valid targets correctly and
   gives -1 on padding. B predicts -1 on the first target and +1 elsewhere.
   The baseline must select B, while the oracle and masked scores must select A.
   This intentionally constructed case says nothing about how often a
   reversal occurs with trained models.
