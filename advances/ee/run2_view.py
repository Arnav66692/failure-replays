"""Open a verified, local Run 2 report in a read-only KLayout desktop view."""

import hashlib
import json
from pathlib import Path

import pya

HERE = Path(__file__).resolve().parent
FROZEN = HERE.parents[1] / "projects" / "ee" / "batch_evidence" / "run2.json"
FROZEN_SHA256 = "e5b6d5aa48297915889168e60dee9a431408276344526a75d5b3465953b8b35e"
AUDIT_SHA256 = "ccbf768a1baa984a9ed0f2c8c6d39554d36418b7766d2748343a3623e213a1ac"
DEFAULT_CELL = "WSLG_chip_top_10_2"
COLORS = {"MISSING": 0xFF7026, "EXTRA": 0x25D8F2}


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_file(path: Path) -> bytes:
    require(not path.is_symlink() and path.is_file(), "Expected a local regular file")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ValueError("Cannot read input file") from exc


def baseline() -> dict:
    data = read_file(FROZEN)
    require(digest(data) == FROZEN_SHA256, "Frozen Run 2 findings changed")
    return json.loads(data)


def read_metal(source: Path) -> "pya.Layout":
    """Read just Metal5 from the pinned OASIS bytes, without a joined disk copy."""
    data = b"".join(
        read_file(source / "layout" / ("G802-part-" + part)) for part in ("aa", "ab")
    )
    require(
        digest(data) == baseline()["input_sha256"]["G802.oas"], "Wrong Run 2 layout"
    )
    layers = pya.LayerMap()
    layers.map("81/0", 0)
    options = pya.LoadLayoutOptions()
    options.set_layer_map(layers, False)
    layout = pya.Layout(False)
    layout.read_bytes(data, options)
    require(
        not layout.is_editable()
        and layout.dbu == 0.001
        and [cell.name for cell in layout.top_cells()] == ["reticle"]
        and layout.find_layer(81, 0) is not None,
        "Expected a 1 nm read-only reticle with Metal5",
    )
    return layout


def load_report(path: Path, audit: dict) -> "pya.ReportDatabase":
    def check_bytes() -> None:
        require(
            digest(read_file(path)) == audit["report_sha256"],
            "Unaudited report bytes",
        )

    check_bytes()
    db = pya.ReportDatabase("Run 2")
    db.load(str(path))
    check_bytes()
    require(
        db.top_cell_name == "reticle"
        and db.num_items() == audit["count"]
        and db.num_items_visited() == 0,
        "Unexpected report state",
    )
    return db


def audit_receipt() -> dict:
    data = read_file(HERE / "evidence" / "run2_audit.json")
    require(digest(data) == AUDIT_SHA256, "Unexpected coordinate audit")
    return json.loads(data)


def marker_box(shape: "pya.DPolygon") -> "pya.Box":
    # Micron floats can differ by a few ULPs at the reticle boundary.
    # Reject actual off-grid points before testing exact integer containment.
    for edge in shape.each_edge():
        for nm in (1000 * edge.p1.x, 1000 * edge.p1.y):
            require(abs(nm - round(nm)) <= 1e-7, "Off-grid point")
    return shape.to_itype(0.001).bbox()


def focus(source: Path, report: Path, selected: str, browser: bool) -> dict:
    audit = audit_receipt()
    require(audit["findings_sha256"] == FROZEN_SHA256, "Wrong audit baseline")
    rows = {row["cell_name"]: row for row in audit["placements"]}
    require(
        selected in rows, "Select an exact discrepancy cell name, including slot suffix"
    )
    db = load_report(report, audit)
    window = pya.MainWindow.instance()
    view = window.view(window.create_view())
    require(not view.is_editable(), "Use KLayout -ne")
    layout = read_metal(source)
    cv = view.show_layout(layout, False)
    view.add_missing_layers()
    require(view.active_cellview().cell.name == "reticle", "Wrong active cell")
    index = view.add_rdb(db)
    view.max_hier()
    if browser:
        view.show_rdb(index, cv)

    # Keep each highlight in world coordinates. Leaving a marker unvisited is
    # deliberate. Looking at a location is not a human disposition.
    boxes = {name: pya.Box(*row["window_nm"]) for name, row in rows.items()}
    counts = {name: dict.fromkeys(COLORS, 0) for name in rows}
    for item in db.each_item():
        category = db.category_by_id(item.category_id())
        name = category.parent().name()
        kind = category.name()
        shape = next(item.each_value()).polygon()
        box = marker_box(shape)
        require(
            boxes[name].contains(box.p1)
            and boxes[name].contains(box.p2)
            and db.cell_by_id(item.cell_id()).name() == "reticle",
            "Misplaced marker",
        )
        mark = pya.Marker()
        mark.set_polygon(shape)
        mark.color = mark.frame_color = COLORS[kind]
        mark.line_width = 2
        mark.dither_pattern = 3
        view.add_marker(mark)
        counts[name][kind] += 1

    centers = {}
    # Exercise each zoom in headless checks, finishing at the requested site.
    for name in sorted(rows, key=lambda key: key == selected):
        require(counts[name] == rows[name]["counts"], "Missing report items")
        box = boxes[name].to_dtype(0.001)
        view.zoom_box(box.enlarged(12.0, 12.0))
        require(
            view.box().contains(box.p1) and view.box().contains(box.p2),
            "ID window is off screen",
        )
        center = box.center()
        centers[name] = [round(center.x, 3), round(center.y, 3)]
    return {
        "application": pya.Application.instance().version(),
        "editable": view.is_editable(),
        "top": db.top_cell_name,
        "report_sha256": audit["report_sha256"],
        "oas_sha256": baseline()["input_sha256"]["G802.oas"],
        "count": db.num_items(),
        "window_centers_um": centers,
        "selected": selected,
    }


if __name__ == "__main__":
    result = focus(
        Path(globals()["run2_input"]),
        Path(globals()["run2_report"]),
        globals().get("run2_cell", DEFAULT_CELL),
        globals().get("run2_browser", "yes") == "yes",
    )
    print(json.dumps(result, indent=2, sort_keys=True))
