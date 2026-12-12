# Find the nine Run 2 discrepancies in KLayout

On the [pinned public G802 reticle](https://github.com/wafer-space/ws-run2/tree/be7ecd13b6ceaad6e5bb5d37be9670988a262e17/layout), **eight placements contain the placeholder `00000000` and WSLG still carries its Run 1 ID**. The 43 public placements represent 40 projects. Nine placements across eight projects have incorrect IDs, 33 match and one remains unresolved.

The read-only view opens at WSLG. Orange marks missing Metal5 and cyan marks extra Metal5 relative to the assignment. Each item gives the placement, direction, reason, expected and observed IDs and QR source cell. Use the Marker Browser to select a placement and double-click a component. A marker is a connected difference, so one wrong ID can have many markers.

| Marker Browser group | Expected | Observed | Window center x, y (µm) | Missing | Extra |
| --- | --- | --- | ---: | ---: | ---: |
| `GD04_chip_top_10_7` | `G802GD04` | `00000000` | 20117.4, 18294.4 | 35 | 35 |
| `GD04_chip_top_8_7` | `G802GD04` | `00000000` | 16125.4, 18294.4 | 35 | 35 |
| `HZ80_chip_top_12_2` | `G802HZ80` | `00000000` | 24109.4, 5339.4 | 38 | 33 |
| `QZ80_chip_top_14_6` | `G802QZ80` | `00000000` | 28101.4, 15703.4 | 26 | 37 |
| `T26A_tt_gf_wrapper_0_4` | `G802T26A` | `00000000` | 157.4, 10521.4 | 26 | 34 |
| `T26B_tt_gf_wrapper_2_4` | `G802T26B` | `00000000` | 4149.4, 10521.4 | 43 | 41 |
| `TQVA_chip_top_13_8` | `G802TQVA` | `00000000` | 26105.4, 20885.4 | 41 | 42 |
| `TQVC_chip_top_0_8` | `G802TQVC` | `00000000` | 157.4, 20885.4 | 36 | 33 |
| `WSLG_chip_top_10_2` | `G802WSLG` | `G801WSLG` | 20117.4, 5339.4 | 40 | 34 |
| **Total** | | | | **320** | **324** |

**FC01 stays separate.** This flip-chip bonding test has Metal5 fill in the unmarked window at (24109.4, 15703.4) µm. None of 441 modules exceeds 50% coverage. The [FC01 source investigation](FC01.md) found no authoritative requirement or exemption covering this test structure. The report contains no FC01 marker group.

## Reproduce from the repository

Start in `advances/ee/` with Git and Python 3.12. Use a new local scratch directory with hard-link support. The [preparation script](../../projects/ee/prepare_run2.sh) fetches five files at revision `be7ecd13b6ceaad6e5bb5d37be9670988a262e17`. The two OASIS parts form one of four hash-checked inputs. Once dependencies and inputs are available, the checks run offline.

```sh
set -eu
work="$(mktemp -d)"
python3.12 -m venv "$work/venv"
py="$work/venv/bin/python"
"$py" -m pip install -r ../../projects/ee/requirements.txt
sh ../../projects/ee/prepare_run2.sh "$work/source"
"$py" -B run2_markers.py "$work/source" "$work/run2.lyrdb" > "$work/markers.json"
cmp "$work/markers.json" evidence/run2_markers.json
"$py" -B run2_audit.py "$work/source" "$work/run2.lyrdb" > "$work/audit.json"
cmp "$work/audit.json" evidence/run2_audit.json
```

Exit 0 confirms reproduction of the discrepancies. The exporter refuses existing destinations. The [export receipt](evidence/run2_markers.json) records per-placement hierarchy, transforms, bounds, directional areas and input hashes. Two exports produced the same 371,168-byte report with SHA-256 `7e763a2d341484886a5e888e17c36a9e2e752f42511789f14dad870f8c63924a`.

## Inspect and verify the view

With a Python-enabled KLayout executable on PATH, run this in the same shell. To start at a different placement, replace the cell name with a complete group name from the table.

```sh
klayout -nc -rx -ne -rd "run2_input=$work/source" -rd "run2_report=$work/run2.lyrdb" \
    -rd run2_cell=WSLG_chip_top_10_2 -rr run2_view.py
```

Inspect the stale `G801WSLG` label at WSLG, then select each GD04 group. Their IDs and counts match. The centers are 3,992 µm apart. The [view macro](run2_view.py) verifies the pinned report, audit and OASIS bytes, reads only 81/0 in memory and adds temporary highlights. It rejects an ambiguous `GD04` selection or FC01.

The optional headless check exercises the actual desktop application. The recorded [KLayout 0.30.9 result](evidence/run2_desktop.json) has editing disabled and confirms all nine windows fit on screen after each zoom. Other application versions may report a different version string.

```sh
klayout -z -nc -rx -ne -rd "run2_input=$work/source" -rd "run2_report=$work/run2.lyrdb" \
    -r run2_view.py > "$work/desktop.json"
cmp "$work/desktop.json" evidence/run2_desktop.json
```

## Why the coordinates can be checked

1. [The exporter](run2_markers.py) reproduces all [43 frozen observations](../../projects/ee/batch_evidence/run2.json) using the public manifest and map. It follows each die instance into `reticle`, checks the QR source and clips actual root-level Metal5 to the transformed window. It blocks foreign metal even if the visible union is unchanged. It saves exact polygons in micrometres, then reloads and compares each component on the 1 nm grid.
2. [The audit](run2_audit.py) uses a separately derived slot grid. On this revision the cell suffix gives column and row. The die origin in µm is `(60 + 1996 × column, 60 + 2591 × row)`. The audit checks this empirical relation and R0 orientation against all 43 direct instances before adding the [26 µm template offsets](RESEARCH.md) and 142.8 µm window. A changed grid blocks the audit.
3. The audit reads each XML coordinate as decimal micrometres, rebuilds the masks from module centers directly in reticle coordinates and measures all metal crossing each window from the root. It shares the pinned QR encoder, KLayout geometry engine and historical assignments with the exporter. It uses separate placement arithmetic, XML parsing and mask construction.
4. [The measured result](evidence/run2_audit.json) has **empty symmetric differences for all 18 direction and placement pairs**, with exact component multiplicities. This means the markers cover precisely the differences. The 33 exact controls have zero markers. Shifting a marker by 1 nm, substituting the other GD04 location and duplicating an item all triggered rejection.

The offline test suite uses synthetic geometry. It includes 16 original tests, [10 reticle exporter tests](test_run2_markers.py) and [8 audit and view tests](test_run2_audit.py). All 34 passed in both modes.

```sh
"$py" -B -m unittest discover -v
"$py" -B -O -m unittest discover -v
```

**Handling and limits.** Keep the checkout and geometry-bearing `.lyrdb` in local scratch. Remove that scratch directory after review. The repository retains only code, counts, locations, bounds and digests for this run. No production design, extracted mask, screenshot or real report is bundled. The [public manifest](https://github.com/wafer-space/ws-run2/blob/be7ecd13b6ceaad6e5bb5d37be9670988a262e17/data/manifest.csv) supplies project codes, with expected IDs formed from `G802` plus each code. This historical comparison covers the public die windows only. It supplies no original per-die release files, human review decision or physical sign-off.
