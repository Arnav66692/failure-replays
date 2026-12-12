# Verify a saved GF180 die ID

I removed a Metal5 module from a synthetic die. ZXing still read the assigned ID. [The verifier](verify.py) rejects that die because the saved polygons differ from the assigned QR mask. [The KLayout example](../../advances/ee/README.md) shows exactly where.

## Run the check

From `projects/ee`, use Python 3.12. Minimal Debian images also need `libexpat1` for KLayout.

```sh
work="$(mktemp -d)"
python3.12 -m venv "$work/venv"
py="$work/venv/bin/python"
"$py" -m pip install -r requirements.txt
"$py" -B demo.py --output "$work/example"
"$py" -B -m unittest discover -s tests -v
"$py" -B verify.py "$work/example/valid.gds" "$work/example/manifest.json"
```

Replace `valid.gds` with `tampered.gds` to reproduce the rejection. Both decode as `G802QZ80`. The damaged die is missing 42,540,800 nm² of metal. The [20 tests](tests/test_verify.py) cover geometry, hierarchy, malformed assignments, invalid streams and CLI exit codes.

## Assignment and output

Supply the [assignment](manifest.json) independently of the layout. Schema 1 requires an eight-character uppercase alphanumeric `die_id`, one named `top`, a `named` or `flat` source, a KLayout orthogonal orientation and the exact window `[26000, 26000, 168800, 168800]` in nanometres. Named mode requires one unambiguous path to `gf180mcu_ws_ip__qrcode_id`. Flat mode requires the top cell to own the window's metal.

The CLI prints one JSON verdict including hashes of the bytes read. Exit 0 means verified, 1 means rejected or unreadable, and 2 indicates incorrect arguments. Bounding boxes use left, bottom, right and top coordinates in the top cell.

## Limits

The profile checks a single unpadded GDSII library on a 1 nm grid, Metal5 layer 81/0 and a version 1-H QR mask. It deliberately pins the encoding, chamfers and placement. A different encoding of the same text may fail. I use a synthetic quiet zone for decoding. This check cannot establish fabrication readiness or optical readability.

[The historical reference](qz80_reference.json) retains only the QZ80 code, expected and observed IDs, and two aggregate areas from a separate [public Run 2 comparison](../../advances/ee/RESEARCH.md#historical-comparison). All bundled layouts are synthetic.
