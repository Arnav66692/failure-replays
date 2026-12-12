# Run 2 retrospective

The public G802 reticle contains **nine incorrect ID placements across eight projects**. Eight placements show `00000000`. WSLG shows `G801WSLG`. The declared window on FC01 is unmarked and its ID requirement is unknown. FC01 remains open.

| Result in the die-local window | Unique projects | Placements |
| --- | ---: | ---: |
| Exact ID and mask | 31 | 33 |
| Placeholder | 7 | 8 |
| Stale Run 1 ID | 1 | 1 |
| Unresolved | 1 | 1 |
| Total public | 40 | 43 |

AMM1, MEME and GD04 each occur twice. Counting GD04 once per placement explains the extra placeholder. The [per-placement report](batch_evidence/run2.json) keeps both counts. Private projects and the remainder of the reticle are outside this comparison.

## Reproduce the measurement

From `projects/ee/` use the Python environment in the [setup guide](README.md). Only the preparation step needs network access. The destination must be new.

```sh
work="$(mktemp -d)"
sh prepare_run2.sh "$work/run2"
"$py" -B run2.py "$work/run2" > "$work/run2.json"
cmp "$work/run2.json" batch_evidence/run2.json
```

The [preparation script](prepare_run2.sh) selects five files at [ws-run2 revision be7ecd1](https://github.com/wafer-space/ws-run2/tree/be7ecd13b6ceaad6e5bb5d37be9670988a262e17). [The checker](run2.py) checks the four logical input SHA-256 digests before parsing. Exit 0 means the pinned observations were reproduced, including the known faults. Exit 1 means inputs or observations failed the check. No layouts are redistributed.

| Public input | Evidence and limits |
| --- | --- |
| [data/manifest.csv](https://github.com/wafer-space/ws-run2/blob/be7ecd13b6ceaad6e5bb5d37be9670988a262e17/data/manifest.csv) | 40 public codes, tops, layout names and hashes. The comparison ID is shuttle prefix `G802` plus the code. The listed individual files are absent from this checkout. |
| [reticle_analysis_map.csv](https://github.com/wafer-space/ws-run2/blob/be7ecd13b6ceaad6e5bb5d37be9670988a262e17/reticle_analysis_map.csv) | 624 tile rows collapse to 43 distinct public placements. Match each code and top name to one direct instance per mapped cell, independent of the observed payload. The map describes the assembled reticle. |
| [projects.json](https://github.com/wafer-space/ws-run2/blob/be7ecd13b6ceaad6e5bb5d37be9670988a262e17/projects.json) | 39 output hashes agree with the manifest. FC01 lacks precheck metadata. This compares metadata only. There are no individual output bytes here to hash independently. |
| [layout/G802-part-aa and G802-part-ab](https://github.com/wafer-space/ws-run2/tree/be7ecd13b6ceaad6e5bb5d37be9670988a262e17/layout) | Concatenated in memory in that order. The same two blobs and manifest occur on [main at 43523c7](https://github.com/wafer-space/ws-run2/tree/43523c716f3eda953fbc559e510ec2ee4c7168db). This is stitched OASIS. Inspect each mapped public die subtree on Metal5 81/0 with its actual hierarchy, including legacy cells. Reticle-level overlays outside the subtree are out of scope. |

All 42 readable placements have ECC H and match the exact mask of the text they actually carry. Nine differ from the assigned text. The [initial investigation](https://github.com/wafer-space/gf180mcu-precheck/issues/51#issuecomment-6621563139) identified the eight affected codes, with three other codes unconfirmed by that rasterizer. DCO0, SALU and SCMT matched here.

**FC01** has no recognized QR cell in the mapped die. In the prescribed window, 1,350 Metal5 fill squares occupy 1,300 distinct positions. Each is 2 µm on a side. Module coverage ranges from 8.65% to 34.60%, so none of the 441 modules crosses the strict 50% threshold. The inferred `G802FC01` mask is diagnostic only. Neither a required ID nor an exemption is documented in the checked inputs.

## Why the later checks are separate

The [rerun log](https://github.com/wafer-space/gf180mcu-precheck/issues/51#issuecomment-6621769029) and [final results](https://github.com/wafer-space/gf180mcu-precheck/issues/51#issuecomment-6622773818) concern new platform checks. The named outcomes agree with the following distinction.

| Code | Public reticle | Earlier precheck ID in metadata | Later check and reported result |
| --- | --- | ---: | --- |
| QZ80 | Placeholder | 799 | 820 passed, placeholder |
| TQVA | Placeholder | 797 | 822 passed, placeholder |
| T26A | Placeholder | 739 | 824 passed, placeholder |
| T26B | Placeholder | 740 | 825 passed, placeholder |
| HZ80 | Placeholder | 798 | 819 failed before output |
| GD04 | Placeholder twice | 794 | 821 failed before output |
| TQVC | Placeholder | 795 | 823 failed before output |
| WSLG | Stale | 796 | 826 failed before output |

The first four were non-CoB checks. The last four used CoB and failed at the missing ID cell. These are reported results from the contributor. The [77 precheck records and associated logs](https://github.com/wafer-space/ws-run2/tree/be7ecd13b6ceaad6e5bb5d37be9670988a262e17/precheck) cover 39 projects and predate the November reruns. All 77 logs report ID insertion. They do not establish a decoded final ID. The later rechecked artifacts and a review keyed to their exact hashes were unavailable here.

**Independent verification remains open.** A complete comparison needs original final per-die GDS files, release-owned key-to-filename assignments with ID and placement, and independently recorded accept/reject decisions bound to those files and the assignment export. For FC01, obtain its applicable ID rule. No independent adoption, error rate for an unseen batch, or physical sign-off follows from this retrospective.
