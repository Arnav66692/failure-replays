# Find missing Metal5 in KLayout

I checked 43 public placements on the [Run 2 reticle](RUN2.md). Eight still read `00000000`. One still had its Run 1 ID. The other 34 split into 33 matches and one unresolved case, FC01. The [coordinate audit](evidence/run2_audit.json) located 320 missing and 324 extra Metal5 components across the nine mismatches. Run `./check ee` from the repository root to reproduce both experiments.

## A one-module example

I removed one octagonal module from a saved GF180 layout. The QR reader still returned `G802QZ80`, the assigned ID. The [verifier](../../projects/ee/README.md) rejected it. I wrote a [KLayout exporter](markers.py) that marks the missing metal in the original top cell and preserves that verdict.

![KLayout shows an orange octagon where the purple Metal5 pattern has a missing module.](evidence/missing.png)

## Run it

From `advances/ee`, open the bundled synthetic example in desktop KLayout with Python support. The macro checks the file hashes and zooms to the missing octagon. Without the macro, omit `-rr focus_demo.py` and double-click the **MISSING** item in the Marker Browser.

```sh
klayout -nc -rx -ne sample/missing.gds -m sample/missing.lyrdb -rr focus_demo.py
```

The command-line replay needs Python 3.12 and runs without a display. Minimal Debian images need `libexpat1`. Use a filesystem that supports hard links.

```sh
work="$(mktemp -d)"
python3.12 -m venv "$work/venv"
py="$work/venv/bin/python"
"$py" -m pip install -r ../../projects/ee/requirements.txt
"$py" -B -m unittest discover -v
"$py" -B proof.py "$work/rebuilt" > "$work/proof.json"
cmp "$work/proof.json" evidence/proof.json
diff -qr sample "$work/rebuilt"
```

## What I measured

[The replay](evidence/proof.json) toggles each site in the 21 × 21 grid. A separate XML reader checked all eight edges, direction and top-cell location for **220 removals and 221 additions**. ZXing still recovered the assigned text in 390 of 441 cases. [Sixteen tests](test_markers.py) also cover reflections, flat layouts, holes, touching defects, stale verdicts and output collisions.

| Example | Result in KLayout |
|---|---|
| [Clean](sample/clean.lyrdb) | Zero markers |
| [Missing module](sample/missing.lyrdb) | 42,540,800 nm² missing at (158.6, 29.4) µm |
| [Reflected hierarchy](sample/reflected.lyrdb) | Same area at (29.4, 158.6) µm |
| [Legacy placeholder](sample/placeholder.lyrdb) | Rejected, with 26 missing and 37 extra components |

The [optional desktop check](desktop_check.py) runs as `"$py" -B desktop_check.py sample` with KLayout on PATH. [KLayout 0.30.9](evidence/desktop.json) rejected both a mismatched GDS and a displaced polygon with unchanged area and bounds.

## Export a saved verdict

```sh
"$py" -B markers.py sample/missing.gds sample/missing.json "$work/findings.lyrdb" \
  --receipt sample/missing.verdict.json
```

**Exit 0 means the report was created.** Check `verifier_ok` for the die result. The exporter reruns the scan, rejects mismatched receipts and refuses to overwrite a file. It withholds markers when hierarchy, ownership or placement is uncertain. Exit 1 means blocked and 2 indicates incorrect arguments.

The samples are synthetic. The [historical comparison](RUN2.md) uses a pinned public layout in a temporary directory. Physical readability and manufacturing sign-off are outside these tests.
