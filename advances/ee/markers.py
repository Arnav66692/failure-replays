"""Export exact GF180 Metal5 ID differences to a new KLayout marker database."""

import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import pya

if TYPE_CHECKING:
    from projects.ee.verify import Assignment

# Load the bundled verifier by source location, independent of the working directory.
EE = Path(__file__).resolve().parents[2] / "projects" / "ee"
_spec = importlib.util.spec_from_file_location("gf180_verify", EE / "verify.py")
if _spec is None or _spec.loader is None:
    raise ImportError("Cannot load the bundled GF180 verifier")
verify = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verify)

DBU = 0.001  # Micrometres per integer nanometre.
GENERATOR = "GF180 Die ID Verifier"
CATEGORIES = {
    "MISSING": "Assigned Metal5 (81/0) absent from the saved die",
    "EXTRA": "Saved Metal5 (81/0) absent from the assigned mask",
}


class Blocked(Exception):
    """A stable reason why no new report could be certified."""


def _require(ok: bool, reason: str = "report_invalid") -> None:
    if not ok:
        raise Blocked(reason)


@dataclass(frozen=True)
class _Snapshot:
    """Let the verifier and geometry extraction read the same saved bytes."""

    data: bytes

    def read_bytes(self) -> bytes:
        return self.data


def _read(path: Path, error: str) -> bytes:
    try:
        _require(not path.is_symlink() and path.is_file(), error)
        return path.read_bytes()
    except OSError as exc:
        raise Blocked(error) from exc


def _json(obj: dict) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _check_receipt(data: bytes, verdict: dict) -> None:
    try:
        saved = json.loads(data.decode("utf-8"), object_pairs_hook=verify.unique_object)
        _require(isinstance(saved, dict), "invalid_receipt")
        # Python equality alone would accept true for 1 and 0.0 for integer 0.
        _require(_json(saved) == _json(verdict), "receipt_mismatch")
    except (ValueError, RecursionError, verify.Rejected) as exc:
        raise Blocked("invalid_receipt") from exc


def _legacy_diagnostic(
    layout: pya.Layout, spec: "Assignment"
) -> tuple[pya.Region, dict]:
    """Localize a different, intact legacy mask without changing the rejection."""
    top = layout.cell(spec.top)
    layer = layout.find_layer(81, 0)
    legacy = [cell for cell in layout.each_cell() if cell.name == verify.LEGACY_CELL]
    _require(
        layout.dbu == DBU
        and spec.mode == "named"
        and layout.top_cells() == [top]
        and not any(cell.is_ghost_cell() for cell in layout.each_cell())
        and layout.cell(verify.QR_CELL) is None
        and len(legacy) == 1
        and legacy[0] != top
        and layer is not None,
        "unsupported_verdict",
    )
    qr = legacy[0]
    try:
        verify.check_ancestry(qr, top, spec.placement)
        observed, foreign = verify.visible_metal(top, layer, qr)
    except verify.Rejected as exc:
        raise Blocked("unsupported_verdict") from exc
    actual = observed.transformed(spec.placement.inverted())
    local = pya.Region(qr.begin_shapes_rec(layer))
    _require(foreign.empty() and (local ^ actual).is_empty(), "unsupported_verdict")
    decoded, ecc = verify.decode(actual)
    _require(
        ecc == "H"
        and re.fullmatch("[A-Z0-9]{8}", decoded or "") is not None
        and decoded != spec.die_id
        and (verify.reference(decoded) ^ actual).is_empty(),
        "unsupported_verdict",
    )
    return observed, {
        "reason": "Diagnostic only. The intact legacy mask encodes a different ID.",
        "expected_id": spec.die_id,
        "decoded_id": decoded,
        "ecc": ecc,
    }


def _regions(gds: bytes, manifest: bytes, verdict: dict) -> tuple[dict, dict | None]:
    """Compare 81/0 in verifier coordinates, then place each difference at the top."""
    _require(
        verdict["code"]
        in {"verified", "geometry", "identity", "unreadable", "ecc", "legacy"},
        "unsupported_verdict",
    )
    spec = verify.parse_manifest(manifest)
    layout = pya.Layout()
    layout.read_bytes(gds)
    diagnostic = None
    if verdict["code"] == "legacy":
        observed, diagnostic = _legacy_diagnostic(layout, spec)
    else:
        qr = layout.cell(verify.QR_CELL) if spec.mode == "named" else None
        observed, foreign = verify.visible_metal(
            layout.cell(spec.top), layout.find_layer(81, 0), qr
        )
        _require(foreign.empty(), "unsupported_verdict")
    actual = observed.transformed(spec.placement.inverted())
    expected = verify.reference(spec.die_id)
    regions = {}
    for name, region in (("MISSING", expected - actual), ("EXTRA", actual - expected)):
        kind = name.lower()
        # Splitting point contacts first can round each half-nm² fragment to zero.
        box = (
            None
            if region.is_empty()
            else verify.coordinates(spec.placement * region.bbox())
        )
        if diagnostic is not None:
            diagnostic[f"{kind}_nm2"] = region.area()
            diagnostic[f"{kind}_bbox_nm"] = box
        else:
            _require(
                verdict[f"{kind}_nm2"] == region.area()
                and verdict.get(f"{kind}_bbox_nm") == box,
                "geometry_mismatch",
            )
        top = region.transformed(spec.placement)
        components = top.merged(True, 1)
        _require((components ^ top).is_empty(), "geometry_mismatch")
        regions[name] = components
    empty = all(region.is_empty() for region in regions.values())
    _require(empty == verdict["ok"], "unsupported_verdict")
    return regions, diagnostic


def _label(name: str, metadata: dict) -> str:
    finding = metadata["diagnostic"] or metadata
    observed = json.dumps(finding["decoded_id"])
    return (
        f"{name} | {metadata['code']} | {finding['reason']} | "
        f"expected {metadata['expected_id']} | decoded {observed}"
    )


def _save(path: Path, metadata: dict, regions: dict[str, pya.Region]) -> None:
    db = pya.ReportDatabase(GENERATOR)
    db.generator = GENERATOR
    db.top_cell_name = metadata["top"]
    db.description = _json(metadata)
    cell = db.create_cell(db.top_cell_name)
    for name, region in regions.items():
        category = db.create_category(name)
        category.description = CATEGORIES[name]
        for poly in region.each():
            item = db.create_item(cell.rdb_id(), category.rdb_id())
            item.add_value(pya.RdbItemValue(poly.to_dtype(DBU)))
            item.add_value(pya.RdbItemValue(_label(name, metadata)))
    db.save(str(path))


def _validate(path: Path, metadata: dict, regions: dict[str, pya.Region]) -> None:
    """Check the serialized result, including every component, hole and label."""
    db = pya.ReportDatabase("reload")
    db.load(str(path))
    _require(db.generator == GENERATOR and db.description == _json(metadata))
    _require(not db.original_file)
    _require(db.top_cell_name == metadata["top"])
    _require([cell.name() for cell in db.each_cell()] == [metadata["top"]])
    _require({cat.name(): cat.description for cat in db.each_category()} == CATEGORIES)
    _require(db.num_items_visited() == 0)
    # KLayout's Python API reports one item even when XML multiplicity exceeds one.
    entries = ET.parse(path).findall("./items/item")
    _require(len(entries) == db.num_items())
    for entry in entries:
        _require([node.text for node in entry.findall("multiplicity")] == ["1"])
    remaining = {
        name: Counter(pya.Polygon(poly).to_s() for poly in region.each())
        for name, region in regions.items()
    }
    restored = {name: pya.Region() for name in regions}
    for item in db.each_item():
        _require(not item.tags_str and not item.comment and not item.has_image())
        name = db.category_by_id(item.category_id()).name()
        _require(
            name in remaining
            and db.cell_by_id(item.cell_id()).name() == metadata["top"]
        )
        values = list(item.each_value())
        _require(len(values) == 2 and values[0].is_polygon() and values[1].is_string())
        _require(values[1].string() == _label(name, metadata))
        micron = values[0].polygon()
        # DPolygon equality tolerates small offsets. Check every vertex before rounding.
        for edge in micron.each_edge():
            for nm in (edge.p1.x * 1000, edge.p1.y * 1000):
                _require(math.isfinite(nm) and abs(nm - round(nm)) <= 1e-7)
        polygon = micron.to_itype(DBU)
        key = polygon.to_s()
        _require(remaining[name][key] > 0)
        remaining[name][key] -= 1
        restored[name].insert(polygon)
    for name, region in regions.items():
        _require(not any(remaining[name].values()))
        _require((region ^ restored[name]).is_empty())


def _publish(
    output: Path,
    metadata: dict,
    regions: dict[str, pya.Region],
    inputs: list[tuple[Path, bytes]],
) -> str:
    _require(output.suffix == ".lyrdb", "output_extension")
    _require(not os.path.lexists(output), "output_exists")
    try:
        with TemporaryDirectory(dir=output.parent, prefix=".markers-") as folder:
            staged = Path(folder) / "markers.lyrdb"
            _save(staged, metadata, regions)
            saved = staged.read_bytes()
            _validate(staged, metadata, regions)
            # Inputs should be immutable. Detect ordinary edits during the export.
            for source, snapshot in inputs:
                _require(_read(source, "inputs_changed") == snapshot, "inputs_changed")
            _require(_read(staged, "report_invalid") == saved)
            # A same-volume hard link publishes atomically and cannot replace a file.
            output.hardlink_to(staged)
            return hashlib.sha256(saved).hexdigest()
    except FileExistsError as exc:
        raise Blocked("output_exists") from exc
    except OSError as exc:
        raise Blocked("output_io") from exc
    except (RuntimeError, ET.ParseError) as exc:
        raise Blocked("report_invalid") from exc


def export(
    gds: Path, manifest: Path, output: Path, receipt: Path | None = None
) -> dict:
    """Return independent export status and original software verification outcome."""
    result: dict = {
        "created": False,
        "error": None,
        "verifier_ok": None,
        "code": None,
        "verdict": None,
        "diagnostic": None,
        "top": None,
        "gds_sha256": None,
        "manifest_sha256": None,
        "receipt_sha256": None,
        "report_sha256": None,
        "count": None,
        "counts": None,
    }
    try:
        layout = _Snapshot(_read(gds, "input_io"))
        assignment = _Snapshot(_read(manifest, "input_io"))
        inputs = [(gds, layout.data), (manifest, assignment.data)]
        verdict = verify.verify(layout, assignment)
        result.update(
            verifier_ok=verdict["ok"],
            code=verdict["code"],
            verdict=verdict,
            top=verdict.get("top"),
            gds_sha256=hashlib.sha256(layout.data).hexdigest(),
            manifest_sha256=hashlib.sha256(assignment.data).hexdigest(),
        )
        if receipt is not None:
            data = _read(receipt, "receipt_io")
            inputs.append((receipt, data))
            result["receipt_sha256"] = hashlib.sha256(data).hexdigest()
            _check_receipt(data, verdict)
        regions, diagnostic = _regions(layout.data, assignment.data, verdict)
        metadata = {
            **verdict,
            "reason": verdict.get("detail", "Verified"),
            "diagnostic": diagnostic,
            "receipt_sha256": result["receipt_sha256"],
        }
        counts = {name: region.count() for name, region in regions.items()}
        digest = _publish(output, metadata, regions, inputs)
        result.update(
            created=True,
            diagnostic=diagnostic,
            report_sha256=digest,
            counts=counts,
            count=sum(counts.values()),
        )
    except Blocked as exc:
        result["error"] = str(exc)
    except (RuntimeError, verify.Rejected):
        result["error"] = "geometry_mismatch"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        allow_abbrev=False,
        epilog=(
            "Exit 0 means a new report was created and checked. Inspect verifier_ok "
            "separately for the die result. Exit 1 means blocked, 2 incorrect usage."
        ),
    )
    parser.add_argument("gds", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output", type=Path, help="New .lyrdb path")
    parser.add_argument("--receipt", type=Path, help="Saved single-die verifier JSON")
    args = parser.parse_args()
    result = export(args.gds, args.manifest, args.output, args.receipt)
    print(_json(result))
    return 0 if result["created"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
