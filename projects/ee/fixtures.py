"""Standalone synthetic control and repeatable mutations of saved test layouts."""

import json
from pathlib import Path

import pya

ROOT = Path(__file__).resolve().parent
QR = "gf180mcu_ws_ip__qrcode_id"
# Fixed synthetic G802QZ80 vector, generated with qrcode 8.2, v1-H, border 0.
# No layout or generator code is needed to build the small demo.
VECTOR = """\
#######....#..#######
#.....#..##...#.....#
#.###.#...##..#.###.#
#.###.#...###.#.###.#
#.###.#.##.##.#.###.#
#.....#.....#.#.....#
#######.#.#.#.#######
........#..##........
..##..####.#.##.#....
##.###.#.#.#...#..#..
..##.##.##.#..####...
##..##.###..##.......
..#...###..####.#.###
........##.##.#......
#######.#...#...##.#.
#.....#...###.##..#..
#.###.#....####..####
#.###.#.##.###..####.
#.###.#.#######..##..
#.....#....##..##....
#######....#.##....#.
""".splitlines()


def synthetic() -> pya.Layout:
    layout = pya.Layout()
    layout.dbu = 0.001
    top = layout.create_cell("chip_top")
    qr = layout.create_cell(QR)
    metal = qr.shapes(layout.layer(81, 0))
    corners = [
        (0, 1360),
        (0, 5440),
        (1360, 6800),
        (5440, 6800),
        (6800, 5440),
        (6800, 1360),
        (5440, 0),
        (1360, 0),
    ]
    for y, row in enumerate(reversed(VECTOR)):
        for x, bit in enumerate(row):
            if bit == "#":
                metal.insert(
                    pya.Polygon(
                        [pya.Point(x * 6800 + a, y * 6800 + b) for a, b in corners]
                    )
                )
    top.insert(pya.CellInstArray(qr, pya.Trans(26000, 26000)))
    return layout


def save(layout: pya.Layout, path: Path) -> None:
    options = pya.SaveLayoutOptions()
    options.gds2_write_timestamps = False
    options.write_context_info = False
    layout.write(str(path), options)


def assignment(path: Path, **changes) -> None:
    data = json.loads((ROOT / "manifest.json").read_bytes())
    path.write_text(json.dumps(data | changes, sort_keys=True) + "\n", encoding="utf-8")


# Expected reason, changes to the independent assignment.
CASES = {
    "clean": ("verified", {}),
    "nested_orthogonal": ("verified", {"orientation": "M45"}),
    "flat": ("verified", {"mode": "flat"}),
    "outside_window": ("verified", {}),
    "wrong_assignment": ("identity", {"die_id": "G801QZ80"}),
    "wrong_top": ("top", {"top": "other_top"}),
    "named_as_flat": ("mode", {"mode": "flat"}),
    "flat_as_named": ("missing_qr", {}),
    "legacy": ("legacy", {}),
    "missing_reference": ("missing_qr", {}),
    "detached": ("tops", {}),
    "duplicate": ("duplicate", {}),
    "array": ("array", {}),
    "ancestor_duplicate": ("duplicate", {"orientation": "M45"}),
    "ancestor_array": ("array", {"orientation": "M45"}),
    "offset_1nm": ("placement", {}),
    "undeclared_turn": ("placement", {}),
    "magnified": ("transform", {}),
    "outside_cell": ("bounds", {}),
    "text": ("unknown_geometry", {}),
    "overlay": ("overlay", {}),
    "hidden_overlay": ("overlay", {}),
    "square_module": ("geometry", {}),
    "pinhole_1nm2": ("geometry", {}),
    "missing_module": ("geometry", {}),
    "wrong_dbu": ("dbu", {}),
    "truncated": ("gds", {}),
}


def array(cell: pya.Cell, at: pya.Trans) -> pya.CellInstArray:
    return pya.CellInstArray(
        cell, at, pya.Vector(225000, 0), pya.Vector(0, 225000), 2, 1
    )


def mutate(layout: pya.Layout, case: str) -> None:
    """Use the existing physical cell, including all original non-M5 geometry."""
    top = layout.top_cell()
    qr = layout.cell(QR)
    inst = next(i for i in top.each_inst() if i.cell == qr)
    layer = layout.layer(81, 0)
    shapes = qr.shapes(layer)
    at = pya.Trans(26000, 26000)
    if case in {"clean", "wrong_assignment", "wrong_top", "named_as_flat", "truncated"}:
        return
    if case in {"nested_orthogonal", "ancestor_duplicate", "ancestor_array"}:
        # M0 followed by R90 gives M45. Both bounding boxes occupy the same window.
        inst.delete()
        frame = layout.create_cell("test_frame")
        frame.insert(pya.CellInstArray(qr, pya.Trans(0, True, 0, 142800)))
        turn = pya.Trans(1, False, 168800, 26000)
        if case == "ancestor_array":
            top.insert(array(frame, turn))
        else:
            top.insert(pya.CellInstArray(frame, turn))
            if case == "ancestor_duplicate":
                top.insert(pya.CellInstArray(frame, pya.Trans(450000, 100000)))
    elif case in {"flat", "flat_as_named"}:
        inst.flatten(-1)
        qr.delete()
    elif case == "outside_window":
        top.shapes(layer).insert(pya.Box(1000, 1000, 2000, 2000))
    elif case == "legacy":
        qr.name = "gf180mcu_ws_ip__id"
    elif case == "missing_reference":
        inst.delete()
        qr.delete()
    elif case == "detached":
        inst.delete()
        layout.create_cell("orphan").insert(pya.CellInstArray(qr, at))
    elif case == "duplicate":
        top.insert(pya.CellInstArray(qr, pya.Trans(450000, 100000)))
    elif case == "array":
        inst.delete()
        top.insert(array(qr, at))
    elif case == "offset_1nm":
        inst.trans = pya.Trans(26001, 26000)
    elif case == "undeclared_turn":
        inst.trans = pya.Trans(1, False, 168800, 26000)
    elif case == "magnified":
        inst.cplx_trans = pya.ICplxTrans(1.01, 0, False, 26000, 26000)
    elif case == "outside_cell":
        shapes.insert(pya.Box(-1000, 100, -500, 600))
    elif case == "text":
        top.shapes(layer).insert(pya.Text("unexpected", pya.Trans(30000, 30000)))
    elif case == "overlay":
        top.shapes(layer).insert(pya.Box(75600, 164000, 75700, 164100))
    elif case == "hidden_overlay":
        top.shapes(layer).insert(pya.Box(29400, 165400, 29500, 165500))
    elif case in {"missing_module", "square_module", "pinhole_1nm2"}:
        # Bottom row, column 19 is a dark data module of the fixed fixture.
        target = next(s for s in shapes.each() if s.bbox().p1 == pya.Point(129200, 0))
        bounds = target.bbox()
        if case == "square_module":
            shapes.insert(bounds)
        elif case == "pinhole_1nm2":
            hole = pya.Box(132600, 3400, 132601, 3401)
            shapes.insert(pya.Region(target.polygon) - pya.Region(hole))
        target.delete()
    elif case == "wrong_dbu":
        layout.dbu = 0.002
    else:
        raise ValueError(f"Unknown case {case!r}")


def write_case(layout: pya.Layout, case: str, directory: Path) -> tuple[Path, Path]:
    gds = directory / "die.gds"
    manifest = directory / "assignment.json"
    mutate(layout, case)
    save(layout, gds)
    if case == "truncated":
        with gds.open("r+b") as stream:
            stream.truncate(gds.stat().st_size - 8)
    assignment(manifest, **CASES[case][1])
    return gds, manifest
