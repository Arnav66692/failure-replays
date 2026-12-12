"""Rebuild synthetic examples and check marker coordinates outside KLayout's reader."""

import argparse
import hashlib
import importlib.util
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import pya
import qrcode

import markers

ROOT = Path(__file__).resolve().parent
EE = ROOT.parents[1] / "projects" / "ee"
_spec = importlib.util.spec_from_file_location("gf180_fixtures", EE / "fixtures.py")
if _spec is None or _spec.loader is None:
    raise ImportError("Cannot load the bundled GF180 fixtures")
fixtures = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixtures)

# Independent arithmetic for the fixed profile. No verifier transforms or masks.
OCTAGON = (
    (1360, 0),
    (5440, 0),
    (6800, 1360),
    (6800, 5440),
    (5440, 6800),
    (1360, 6800),
    (0, 5440),
    (0, 1360),
)


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def nm(text: str) -> int:
    value = Decimal(text) * 1000
    require(value == int(value), "Off-grid coordinate")
    return int(value)


def edges(ring: list[tuple[int, int]]) -> list:
    # KLayout can reverse winding or choose a different starting vertex.
    return sorted(sorted(pair) for pair in zip(ring, ring[1:] + ring[:1], strict=True))


def check_octagon(xml: bytes, category: str, x: int, y: int) -> None:
    """Check one marker against its injected bottom-left grid position."""
    doc = ET.fromstring(xml)
    items = doc.findall("./items/item")
    require(
        len(items) == 1 and doc.findtext("top-cell") == "chip_top", "Wrong top or count"
    )
    item = items[0]
    require(
        item.findtext("cell") == "chip_top" and item.findtext("category") == category,
        "Wrong cell or direction",
    )
    raw = item.findtext("values/value", "")
    require(raw.startswith("polygon: (") and raw.endswith(")"), "Missing polygon")
    points = []
    for vertex in raw[len("polygon: (") : -1].split(";"):
        a, b = vertex.split(",")
        points.append((nm(a), nm(b)))
    expected = [(26000 + x * 6800 + a, 26000 + y * 6800 + b) for a, b in OCTAGON]
    require(edges(points) == edges(expected), f"Wrong edges for grid position {(x, y)}")


def sweep(folder: Path) -> dict:
    """Toggle every grid site independently using saved synthetic source polygons."""
    manifest, gds = folder / "manifest.json", folder / "change.gds"
    fixtures.assignment(manifest)
    layout = fixtures.synthetic()
    metal = layout.cell(fixtures.QR).shapes(layout.layer(81, 0))
    original = {
        (s.bbox().left // 6800, s.bbox().bottom // 6800): s.polygon
        for s in metal.each()
    }
    counts = {"MISSING": 0, "EXTRA": 0}
    decoded = 0
    for y in range(21):
        for x in range(21):
            metal.clear()
            for key, polygon in original.items():
                if key != (x, y):
                    metal.insert(polygon)
            direction = "MISSING" if (x, y) in original else "EXTRA"
            if direction == "EXTRA":
                metal.insert(original[0, 0].moved(6800 * x, 6800 * y))
            fixtures.save(layout, gds)
            report = folder / f"{x}-{y}.lyrdb"
            result = markers.export(gds, manifest, report)
            require(
                result["created"] and result["verifier_ok"] is False,
                f"{x},{y}: {result['error']}",
            )
            check_octagon(report.read_bytes(), direction, x, y)
            counts[direction] += 1
            decoded += result["verdict"]["decoded_id"] == "G802QZ80"
    require(
        counts == {"MISSING": 220, "EXTRA": 221} and decoded == 390, "Unexpected sweep"
    )
    return {"exact_octagons": counts, "decoded_as_assigned": decoded}


def placeholder(layout: pya.Layout) -> None:
    """Replace only our synthetic cell with a locally constructed placeholder."""
    cell = layout.cell(fixtures.QR)
    cell.name = "gf180mcu_ws_ip__id"
    metal = cell.shapes(layout.layer(81, 0))
    tile = next(
        s.polygon for s in metal.each() if s.bbox().left == s.bbox().bottom == 0
    )
    metal.clear()
    qr = qrcode.QRCode(
        version=1, border=0, error_correction=qrcode.constants.ERROR_CORRECT_H
    )
    qr.add_data("00000000")
    qr.make(fit=False)
    for y, row in enumerate(reversed(qr.get_matrix())):
        for x, dark in enumerate(row):
            if dark:
                metal.insert(tile.moved(x * 6800, y * 6800))


def example(name: str, folder: Path) -> dict:
    layout = fixtures.synthetic()
    if name == "placeholder":
        placeholder(layout)
    elif name in {"missing", "reflected"}:
        fixtures.mutate(layout, "missing_module")
        if name == "reflected":
            fixtures.mutate(layout, "nested_orthogonal")
    gds = folder / f"{name}.gds"
    manifest = folder / f"{name}.json"
    receipt = folder / f"{name}.verdict.json"
    report = folder / f"{name}.lyrdb"
    fixtures.save(layout, gds)
    fixtures.assignment(manifest, orientation="M45" if name == "reflected" else "R0")
    scan = subprocess.run(
        [sys.executable, "-B", EE / "verify.py", gds, manifest],
        capture_output=True,
        check=False,
    )
    require(scan.returncode == int(name != "clean"), f"{name} scan exit")
    receipt.write_bytes(scan.stdout)
    before = [sha(p) for p in (gds, manifest, receipt)]
    run = subprocess.run(
        [
            sys.executable,
            "-B",
            ROOT / "markers.py",
            gds,
            manifest,
            report,
            "--receipt",
            receipt,
        ],
        capture_output=True,
        check=True,
    )
    result = json.loads(run.stdout)
    require(before == [sha(p) for p in (gds, manifest, receipt)], "Input changed")
    require(
        result["report_sha256"] == sha(report)
        and result["verdict"] == json.loads(scan.stdout),
        "Unbound result",
    )
    if name == "clean":
        require(
            result["verifier_ok"] and not ET.parse(report).findall("./items/item"),
            "False marker",
        )
    elif name == "placeholder":
        qz80 = json.loads((EE / "qz80_reference.json").read_bytes())
        diagnostic = result["diagnostic"]
        require(
            result["code"] == "legacy" and not result["verifier_ok"], "Legacy bypass"
        )
        require(
            diagnostic["decoded_id"] == qz80["observed_id"] == "00000000",
            "Wrong placeholder",
        )
        require(
            all(
                diagnostic[k] == qz80[k]
                for k in ("expected_id", "missing_nm2", "extra_nm2")
            ),
            "Public comparison changed",
        )
    else:
        check_octagon(
            report.read_bytes(),
            "MISSING",
            *((0, 19) if name == "reflected" else (19, 0)),
        )
        require(
            result["verdict"]["decoded_id"] == "G802QZ80", "Text no longer recovered"
        )
    return result


def run(folder: Path) -> dict:
    folder.mkdir()
    demos = {
        case: example(case, folder)
        for case in ("clean", "missing", "reflected", "placeholder")
    }
    stale_path = folder / "stale.lyrdb"
    stale = markers.export(
        folder / "missing.gds",
        folder / "missing.json",
        stale_path,
        folder / "clean.verdict.json",
    )
    require(
        stale["error"] == "receipt_mismatch" and not stale_path.exists(),
        "Stale verdict accepted",
    )
    with TemporaryDirectory(dir=folder) as work:
        grid = sweep(Path(work))
    return {
        "scope": "Synthetic saved GDS. Historical QZ80 comparison uses recorded summary values only.",
        "examples": demos,
        "stale_receipt": stale["error"],
        "grid": grid,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New example directory")
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error("Output directory already exists")
    print(json.dumps(run(args.output), sort_keys=True, indent=2))
