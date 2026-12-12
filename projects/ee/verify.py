"""Verify a saved wafer.space GF180 GDS against a separately assigned die ID."""

import argparse
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pya
import qrcode
import zxingcpp

QR_CELL = "gf180mcu_ws_ip__qrcode_id"
LEGACY_CELL = "gf180mcu_ws_ip__id"
MODULES = 21
PITCH = 6800
CHAMFER = 1360
SPAN = PITCH * MODULES
WINDOW = [26000, 26000, 168800, 168800]
ORIENTATIONS = ("R0", "R90", "R180", "R270", "M0", "M45", "M90", "M135")
FIELDS = {"schema", "die_id", "top", "mode", "orientation", "window_nm"}


class Rejected(Exception):
    """An expected failure with a stable, machine-readable reason."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def require(condition: bool, code: str, detail: str) -> None:
    if not condition:
        raise Rejected(code, detail)


def unique_object(pairs: list[tuple]) -> dict:
    obj = {}
    for key, value in pairs:
        require(key not in obj, "manifest", f"Duplicate field {key!r}")
        obj[key] = value
    return obj


@dataclass(frozen=True)
class Assignment:
    die_id: str
    top: str
    mode: str
    orientation: str

    @property
    def placement(self) -> pya.Trans:
        index = ORIENTATIONS.index(self.orientation)
        rotation = pya.Trans(index % 4, index >= 4, 0, 0)
        box = rotation * pya.Box(0, 0, SPAN, SPAN)
        return pya.Trans(WINDOW[0] - box.left, WINDOW[1] - box.bottom) * rotation


def parse_manifest(data: bytes) -> Assignment:
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
    except (ValueError, RecursionError) as exc:
        raise Rejected("manifest", "Expected a UTF-8 JSON object") from exc

    require(type(obj) is dict and set(obj) == FIELDS, "manifest", "Wrong fields")
    require(type(obj["schema"]) is int and obj["schema"] == 1, "manifest", "Bad schema")
    for field in ("die_id", "top", "mode", "orientation"):
        require(isinstance(obj[field], str), "manifest", f"Expected string {field}")
    require(
        bool(re.fullmatch(r"[A-Z0-9]{8}", obj["die_id"])),
        "manifest",
        "Expected eight uppercase ASCII letters or digits",
    )
    require(
        bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.$-]{0,31}", obj["top"])),
        "manifest",
        "Invalid GDS top name",
    )
    require(obj["mode"] in ("named", "flat"), "manifest", "Invalid mode")
    require(obj["orientation"] in ORIENTATIONS, "manifest", "Unknown orientation")
    require(
        obj["window_nm"] == WINDOW and all(type(v) is int for v in obj["window_nm"]),
        "manifest",
        "Expected the GF180 template window in integer nanometres",
    )
    return Assignment(obj["die_id"], obj["top"], obj["mode"], obj["orientation"])


def reference(die_id: str) -> pya.Region:
    """Build ideal metal in local nm using the pinned QR encoding convention."""
    qr = qrcode.QRCode(
        version=1, error_correction=qrcode.constants.ERROR_CORRECT_H, border=0
    )
    qr.add_data(die_id)
    qr.make(fit=False)
    p, c = PITCH, CHAMFER
    points = [
        (c, 0),
        (p - c, 0),
        (p, c),
        (p, p - c),
        (p - c, p),
        (c, p),
        (0, p - c),
        (0, c),
    ]
    octagon = pya.Polygon([pya.Point(*pt) for pt in points])
    ideal = pya.Region()
    for row, modules in enumerate(qr.get_matrix()):
        for column, dark in enumerate(modules):
            if dark:
                ideal.insert(octagon.moved(column * p, (MODULES - 1 - row) * p))
    return ideal.merged()


def check_ancestry(qr: pya.Cell, top: pya.Cell, placement: pya.Trans) -> None:
    """Follow every parent link. A single local SREF can have many top occurrences."""
    node = qr
    total = pya.Trans()
    while node != top:
        parents = iter(node.each_parent_inst())
        link = next(parents, None)
        require(link is not None, "detached", "QR hierarchy does not reach the top")
        instance = link.child_inst()
        parent_index = link.parent_cell_index()
        require(next(parents, None) is None, "duplicate", "Multiple parent references")
        require(instance.size() == 1, "array", "Repeated instance on QR path")
        require(not instance.is_complex(), "transform", "Non-orthogonal or scaled QR")
        total = instance.trans * total
        node = node.layout().cell(parent_index)
    require(total == placement, "placement", f"Actual QR placement is {total}")


def visible_metal(
    top: pya.Cell, layer: int, qr: pya.Cell | None
) -> tuple[pya.Region, pya.Box]:
    """Clip every physical M5 shape. Check ownership even on fully hidden overlays."""
    window = pya.Box(*WINDOW)
    clip = pya.Region(window)
    shapes = top.begin_shapes_rec_overlapping(layer, window)
    metal = pya.Region()
    foreign = pya.Box()
    for item in shapes.each():
        shape = item.shape()
        require(
            shape.is_polygon()
            or shape.is_simple_polygon()
            or shape.is_box()
            or shape.is_path(),
            "unknown_geometry",
            "Unsupported Metal5 object in window",
        )
        require(not item.trans().is_complex(), "transform", "Scaled or skewed Metal5")
        polygon = shape.polygon
        require(
            polygon is not None and polygon.area() > 0,
            "unknown_geometry",
            "Degenerate Metal5",
        )
        part = pya.Region(polygon.transformed(item.trans())) & clip
        if part.is_empty():
            continue
        if qr is None:
            owned = item.cell_index() == top.cell_index()
        else:
            owned = any(
                step.inst().cell_index == qr.cell_index() for step in item.path()
            )
        if not owned:
            foreign += part.bbox()
        metal.insert(part)
    return metal.merged(), foreign


def coordinates(box: pya.Box) -> list[int]:
    return [box.left, box.bottom, box.right, box.top]


def decode(metal: pya.Region) -> tuple[str | None, str | None]:
    """ZXing sees the observed module coverages, without any reference pixels."""
    areas = metal.rasterize(pya.Point(), pya.Vector(PITCH, PITCH), MODULES, MODULES)
    dark = np.flipud(np.asarray(areas)) > PITCH * PITCH / 2
    pixels = np.where(dark, 0, 255).astype(np.uint8)
    padded = np.pad(pixels, 4, constant_values=255)
    scan = zxingcpp.read_barcode(
        padded.repeat(8, axis=0).repeat(8, axis=1),
        formats=zxingcpp.BarcodeFormat.QRCode,
    )
    if scan is None:
        return None, None
    # Preserve bytes, including leading zeroes and non-printable characters.
    return scan.bytes.decode("ascii", errors="replace"), scan.ec_level


def inspect(layout: pya.Layout, spec: Assignment, report: dict) -> None:
    require(layout.dbu == 0.001, "dbu", "Expected 1 nm database units")
    roots = layout.top_cells()
    require(len(roots) == 1, "tops", "Expected exactly one top cell")
    top = roots[0]
    require(top.name == spec.top, "top", f"Actual top is {top.name!r}")
    require(
        not any(c.is_ghost_cell() for c in layout.each_cell()),
        "unresolved",
        "Missing cell definition",
    )
    require(layout.cell(LEGACY_CELL) is None, "legacy", "Legacy QR cell present")
    qr = layout.cell(QR_CELL)
    if spec.mode == "named":
        require(
            qr is not None and qr != top, "missing_qr", "Expected a named QR instance"
        )
        check_ancestry(qr, top, spec.placement)
    else:
        require(qr is None, "mode", "Flat mode forbids a named QR cell")
    layer = layout.find_layer(81, 0)
    require(layer is not None, "missing_metal", "Missing Metal5 (81/0)")
    visible, foreign = visible_metal(top, layer, qr)
    actual = visible.transformed(spec.placement.inverted())
    decoded, ec = decode(actual)
    ideal = reference(spec.die_id)
    missing, extra = ideal - actual, actual - ideal
    report.update(
        decoded_id=decoded,
        ecc=ec,
        missing_nm2=missing.area(),
        extra_nm2=extra.area(),
        foreign_metal=not foreign.empty(),
    )
    # Local QR coordinates are useful for decoding. Report discrepancies in
    # top-cell coordinates so engineers can zoom to the fault in the saved die.
    for kind, region in (("missing", missing), ("extra", extra)):
        if not region.is_empty():
            report[f"{kind}_bbox_nm"] = coordinates(spec.placement * region.bbox())
    if not foreign.empty():
        report["foreign_bbox_nm"] = coordinates(foreign)
        raise Rejected("overlay", "Metal5 from outside the declared QR source")
    if qr is not None:
        local = pya.Region(qr.begin_shapes_rec(layer))
        outside = local ^ actual
        if not outside.is_empty():
            report["outside_bbox_nm"] = coordinates(spec.placement * outside.bbox())
            raise Rejected("bounds", "QR metal extends outside the window")
    require(decoded is not None, "unreadable", "ZXing could not decode the observed QR")
    require(decoded == spec.die_id, "identity", "Decoded ID differs from assignment")
    require(ec == "H", "ecc", "Unexpected error correction level")
    require(
        missing.is_empty() and extra.is_empty(),
        "geometry",
        "Metal5 differs from the ideal QR",
    )


def check_framing(data: bytes) -> None:
    """KLayout stops at the first ENDLIB. Require exactly one unpadded stream."""
    require(
        data.startswith(b"\x00\x06\x00\x02") and data.endswith(b"\x00\x04\x04\x00"),
        "gds",
        "Expected unpadded GDSII with HEADER and ENDLIB",
    )
    offset, end = 6, len(data) - 4
    # Walk only headers. A coordinate can contain the ENDLIB byte sequence.
    while offset < end:
        length = (data[offset] << 8) | data[offset + 1]
        if length < 4 or length & 1 or offset + length > end:
            raise Rejected("gds", f"Invalid record length at byte {offset}")
        if data[offset + 2] in (0, 4):
            raise Rejected("gds", f"Unexpected HEADER or ENDLIB at byte {offset}")
        offset += length
    require(offset == end, "gds", "Incomplete GDSII stream")


def verify(gds: Path, manifest: Path) -> dict:
    """Hash and parse the same bytes so the verdict refers to this exact artifact."""
    report = {"ok": False}
    try:
        manifest_bytes = manifest.read_bytes()
        report["manifest_sha256"] = hashlib.sha256(manifest_bytes).hexdigest()
        spec = parse_manifest(manifest_bytes)
        report.update(
            expected_id=spec.die_id,
            top=spec.top,
            mode=spec.mode,
            orientation=spec.orientation,
        )
        data = gds.read_bytes()
        report["gds_sha256"] = hashlib.sha256(data).hexdigest()
        check_framing(data)
        layout = pya.Layout()
        try:
            layout.read_bytes(data)
        except RuntimeError as exc:
            raise Rejected("gds", "KLayout could not parse GDSII") from exc
        del data
        inspect(layout, spec, report)
    except Rejected as exc:
        report.update(code=exc.code, detail=str(exc))
    except OSError as exc:
        report.update(code="io", detail=str(exc))
    except RuntimeError as exc:
        report.update(code="layout_error", detail=str(exc))
    else:
        report.update(ok=True, code="verified")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gds", type=Path)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    report = verify(args.gds, args.manifest)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
