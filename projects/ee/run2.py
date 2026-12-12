"""Reproduce observations in the public Run 2 reticle. Exit 0 means reproduced."""

import argparse
import csv
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import pya

import verify

HASHES = {
    "data/manifest.csv": "55ed120eae661e6eccf071c16f9683bdd2a04cf87df0a1f73559c842fc0b4569",
    "reticle_analysis_map.csv": "475c0127c553f2e72a7d051140e4ad42332113332c83d20191b2553823c26e56",
    "projects.json": "5fac178f96daef6fa65e1df6d29845aca8dd7ac952b7238d3095531ae3878406",
    "G802.oas": "bbc4661f6ac53f15c09c3f8afd88bb8c3a39dd94de9ab76bbae613af2a841fe1",
}
QR_NAME = re.compile(r"gf180mcu_ws_ip__(qrcode_id|id)(?:\$[0-9]+)?")
REPEATED = {"AMM1", "GD04", "MEME"}
PLACEHOLDERS = {"GD04", "HZ80", "QZ80", "T26A", "T26B", "TQVA", "TQVC"}
SCOPE = (
    "Historical public die subtrees on reticle Metal5 only. "
    "No per-die GDS, independent release review or physical sign-off."
)


class EvidenceError(ValueError):
    """The pinned evidence or its required coverage could not be established."""


def pinned(root: Path, name: str) -> bytes:
    """Hash the bytes that will be parsed. Never write the joined OAS to disk."""
    paths = (
        ("layout/G802-part-aa", "layout/G802-part-ab")
        if name == "G802.oas"
        else (name,)
    )
    try:
        data = b"".join((root / path).read_bytes() for path in paths)
    except OSError as exc:
        raise EvidenceError(f"Cannot read {name}") from exc
    if hashlib.sha256(data).hexdigest() != HASHES[name]:
        raise EvidenceError(f"SHA-256 mismatch for {name}")
    return data


def assignments(manifest: bytes, mapping: bytes, projects: bytes) -> tuple[dict, dict]:
    """Join public CODE and TOP to distinct placements in the tiled density map."""
    records = json.loads(projects)["projects"]
    public = {}
    missing, mismatched = [], []
    matched = 0
    for row in csv.DictReader(io.StringIO(manifest.decode())):
        code = row["CODE"]
        if row["VISIBILITY"] != "Public" or code in public or code not in records:
            raise EvidenceError("Invalid or duplicate public project")
        public[code] = row["TOP"]
        precheck = records[code].get("precheck")
        if precheck is None:
            missing.append(code)
        elif precheck["artefact_sha256"]["output_gds"] == row["SHA256"]:
            matched += 1
        else:
            mismatched.append(code)
    cells = {}
    for row in csv.DictReader(io.StringIO(mapping.decode())):
        code, name = row["slot_id"], row["cell_name"]
        if code not in public or not re.fullmatch(
            re.escape(f"{code}_{public[code]}") + r"_[0-9]+_[0-9]+", name
        ):
            raise EvidenceError("Slot and cell name disagree with the public manifest")
        cells[name] = code
    if set(cells.values()) != set(public):
        raise EvidenceError("A public project is absent from the map")
    return cells, {
        "matching_output_gds_hashes": matched,
        "missing_precheck": sorted(missing),
        "mismatched_output_gds_hashes": sorted(mismatched),
    }


def load_reticle(data: bytes) -> pya.Layout:
    layers = pya.LayerMap()
    layers.map("81/0", 0)
    options = pya.LoadLayoutOptions()
    options.set_layer_map(layers, False)
    layout = pya.Layout()
    layout.read_bytes(data, options)
    if (
        layout.dbu != 0.001
        or [cell.name for cell in layout.top_cells()] != ["reticle"]
        or layout.find_layer(81, 0) is None
    ):
        raise EvidenceError("Expected Run 2 reticle with 1 nm units and Metal5")
    return layout


def placements(layout: pya.Layout, cells: dict[str, str]) -> dict[str, pya.Cell]:
    """Require one direct instance per mapped public die, including repeated codes."""
    found = {}
    codes = set(cells.values())
    for inst in layout.top_cell().each_inst():
        name = inst.cell.name
        if name.partition("_")[0] not in codes:
            continue
        if name not in cells or name in found or inst.size() != 1:
            raise EvidenceError("Unexpected or duplicated public die placement")
        found[name] = inst.cell
    if found.keys() != cells.keys():
        raise EvidenceError("Mapped public die absent from the reticle")
    return found


def area_nm2(region: pya.Region) -> int | float:
    """Preserve half-square-nanometre triangles in diagnostics on the 1 nm grid."""
    twice = sum(polygon.area2() for polygon in region.each_merged())
    return twice / 2 if twice % 2 else twice // 2


def window_stats(actual: pya.Region) -> dict:
    """Describe the window even when the project has no known ID cell."""
    pitch = verify.PITCH
    n = verify.MODULES
    samples = actual.rasterize(pya.Point(), pya.Vector(pitch, pitch), n, n)
    coverage = [area / (pitch * pitch) for line in samples for area in line]
    return {
        "metal_islands": sum(1 for _ in actual.each_merged()),
        "modules": len(coverage),
        "dark_modules": sum(bool(fraction > 0.5) for fraction in coverage),
        "min_coverage_percent": round(float(min(coverage)) * 100, 2),
        "max_coverage_percent": round(float(max(coverage)) * 100, 2),
    }


def fill_stats(die: pya.Cell, layer: int) -> dict:
    """Count source fill boxes before clipping and merging coincident instances."""
    iterator = die.begin_shapes_rec_overlapping(layer, pya.Box(*verify.WINDOW))
    squares = []
    other = 0
    for item in iterator.each():
        bounds = item.trans() * item.shape().bbox()
        if (
            item.cell().name.startswith("Metal5_fill_cell")
            and item.shape().is_box()
            and bounds.width() == bounds.height() == 2000
        ):
            squares.append(tuple(verify.coordinates(bounds)))
        else:
            other += 1
    return {
        "fill_squares_2000_nm": len(squares),
        "distinct_fill_positions": len(set(squares)),
        "other_shapes": other,
    }


def observe(die: pya.Cell, code: str) -> dict:
    """Measure metal in the die-local window, including when no QR cell is found."""
    layout = die.layout()
    layer = layout.find_layer(81, 0)
    candidates = [
        layout.cell(index)
        for index in die.called_cells()
        if QR_NAME.fullmatch(layout.cell(index).name)
    ]
    if len(candidates) > 1:
        raise EvidenceError("Ambiguous QR cells in public die")
    qr = candidates[0] if candidates else None
    kind = "absent"
    placement = pya.Trans(*verify.WINDOW[:2])
    placement_error = None
    if qr is not None:
        kind = "named" if qr.name.startswith(verify.QR_CELL) else "legacy"
        try:
            verify.check_ancestry(qr, die, placement)
        except verify.Rejected as exc:
            placement_error = exc.code

    visible, foreign = verify.visible_metal(die, layer, qr)
    actual = visible.transformed(placement.inverted())
    expected = "G802" + code
    ideal = verify.reference(expected)
    missing, extra = ideal - actual, actual - ideal
    missing_area, extra_area = area_nm2(missing), area_nm2(extra)
    observed, ecc = verify.decode(actual)
    # A placeholder or stale ID can be geometrically intact in its own right.
    decoded_mask_ok = None
    if observed and re.fullmatch("[A-Z0-9]{8}", observed):
        decoded_mask_ok = (actual ^ verify.reference(observed)).is_empty()
    outside = None
    if qr is not None:
        local = pya.Region(qr.begin_shapes_rec(layer))
        outside = local ^ actual
    if outside is None:
        status = "unresolved"
    elif (
        placement_error
        or not foreign.empty()
        or not outside.is_empty()
        or ecc != "H"
        or not decoded_mask_ok
    ):
        status = "mismatch"
    elif (
        observed == expected
        and missing.is_empty()
        and extra.is_empty()
        and kind == "named"
    ):
        status = "exact"
    elif observed == "00000000":
        status = "placeholder"
    elif observed == "G801" + code:
        status = "stale"
    else:
        status = "mismatch"
    row = {
        "code": code,
        "cell_name": die.name,
        "expected_id": expected,
        "observed_id": observed,
        "ecc": ecc,
        "qr_kind": kind,
        "qr_cell": qr.name if qr is not None else None,
        "placement_ok": placement_error is None if qr is not None else None,
        "placement_error": placement_error,
        "ownership_reference": "qr_cell" if qr is not None else "die_cell",
        "foreign_metal": not foreign.empty(),
        "decoded_mask_ok": decoded_mask_ok,
        "visible_nm2": area_nm2(visible),
        "missing_nm2": missing_area,
        "extra_nm2": extra_area,
        "xor_nm2": missing_area + extra_area,
        "qr_to_window_xor_nm2": area_nm2(outside) if outside is not None else None,
        "status": status,
    }
    if status == "unresolved":
        row["window_stats"] = window_stats(actual) | fill_stats(die, layer)
        row["assignment_requirement"] = "unknown"
    return row


def summarize(rows: list[dict]) -> dict:
    per_project = defaultdict(set)
    counts: Counter[str] = Counter()
    for row in rows:
        per_project[row["code"]].add(row["status"])
        counts[row["code"]] += 1
    return {
        "projects": len(per_project),
        "placements": len(rows),
        "by_placement": dict(Counter(row["status"] for row in rows)),
        "by_project": dict(
            Counter(
                next(iter(statuses)) if len(statuses) == 1 else "mixed"
                for statuses in per_project.values()
            )
        ),
        "repeated_codes": {code: n for code, n in counts.items() if n > 1},
    }


def historical_match(row: dict) -> bool:
    """Check the identities of the affected projects, not just aggregate counts."""
    code = row["code"]
    if code == "FC01":
        # This is a measured exception. No independent ID disposition is available.
        return (
            row["status"] == "unresolved"
            and row["qr_kind"] == "absent"
            and row["observed_id"] is None
            and row["ecc"] is None
            and row["window_stats"]["dark_modules"] == 0
            and row["window_stats"]["fill_squares_2000_nm"] == 1350
            and row["window_stats"]["distinct_fill_positions"] == 1300
            and row["window_stats"]["other_shapes"] == 0
            and row["foreign_metal"]
            and row["visible_nm2"] == 5_126_890_000
            and row["missing_nm2"] == 6_757_278_600
            and row["extra_nm2"] == 2_865_519_000
        )
    if code in PLACEHOLDERS:
        return row["status"] == "placeholder" and row["qr_kind"] == "legacy"
    if code == "WSLG":
        return row["status"] == "stale" and row["qr_kind"] == "legacy"
    return row["status"] == "exact"


def run(root: Path) -> dict:
    cells, metadata = assignments(
        pinned(root, "data/manifest.csv"),
        pinned(root, "reticle_analysis_map.csv"),
        pinned(root, "projects.json"),
    )
    layout = load_reticle(pinned(root, "G802.oas"))
    dies = placements(layout, cells)
    rows = [observe(dies[name], cells[name]) for name in sorted(cells)]
    summary = summarize(rows)
    checks = {
        "coverage": (
            summary["placements"] == 43
            and summary["projects"] == 40
            and summary["repeated_codes"] == dict.fromkeys(REPEATED, 2)
        ),
        "metadata": (
            metadata["matching_output_gds_hashes"] == 39
            and metadata["missing_precheck"] == ["FC01"]
            and not metadata["mismatched_output_gds_hashes"]
        ),
        "findings": all(historical_match(row) for row in rows),
    }
    return {
        "scope": SCOPE,
        "reproduced": all(checks.values()),
        "checks": checks,
        "input_sha256": HASHES,
        "window_nm": verify.WINDOW,
        "orientation": "R0",
        "metadata": metadata,
        "summary": summary,
        "placements": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, help="Local Run 2 density report")
    args = parser.parse_args()
    try:
        report = run(args.checkout)
    except EvidenceError as exc:
        report = {"scope": SCOPE, "reproduced": False, "error": str(exc)}
    except (RuntimeError, verify.Rejected):
        report = {
            "scope": SCOPE,
            "reproduced": False,
            "error": "Layout inspection failed",
        }
    print(json.dumps(report, sort_keys=True, indent=2))
    return 0 if report["reproduced"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
