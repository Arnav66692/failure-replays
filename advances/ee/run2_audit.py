"""Check Run 2 marker XML independently against root-level Metal5 on the reticle."""

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import pya
import qrcode

if __package__:
    from .run2_view import (
        FROZEN_SHA256,
        baseline,
        digest,
        read_file,
        read_metal,
        require,
    )
else:
    from run2_view import (
        FROZEN_SHA256,
        baseline,
        digest,
        read_file,
        read_metal,
        require,
    )

DIRECTIONS = {
    "MISSING": "Assigned Metal5 (81/0) absent from the saved die",
    "EXTRA": "Saved Metal5 (81/0) absent from the assigned mask",
}


def grid_window(name: str) -> pya.Box:
    """Empirical Run 2 grid, checked against every mapped direct instance."""
    _, col, row = name.rsplit("_", 2)
    x = 60_000 + int(col) * 1_996_000 + 26_000
    y = 60_000 + int(row) * 2_591_000 + 26_000
    return pya.Box(x, y, x + 142_800, y + 142_800)


def mask(payload: str, window: pya.Box) -> pya.Region:
    """Place chamfered modules directly in world coordinates, top row first."""
    qr = qrcode.QRCode(
        version=1, border=0, error_correction=qrcode.constants.ERROR_CORRECT_H
    )
    qr.add_data(payload)
    qr.make(fit=False)
    result = pya.Region()
    for row, bits in enumerate(qr.get_matrix()):
        y = window.top - 3400 - row * 6800
        for column, dark in enumerate(bits):
            if dark:
                x = window.left + 3400 + column * 6800
                result.insert(
                    pya.Polygon(
                        [
                            pya.Point(x + dx, y + dy)
                            for dx, dy in (
                                (-3400, -2040),
                                (-3400, 2040),
                                (-2040, 3400),
                                (2040, 3400),
                                (3400, 2040),
                                (3400, -2040),
                                (2040, -3400),
                                (-2040, -3400),
                            )
                        ]
                    )
                )
    return result.merged()


def read_polygon(value: str) -> pya.Polygon:
    """Read positive micron coordinates, including holes, without float rounding."""
    require(value.startswith("polygon: (") and value.endswith(")"), "Missing polygon")
    points = value[len("polygon: (") : -1]
    require(bool(re.fullmatch(r"[0-9.,;/]+", points)), "Unexpected polygon syntax")

    def convert(match: re.Match) -> str:
        n = match.group()
        require(
            bool(re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,3})?", n)), "Off-grid coordinate"
        )
        units, _, fraction = n.partition(".")
        return str(1000 * int(units) + int(fraction.ljust(3, "0")))

    nm = "(" + re.sub(r"[0-9.]+", convert, points) + ")"
    polygon = pya.Polygon.from_s(nm)
    require(polygon.to_s() == nm and polygon.area2() > 0, "Noncanonical polygon")
    return polygon


def check_description(text: str, frozen: dict, groups: dict) -> None:
    """Reconstruct the canonical JSON independently, including the unresolved exception."""
    placements = []
    totals: Counter = Counter()
    for row in frozen["placements"]:
        name = row["cell_name"]
        if name not in groups:
            continue
        box = grid_window(name)
        entry = {
            key: row[key]
            for key in (
                "cell_name",
                "code",
                "expected_id",
                "observed_id",
                "qr_cell",
                "status",
            )
        }
        counts = {}
        for kind, polygons in groups[name].items():
            bounds = pya.Box()
            for polygon in polygons:
                bounds += polygon.bbox()
            counts[kind] = len(polygons)
            key = kind.lower()
            entry[key + "_bbox_nm"] = coordinates(bounds)
            entry[key + "_nm2"] = row[key + "_nm2"]
        totals.update(counts)
        entry.update(
            hierarchy=["reticle", name, row["qr_cell"]],
            transform={
                "orientation": "R0",
                "offset_nm": [box.left - 26000, box.bottom - 26000],
            },
            window_nm=coordinates(box),
            count=sum(counts.values()),
            counts=counts,
        )
        placements.append(entry)
    expected = {
        "schema": 1,
        "top": "reticle",
        "layer": "81/0",
        "findings_sha256": FROZEN_SHA256,
        "input_sha256": frozen["input_sha256"],
        "coverage": frozen["summary"],
        "placements": placements,
        "count": totals.total(),
        "counts": dict(totals),
        "unresolved": [
            {
                "cell_name": "FC01_TOP_12_6",
                "code": "FC01",
                "status": "unresolved",
                "assignment_requirement": "unknown",
                "count": 0,
            }
        ],
    }
    require(
        text == json.dumps(expected, sort_keys=True, separators=(",", ":")),
        "Report description conflicts with pinned observations or slot coordinates",
    )


def parse_items(data: bytes, targets: dict) -> tuple[dict, str]:
    root = ET.fromstring(data)
    require(
        root.tag == "report-database"
        and [c.tag for c in root]
        == [
            "description",
            "original-file",
            "generator",
            "top-cell",
            "tags",
            "categories",
            "cells",
            "items",
        ]
        and root.findtext("top-cell") == "reticle",
        "Wrong report root",
    )
    require(
        not root.findtext("original-file")
        and root.findtext("generator") == "GF180 Die ID Verifier - Run 2"
        and len(root.findall("./cells/cell")) == 1
        and [c.text for c in root.findall("./cells/cell/name")] == ["reticle"]
        and [c.tag for c in root.findall("./cells/cell/*")]
        == ["name", "variant", "layout-name", "references"]
        and all(
            not (c.text or "").strip() and not len(c)
            for c in [*root.findall("tags"), *root.findall("./cells/cell/*")[1:]]
        ),
        "Wrong report structure",
    )
    parents = root.findall("./categories/category")
    require(
        [c.findtext("name") for c in parents] == sorted(targets),
        "Unexpected placement categories",
    )
    for parent in parents:
        name = parent.findtext("name")
        require(
            [c.tag for c in parent] == ["name", "description", "categories"]
            and not parent.findall("./categories/category/categories/*")
            and parent.findtext("description")
            == f"reticle / {name} / {targets[name]['qr_cell']}"
            and tuple(c.text for c in parent.findall("./categories/category/name"))
            == tuple(DIRECTIONS),
            "Wrong category hierarchy",
        )
        children = parent.findall("./categories/category")
        require(
            len(children) == 2
            and all(
                [c.tag for c in child] == ["name", "description", "categories"]
                and child.findtext("description") == DIRECTIONS[direction]
                for child, direction in zip(children, DIRECTIONS, strict=True)
            ),
            "Wrong category reason",
        )
    groups: dict[str, dict[str, list]] = {
        name: {kind: [] for kind in DIRECTIONS} for name in targets
    }
    for item in root.findall("./items/item"):
        require(
            [c.tag for c in item]
            == [
                "tags",
                "category",
                "cell",
                "visited",
                "multiplicity",
                "comment",
                "image",
                "values",
            ]
            and all(not item.findtext(t) for t in ("tags", "comment", "image"))
            and [c.tag for c in item[-1]] == ["value", "value"],
            "Unexpected item structure",
        )
        name, _, kind = item.findtext("category", "").rpartition(".")
        require(
            name in groups and kind in DIRECTIONS, "Unexpected placement or direction"
        )
        require(
            item.findtext("cell") == "reticle"
            and item.findtext("visited") == "false"
            and item.findtext("multiplicity") == "1",
            "Unexpected item state",
        )
        row = targets[name]
        text = (
            f"text: '{name} | {kind} | {row['status']} | expected {row['expected_id']} | "
            f"observed {row['observed_id']} | {row['qr_cell']}'"
        )
        values = item.findall("values/value")
        require(len(values) == 2 and values[1].text == text, "Wrong item reason")
        groups[name][kind].append(read_polygon(values[0].text or ""))
    return groups, root.findtext("description", "")


def compare(polygons: list, expected: pya.Region) -> int:
    """Reject duplicates, splits and omissions, even if their union is unchanged."""
    actual = pya.Region()
    for poly in polygons:
        actual.insert(poly)
    residual = actual ^ expected
    require(residual.is_empty(), "Reticle polygon XOR is nonempty")
    components = expected.merged(True, 1)
    require(
        Counter(p.to_s() for p in polygons)
        == Counter(pya.Polygon(p).to_s() for p in components.each()),
        "Component multiplicity mismatch",
    )
    return residual.area()


def negative_controls(groups: dict, truth: dict) -> dict:
    """Inject coordinate errors in memory only. Keep the OAS and report untouched."""
    first, second = sorted(name for name in groups if name.startswith("GD04_"))
    markers = groups[first]["MISSING"]
    tests = {
        "shift_one_marker_1nm": [markers[0].moved(1, 0), *markers[1:]],
        "substitute_other_GD04": groups[second]["MISSING"],
        "duplicate_marker": markers + [markers[0]],
    }
    rejected = {}
    for name, mutated in tests.items():
        try:
            compare(mutated, truth[first])
        except ValueError as exc:
            rejected[name] = str(exc)
        else:
            raise ValueError(f"Negative control escaped: {name}")
    return rejected


def coordinates(box: pya.Box) -> list[int]:
    return [box.left, box.bottom, box.right, box.top]


def audit(source: Path, report: Path) -> dict:
    frozen = baseline()
    rows = {r["cell_name"]: r for r in frozen["placements"]}
    targets = {n: r for n, r in rows.items() if r["status"] in ("placeholder", "stale")}
    data = read_file(report)
    groups, description = parse_items(data, targets)
    check_description(description, frozen, groups)
    layout = read_metal(source)
    root = layout.top_cell()
    layer = layout.find_layer(81, 0)
    seen = set()
    for inst in root.each_inst():
        name = inst.cell.name
        if name not in rows:
            continue
        box = grid_window(name)
        require(
            name not in seen
            and inst.size() == 1
            and not inst.is_complex()
            and inst.trans == pya.Trans(box.left - 26000, box.bottom - 26000),
            "Slot grid disagrees with reticle",
        )
        seen.add(name)
    require(seen == rows.keys(), "Missing public placement")

    truth: dict = {}
    verified = []
    controls = 0
    unresolved = []
    totals: Counter = Counter()
    for name, row in sorted(rows.items()):
        window = grid_window(name)
        # Start at the stitched root, including all geometry crossing this window.
        shapes = root.begin_shapes_rec_overlapping(layer, window)
        actual = (pya.Region(shapes) & pya.Region(window)).merged()
        require(
            sum(p.area2() for p in actual.each()) == 2 * row["visible_nm2"],
            "Stitched area disagrees with die measurement",
        )
        if row["code"] == "FC01":
            pixels = actual.rasterize(window.p1, pya.Vector(6800, 6800), 21, 21)
            dark = sum(int(v > 6800**2 / 2) for line in pixels for v in line)
            require(
                dark == 0 and row["status"] == "unresolved",
                "Unexpected FC01 observation",
            )
            unresolved.append(
                {
                    "cell_name": name,
                    "window_nm": coordinates(window),
                    "assignment_requirement": "unknown",
                    "count": 0,
                    "dark_modules": dark,
                    "visible_nm2": row["visible_nm2"],
                }
            )
            continue
        observed = mask(row["observed_id"], window)
        require((actual ^ observed).is_empty(), f"Observed mask differs at {name}")
        if row["status"] == "exact":
            require(row["expected_id"] == row["observed_id"], "Wrong clean control")
            controls += 1
            continue
        assigned = mask(row["expected_id"], window)
        diffs = {"MISSING": assigned - actual, "EXTRA": actual - assigned}
        counts = {}
        residuals = {}
        for kind, diff in diffs.items():
            polygons = groups[name][kind]
            residuals[kind] = compare(polygons, diff)
            require(
                sum(p.area2() for p in diff.each_merged())
                == 2 * row[kind.lower() + "_nm2"],
                "Wrong reticle difference area",
            )
            counts[kind] = len(polygons)
        truth[name] = diffs["MISSING"]
        totals.update(counts)
        verified.append(
            {
                "cell_name": name,
                "window_nm": coordinates(window),
                "counts": counts,
                "missing_xor_nm2": residuals["MISSING"],
                "extra_xor_nm2": residuals["EXTRA"],
            }
        )
    require(
        controls == 33 and len(unresolved) == 1 and len(verified) == 9,
        "Incomplete audit",
    )
    require(data == read_file(report), "Report changed during audit")
    return {
        "report_sha256": digest(data),
        "findings_sha256": FROZEN_SHA256,
        "oas_sha256": frozen["input_sha256"]["G802.oas"],
        "root": "reticle",
        "metal": "81/0",
        "grid_placements": len(seen),
        "clean_windows": controls,
        "placements": verified,
        "unresolved": unresolved,
        "counts": dict(totals),
        "count": totals.total(),
        "negative_controls_rejected": negative_controls(groups, truth),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    try:
        result = audit(args.checkout, args.report)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        ET.ParseError,
    ) as exc:
        print(f"Run 2 audit blocked: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
