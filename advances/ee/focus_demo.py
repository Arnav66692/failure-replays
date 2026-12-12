"""KLayout -r or -rr macro for the synthetic missing-module example only."""

import hashlib
import json
from pathlib import Path

import pya

# This presenter is specific to the bundled synthetic example.
DEMO_REPORT_SHA256 = "f7e8ce7a2a9e01cd0e01eefa77cc28220311ed950104239aae091cb74b8024d4"


def require(condition: bool, detail: str) -> None:
    if not condition:
        raise ValueError(detail)


def focus(view: "pya.LayoutView") -> dict:
    require(not view.is_editable() and view.num_rdbs() == 1, "Use -ne and one report")
    cell = view.active_cellview()
    db = view.rdb(0)
    report_hash = hashlib.sha256(Path(db.filename()).read_bytes()).hexdigest()
    metadata = json.loads(db.description)
    digest = hashlib.sha256(Path(cell.filename()).read_bytes()).hexdigest()
    require(digest == metadata["gds_sha256"], "Report belongs to different GDS bytes")
    require(
        cell.cell.name == db.top_cell_name == "chip_top"
        and db.num_items() == 1
        and metadata["code"] == "geometry"
        and metadata["decoded_id"] == metadata["expected_id"] == "G802QZ80",
        "Expected the synthetic missing-module example",
    )
    item = next(db.each_item())
    values = list(item.each_value())
    require(
        db.category_by_id(item.category_id()).name() == "MISSING"
        and db.cell_by_id(item.cell_id()).name() == cell.cell.name
        and len(values) == 2
        and values[0].is_polygon()
        and values[1].is_string()
        and "Metal5 differs" in values[1].string(),
        "Missing marker or reason",
    )
    polygon = values[0].polygon()
    shape = polygon.to_itype(0.001)
    box = shape.bbox()
    reference = pya.Polygon(
        [
            pya.Point(156560, 26000),
            pya.Point(155200, 27360),
            pya.Point(155200, 31440),
            pya.Point(156560, 32800),
            pya.Point(160640, 32800),
            pya.Point(162000, 31440),
            pya.Point(162000, 27360),
            pya.Point(160640, 26000),
        ]
    )
    require(
        all(
            abs(v * 1000 - round(v * 1000)) <= 1e-7
            for p in polygon.each_point_hull()
            for v in (p.x, p.y)
        )
        and not polygon.holes()
        and shape == reference,
        "Unexpected top-cell polygon",
    )
    require(report_hash == DEMO_REPORT_SHA256, "Unexpected synthetic report hash")
    # A view-only highlight avoids relying on a particular browser selection.
    highlight = pya.Marker()
    highlight.set_polygon(polygon)
    highlight.color = 0xFF6226
    highlight.frame_color = 0xFF6226
    highlight.line_width = 4
    highlight.dither_pattern = 3
    view.add_marker(highlight)
    view.max_hier()
    # A margin shows the neighboring modules, including the empty site.
    view.zoom_box(box.enlarged(20000, 20000).to_dtype(0.001))
    center = polygon.bbox().center()
    require(view.box().contains(center), "Marker is off screen")
    return {
        "application": pya.Application.instance().version(),
        "editable": view.is_editable(),
        "top": cell.cell.name,
        "gds_sha256": digest,
        "report_sha256": report_hash,
        "visible_center_um": [round(center.x, 3), round(center.y, 3)],
        "marker": values[1].string(),
    }


if __name__ == "__main__":
    print(json.dumps(focus(pya.MainWindow.instance().current_view()), sort_keys=True))
