"""Locate the nine historical Run 2 Metal5 ID discrepancies in reticle coordinates."""

import argparse
import hashlib
import json
import math
import os
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

import pya

if TYPE_CHECKING or not __package__:
    import markers
else:
    from . import markers

# The frozen run2 module imports its sibling verify by name.
sys.path.insert(0, str(markers.EE))
try:
    import run2
finally:
    sys.path.pop(0)

verify = run2.verify
if (
    Path(run2.__file__).resolve() != markers.EE / "run2.py"
    or Path(verify.__file__).resolve() != markers.EE / "verify.py"
):
    raise ImportError("Expected the frozen Run 2 verifier")

FINDINGS = markers.EE / "batch_evidence" / "run2.json"
FINDINGS_SHA = "e5b6d5aa48297915889168e60dee9a431408276344526a75d5b3465953b8b35e"
GENERATOR = "GF180 Die ID Verifier - Run 2"
TOP = "reticle"
DBU = 0.001
Geometry = dict[tuple[str, str], pya.Region]


def _require(condition: bool, code: str = "report_invalid") -> None:
    if not condition:
        raise markers.Blocked(code)


def _findings() -> dict:
    data = markers._read(FINDINGS, "findings_io")
    _require(hashlib.sha256(data).hexdigest() == FINDINGS_SHA, "findings_changed")
    return json.loads(data)


def _sources(checkout: Path) -> None:
    for name in (
        "data/manifest.csv",
        "reticle_analysis_map.csv",
        "projects.json",
        "layout/G802-part-aa",
        "layout/G802-part-ab",
    ):
        path = checkout / name
        _require(not path.is_symlink() and path.is_file(), "input_io")


def _transforms(top: pya.Cell, cells: dict) -> dict[str, pya.Trans]:
    """Expand instance arrays. A mapped cell name must locate exactly one die."""
    locations = {}
    for inst in top.each_inst():
        name = inst.cell.name
        if name not in cells:
            continue
        _require(not inst.is_complex(), "complex_placement")
        for transform in inst.cell_inst.each_trans():
            _require(name not in locations, "ambiguous_placement")
            locations[name] = transform
    _require(locations.keys() == cells.keys(), "missing_placement")
    return locations


def _hierarchy(die: pya.Cell, qr: pya.Cell) -> list[str]:
    """Trace the actual QR instance to the mapped die, including wrappers."""
    verify.check_ancestry(qr, die, pya.Trans(*verify.WINDOW[:2]))
    path = [qr.name]
    while qr != die:
        link = next(qr.each_parent_inst())
        qr = die.layout().cell(link.parent_cell_index())
        path.append(qr.name)
    return [TOP, *reversed(path)]


def _project(die: pya.Cell, transform: pya.Trans, row: dict) -> tuple[dict, Geometry]:
    """Measure the die subtree and confirm the same metal at the reticle root."""
    layout = die.layout()
    layer = layout.find_layer(81, 0)
    qr = layout.cell(row["qr_cell"]) if row["qr_cell"] else None
    _require(
        row["status"] in {"placeholder", "stale"}
        and row["cell_name"] == die.name
        and row["code"] != "FC01"
        and qr is not None
        and row["placement_ok"]
        and row["decoded_mask_ok"]
        and not row["foreign_metal"]
        and row["qr_to_window_xor_nm2"] == 0,
        "untrusted_placement",
    )
    hierarchy = _hierarchy(die, qr)
    visible, foreign = verify.visible_metal(die, layer, qr)
    box = transform * pya.Box(*verify.WINDOW)
    clip = pya.Region(box)
    top = layout.top_cell()
    # The recursive iterator selects by bounding box. Check true clipped geometry,
    # including a sibling or reticle polygon hidden inside otherwise matching metal.
    for part in top.begin_shapes_rec_overlapping(layer, box).each():
        owner = next(iter(part.path()), None)
        if owner is not None and owner.inst().cell_index == die.cell_index():
            continue
        shape = part.shape()
        _require(
            not part.trans().is_complex()
            and (
                shape.is_box()
                or shape.is_polygon()
                or shape.is_simple_polygon()
                or shape.is_path()
            ),
            "foreign_reticle_metal",
        )
        poly = shape.polygon
        _require(
            poly is not None
            and poly.area2() > 0
            and (pya.Region(poly.transformed(part.trans())) & clip).is_empty(),
            "foreign_reticle_metal",
        )
    iterator = top.begin_shapes_rec_overlapping(layer, box)
    actual = pya.Region(iterator) & clip
    _require(
        foreign.empty() and (actual ^ visible.transformed(transform)).is_empty(),
        "reticle_mismatch",
    )
    qr_to_root = transform * pya.Trans(*verify.WINDOW[:2])
    expected = verify.reference(row["expected_id"]).transformed(qr_to_root)
    decoded = verify.reference(row["observed_id"]).transformed(qr_to_root)
    _require((decoded ^ actual).is_empty(), "decoded_mask_mismatch")
    record = {
        key: row[key]
        for key in (
            "cell_name",
            "code",
            "status",
            "expected_id",
            "observed_id",
            "qr_cell",
        )
    }
    record.update(
        hierarchy=hierarchy,
        transform={
            "orientation": verify.ORIENTATIONS[transform.rot],
            "offset_nm": [transform.disp.x, transform.disp.y],
        },
        window_nm=verify.coordinates(box),
        counts={},
    )
    geometry = {}
    for name, original in (
        ("MISSING", expected - actual),
        ("EXTRA", actual - expected),
    ):
        kind = name.lower()
        components = original.merged(True, 1)
        area = run2.area_nm2(components)
        _require(
            not components.is_empty()
            and area == row[f"{kind}_nm2"]
            and (components ^ original).is_empty(),
            "geometry_mismatch",
        )
        record[f"{kind}_nm2"] = area
        record[f"{kind}_bbox_nm"] = verify.coordinates(components.bbox())
        record["counts"][name] = components.count()
        geometry[die.name, name] = components
    record["count"] = sum(record["counts"].values())
    return record, geometry


def _build(checkout: Path) -> tuple[dict, Geometry]:
    frozen = _findings()
    _sources(checkout)
    cells, metadata = run2.assignments(
        run2.pinned(checkout, "data/manifest.csv"),
        run2.pinned(checkout, "reticle_analysis_map.csv"),
        run2.pinned(checkout, "projects.json"),
    )
    layout = run2.load_reticle(run2.pinned(checkout, "G802.oas"))
    dies = run2.placements(layout, cells)
    positions = _transforms(layout.top_cell(), cells)
    rows = [run2.observe(dies[name], cells[name]) for name in sorted(cells)]
    _require(
        frozen["reproduced"]
        and frozen["input_sha256"] == run2.HASHES
        and metadata == frozen["metadata"]
        and run2.summarize(rows) == frozen["summary"]
        and all(run2.historical_match(r) for r in rows)
        and markers._json({"rows": rows})
        == markers._json({"rows": frozen["placements"]}),
        "findings_mismatch",
    )
    placements, unresolved = [], []
    geometry: Geometry = {}
    for row in rows:
        name = row["cell_name"]
        if row["status"] == "exact":
            continue
        if row["code"] == "FC01":
            unresolved.append(
                {
                    key: row[key]
                    for key in ("code", "cell_name", "status", "assignment_requirement")
                }
                | {"count": 0}
            )
            continue
        record, pieces = _project(dies[name], positions[name], row)
        placements.append(record)
        geometry.update(pieces)
    _require(
        len(placements) == 9 and len(geometry) == 18 and len(unresolved) == 1,
        "coverage_mismatch",
    )
    counts = {
        key: sum(row["counts"][key] for row in placements) for key in markers.CATEGORIES
    }
    return {
        "schema": 1,
        "top": TOP,
        "layer": "81/0",
        "input_sha256": run2.HASHES,
        "findings_sha256": FINDINGS_SHA,
        "coverage": frozen["summary"],
        "count": sum(counts.values()),
        "counts": counts,
        "placements": placements,
        "unresolved": unresolved,
    }, geometry


def _label(record: dict, direction: str) -> str:
    return (
        f"{record['cell_name']} | {direction} | {record['status']} | "
        f"expected {record['expected_id']} | observed {record['observed_id']} | "
        f"{record['qr_cell']}"
    )


def _save(path: Path, metadata: dict, geometry: Geometry) -> None:
    db = pya.ReportDatabase(GENERATOR)
    db.generator = GENERATOR
    db.top_cell_name = TOP
    db.description = markers._json(metadata)
    cell = db.create_cell(TOP)
    for row in metadata["placements"]:
        name = row["cell_name"]
        placement = db.create_category(name)
        placement.description = " / ".join(row["hierarchy"])
        for direction, description in markers.CATEGORIES.items():
            category = db.create_category(placement, direction)
            category.description = description
            for poly in geometry[name, direction].each():
                item = db.create_item(cell.rdb_id(), category.rdb_id())
                item.add_value(pya.RdbItemValue(poly.to_dtype(DBU)))
                item.add_value(pya.RdbItemValue(_label(row, direction)))
    db.save(str(path))


def _validate(path: Path, metadata: dict, geometry: Geometry) -> None:
    db = pya.ReportDatabase("reload")
    db.load(str(path))
    _require(db.description == markers._json(metadata) and db.generator == GENERATOR)
    _require(not db.original_file and db.top_cell_name == TOP)
    _require([c.name() for c in db.each_cell()] == [TOP])
    _require(db.num_items() == metadata["count"] and db.num_items_visited() == 0)
    entries = ET.parse(path).findall("./items/item")
    _require(len(entries) == db.num_items())
    for entry in entries:
        _require([m.text for m in entry.findall("multiplicity")] == ["1"])
    rows = {p["cell_name"]: p for p in metadata["placements"]}
    _require(sorted(c.name() for c in db.each_category()) == sorted(rows))
    for parent in db.each_category():
        name = parent.name()
        row = rows[name]
        _require(parent.description == " / ".join(row["hierarchy"]))
        children = list(parent.each_sub_category())
        _require(sorted(c.name() for c in children) == sorted(markers.CATEGORIES))
        for category in children:
            direction = category.name()
            _require(category.description == markers.CATEGORIES[direction])
            _require(not list(category.each_sub_category()))
            region = geometry[name, direction]
            remaining = Counter(pya.Polygon(p).to_s() for p in region.each())
            restored = pya.Region()
            for item in category.each_item():
                _require(db.cell_by_id(item.cell_id()).name() == TOP)
                _require(
                    not item.tags_str and not item.comment and not item.has_image()
                )
                values = list(item.each_value())
                _require(
                    len(values) == 2
                    and values[0].is_polygon()
                    and values[1].is_string()
                )
                _require(values[1].string() == _label(row, direction))
                micron = values[0].polygon()
                for edge in micron.each_edge():
                    for nm in (edge.p1.x * 1000, edge.p1.y * 1000):
                        _require(math.isfinite(nm) and abs(nm - round(nm)) <= 1e-7)
                polygon = micron.to_itype(DBU)
                key = polygon.to_s()
                _require(remaining[key] > 0)
                remaining[key] -= 1
                restored.insert(polygon)
            _require(not any(remaining.values()) and (restored ^ region).is_empty())


def _publish(checkout: Path, output: Path, metadata: dict, geometry: Geometry) -> str:
    with TemporaryDirectory(dir=output.parent, prefix=".run2-") as folder:
        staged = Path(folder) / "markers.lyrdb"
        _save(staged, metadata, geometry)
        data = staged.read_bytes()
        _validate(staged, metadata, geometry)
        # Confirm all logical inputs again before the exclusive publication step.
        try:
            _sources(checkout)
            _findings()
            for name in run2.HASHES:
                run2.pinned(checkout, name)
        except (markers.Blocked, run2.EvidenceError) as exc:
            raise markers.Blocked("inputs_changed") from exc
        _require(markers._read(staged, "report_invalid") == data)
        output.hardlink_to(staged)
        return hashlib.sha256(data).hexdigest()


def export(checkout: Path, output: Path) -> dict:
    """Create a new diagnostic report only after all pinned observations agree."""
    try:
        _require(output.suffix == ".lyrdb", "output_extension")
        _require(not os.path.lexists(output), "output_exists")
        metadata, geometry = _build(checkout)
        digest = _publish(checkout, output, metadata, geometry)
        return {**metadata, "created": True, "error": None, "report_sha256": digest}
    except markers.Blocked as exc:
        error = str(exc)
    except run2.EvidenceError:
        error = "pinned_evidence_mismatch"
    except FileExistsError:
        error = "output_exists"
    except OSError:
        error = "output_io"
    except (RuntimeError, verify.Rejected, ET.ParseError):
        error = "inspection_failed"
    return {"created": False, "error": error, "report_sha256": None, "count": None}


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        allow_abbrev=False,
        epilog="Exit 0 means a checked report was created, 1 blocked, 2 incorrect usage.",
    )
    parser.add_argument("checkout", type=Path, help="Local pinned Run 2 checkout")
    parser.add_argument("output", type=Path, help="New .lyrdb path")
    args = parser.parse_args()
    result = export(args.checkout, args.output)
    print(markers._json(result))
    return 0 if result["created"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
