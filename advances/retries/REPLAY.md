# Replay the wafer.space checks

Run these commands from `advances/retries`.

## What the CLI accepts

Pass one JSON array per environment and one row per check. The CLI emits one JSON object per file. See the two public inputs for the minimal format and `synthetic_job()` for a fully populated example.

- Supply positive integer `id`, platform `trigger_reason`, `status`, and normalized `reason`. The supported reasons are `missing_qr`, `deck_failure`, `transport_timeout`, `none`, and `unknown`. These are analyst-supplied labels. Never enter raw project logs. A timeout is only a possible transient failure.
- For `retry`, supply `parent_check_id` identifying the original failed check. Include its siblings. A parent link by itself can describe a rules update or packaging change. The tool rejects cycles, duplicate IDs, missing retry parents, nested retries and over-limit sibling groups. An external ancestor of a nonretry row may be omitted.
- Use `cob` for the actual chip-on-board flag and `runtime_ms` for positive observed container milliseconds when known. Omit unknown values. Queue waits, stage-only runtimes and configured timeouts are unsuitable.
- A `design_candidate` requires CoB, a matching check ID, the pinned generator hash, the exact missing-cell stderr-free child result, no output, exit 1 at both levels, a trusted assertion that this was the sole failure before DRC, and a second reader finding no QR cell on the same SHA-256 input. The execution-context hash must cover the deployed image and all effective invocation settings. The example's placeholder hashes are synthetic. The audit checks consistency of supplied evidence and cannot authenticate the exporter.
- A retry contributes to an estimate only if the root and every noncancelled sibling are candidates with matching input and execution hashes. A recovered, changed or unresolved sibling excludes that group. Cancelled jobs contribute no credit. An estimate across qualifying retries requires a duration for each one. A null estimate means insufficient evidence. The measured savings field always remains null.

## Recheck the evidence

Optional network access is limited to public GitHub reads. To check the 18 transcribed rows against the two issues and three follow-up comments, run the command below. A changed body hash fails the check and calls for renewed review.

```sh
python3 -B verify_public.py
```

For the independent layout check, use Git, uv, Python 3.12 and clean pinned checkouts. Minimal Debian images need libexpat1 for KLayout. The script runs the real GenerateID child, reads the same OASIS bytes with gdstk, then runs the upstream parser on failed child output with an **assumed wrapper exit of 1**. It verifies the classification matrix. It never runs the wrapper, Docker, a full DRC or a platform worker.

```sh
scratch="$(mktemp -d)"
git clone -q https://github.com/wafer-space/gf180mcu-precheck.git "$scratch/precheck"
git -C "$scratch/precheck" checkout -q --detach 9b4e7dab6af073d02b81ecc368069540d2f67db9
git clone -q https://github.com/wafer-space/gf180mcu-example-layouts.git "$scratch/examples"
git -C "$scratch/examples" checkout -q --detach 8996810e82a95fca8c7604912df89a91f7b9c7c4
git clone -q https://github.com/wafer-space/platform.wafer.space.git "$scratch/platform"
git -C "$scratch/platform" checkout -q --detach 13fde14e5dcd2ac29fa5b93e3d726d1c0c7c8fc9
uv venv --python 3.12 "$scratch/venv"
py="$scratch/venv/bin/python"
uv pip install --python "$py" -r requirements-stage.txt
"$py" -B stage_replay.py "$scratch/precheck" "$scratch/examples" "$scratch/platform" > "$scratch/replay.csv"
cmp "$scratch/replay.csv" evidence/upstream.csv
"$py" -B stage_replay.py "$scratch/precheck" "$scratch/examples" "$scratch/platform" --mixed-only > "$scratch/mixed.csv"
cmp "$scratch/mixed.csv" evidence/mixed_upstream.csv
```

The optional comparison uses [the bundled earlier patch](../../fixes/wafer-space/02-stop-retrying-design-errors.patch). The command verifies both patch and resulting parser hashes and applies only the parser hunk in temporary storage.

```sh
prior="../../fixes/wafer-space/02-stop-retrying-design-errors.patch"
"$py" -B stage_replay.py "$scratch/precheck" "$scratch/examples" "$scratch/platform" --prior-patch "$prior" > "$scratch/prior.csv"
cmp "$scratch/prior.csv" evidence/prior.csv
"$py" -B stage_replay.py "$scratch/precheck" "$scratch/examples" "$scratch/platform" --prior-patch "$prior" --mixed-only > "$scratch/mixed-prior.csv"
cmp "$scratch/mixed-prior.csv" evidence/mixed_prior.csv
```
