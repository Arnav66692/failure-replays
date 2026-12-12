# Keep Gaia and TESS photometry usable in either import order

I exported TESS rates to VOTable with Astropy 8.0.3 and read them back before loading Gaia DR3. **All six Gaia rate units became unrecognized without a read warning.** Reading Gaia first preserved their spelling, but none converted to electrons per second.

[My reader](products.py) checks the producer, field identity, numeric type and exact declaration before binding a physical unit. The [original adapter](photometry.py) required IDs that these six Gaia fields lack. I use a unique field name after validating the product. The process-wide unit registry stays unchanged.

## Run it

From `advances/photometry`, use Python 3.12. The demo and 19 tests use generated data.

```sh
work="$(mktemp -d)"
python3.12 -m venv "$work/venv"
py="$work/venv/bin/python"
"$py" -m pip install -r requirements.txt
"$py" -B demo.py
"$py" -B -W error test_products.py
```

For the measurements, fetch the two [pinned public files](snapshots.py) into a temporary cache. The replay checks both SHA-256 hashes. The second run is offline and should produce an empty diff.

```sh
"$py" -B replay.py --cache "$work/input" --fetch > "$work/live.json"
"$py" -B replay.py --cache "$work/input" > "$work/repeated.json"
diff -u "$work/live.json" "$work/repeated.json"
```

## What I measured

| Pinned public sample | View | Checks in each order |
|---|---|---|
| Gaia DR3 mean photometry | 2 sources × 13 fields | All 26 cells matched the XML, including 64-bit IDs. Six published magnitudes agreed within 0.000043 mag. |
| NASA TESS SPOC light curve | 100 cadences × 9 fields | All 900 cells matched the FITS binary table. Two missing rates stayed masked and one flagged cadence stayed in the view. |

The same **926 selected cells** were checked in four separate processes, both orders starting clean and both orders following an ordinary TESS-to-VOTable export and read. All four runs produced the same serialized hash per product. Of 612 rate slots, 610 finite values converted to electrons per second unchanged. Both views preserved native metadata for all 22 selected fields. The replay rejected four altered inputs covering a Gaia unit, Gaia band, TESS unit and TESS time origin.

See the [saved replay](evidence/replay.json), [offline tests](evidence/tests.txt), [synthetic demonstration](evidence/demo.txt) and [source analysis](RESEARCH.md).

[The reference reader](reference.py) checks original XML cells and binary FITS records independently of Astropy. The generated tests also catch display rounding, conflicting time metadata, missing identifiers and scalar fields that become vectors.

## Read a saved view

```python
from pathlib import Path
from products import read_tess, read_view, write_view

tess = read_tess(Path("lightcurve.fits").read_bytes())
restored = read_view(write_view(tess, "tess"), "tess")
print(restored["SAP_FLUX"].meta["original"])
print(restored.meta["origin"])
```

## Limits

Use small, trusted files matching these producer contracts. Gaia keeps the source ID and G, BP and RP means, errors, signal-to-noise ratios and magnitudes. TESS keeps day offsets and their time reference, cadence, quality and six flux or error columns. Generic readers may ignore the extra metadata in RESOURCE/INFO. Keep the originals for omitted fields and HDUs.

Reading native FITS alone did not trigger the collision. The [reported DR4 epoch request](RESEARCH.md#remaining-evidence-gap) returned HTTP 500 during my check. These results cover DR3 mean photometry and one TESS slice. A custom unit’s spelling alone cannot establish its physical meaning.
