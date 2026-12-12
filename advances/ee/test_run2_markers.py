"""Exercise reticle projection and checked publication using only synthetic layouts."""

import hashlib
import json
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pya

import run2_markers as r

HERE = Path(__file__).resolve().parent
NAME = "GD04_chip_top_10_7"


def reticle() -> pya.Layout:
    layout = pya.Layout()
    layout.dbu = 0.001
    layout.create_cell("reticle")
    return layout


def add_die(layout: pya.Layout, trans: pya.Trans, name=NAME, suffix="6") -> pya.Cell:
    die = layout.create_cell(name)
    frame = layout.create_cell("wrapper_" + suffix)
    qr = layout.create_cell(r.verify.LEGACY_CELL + "$" + suffix)
    qr.shapes(layout.layer(81, 0)).insert(r.verify.reference("00000000"))
    frame.insert(pya.CellInstArray(qr, pya.Trans(18000, 25000)))
    die.insert(pya.CellInstArray(frame, pya.Trans(8000, 1000)))
    layout.cell("reticle").insert(pya.CellInstArray(die, trans))
    return die


def synthetic_report() -> tuple[dict, r.Geometry]:
    layout = reticle()
    rows = []
    geometry = {}
    for name, suffix, x in [
        (NAME, "6", 20_020_000),
        ("GD04_chip_top_8_7", "5", 16_028_000),
    ]:
        trans = pya.Trans(x, 18_197_000)
        die = add_die(layout, trans, name, suffix)
        record, pieces = r._project(die, trans, r.run2.observe(die, "GD04"))
        rows.append(record)
        geometry.update(pieces)
    return {"placements": rows, "count": sum(row["count"] for row in rows)}, geometry


class Run2Markers(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(dir=HERE)
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.output = self.root / "example.lyrdb"

    def test_eight_root_orientations_and_nested_locator(self):
        layout = reticle()
        die = add_die(layout, pya.Trans())
        root = layout.top_cell()
        inst = next(root.each_inst())
        observed = r.run2.observe(die, "GD04")
        expected = r.verify.reference("G802GD04")
        metal = r.verify.reference("00000000")
        x, y = 28_004_000, 15_606_000
        for rotation in range(8):
            with self.subTest(rotation=rotation):
                trans = pya.Trans(rotation % 4, rotation >= 4, x, y)
                inst.trans = trans
                location = r._transforms(root, {NAME: "GD04"})[NAME]
                record, parts = r._project(die, location, observed)
                self.assertEqual(
                    record["transform"],
                    {
                        "orientation": r.verify.ORIENTATIONS[rotation],
                        "offset_nm": [x, y],
                    },
                )
                self.assertEqual(
                    record["hierarchy"],
                    ["reticle", NAME, "wrapper_6", "gf180mcu_ws_ip__id$6"],
                )
                self.assertEqual(
                    record["window_nm"],
                    r.verify.coordinates(trans * pya.Box(26000, 26000, 168800, 168800)),
                )
                for direction, delta in (
                    ("MISSING", expected - metal),
                    ("EXTRA", metal - expected),
                ):
                    placed = delta.moved(26000, 26000).transformed(trans)
                    self.assertTrue((placed ^ parts[NAME, direction]).is_empty())
                    self.assertEqual(
                        record[direction.lower() + "_bbox_nm"],
                        r.verify.coordinates(placed.bbox()),
                    )

    def test_two_gd04_occurrences_are_distinct_and_repeatable(self):
        metadata, geometry = synthetic_report()
        r._save(self.output, metadata, geometry)
        r._validate(self.output, metadata, geometry)
        other = self.root / "repeat.lyrdb"
        r._save(other, metadata, geometry)
        self.assertEqual(self.output.read_bytes(), other.read_bytes())
        db = pya.ReportDatabase("test")
        db.load(str(other))
        self.assertEqual(db.top_cell_name, "reticle")
        self.assertEqual(db.num_items(), 140)
        self.assertEqual(db.num_items_visited(), 0)
        one, two = json.loads(db.description)["placements"]
        self.assertEqual(one["code"], two["code"])
        self.assertNotEqual(one["qr_cell"], two["qr_cell"])
        self.assertNotEqual(one["window_nm"], two["window_nm"])
        self.assertEqual(
            {c.name() for c in db.each_category()}, {NAME, "GD04_chip_top_8_7"}
        )
        for item in db.each_item():
            category = db.category_by_id(item.category_id())
            name = category.parent().name()
            geo, label = item.each_value()
            self.assertIn(name, label.string())
            self.assertIn(category.name(), label.string())
            self.assertEqual(db.cell_by_id(item.cell_id()).name(), "reticle")
            self.assertTrue(geo.is_polygon())

    def test_missing_complex_and_ambiguous_array_locations_fail(self):
        layout = reticle()
        top = layout.top_cell()
        cells = {NAME: "GD04"}
        with self.assertRaisesRegex(r.markers.Blocked, "missing_placement"):
            r._transforms(top, cells)
        die = add_die(layout, pya.Trans())
        inst = next(top.each_inst())
        inst.cplx_trans = pya.ICplxTrans(1.1, 0, False, 0, 0)
        with self.assertRaisesRegex(r.markers.Blocked, "complex_placement"):
            r._transforms(top, cells)
        inst.delete()
        top.insert(
            pya.CellInstArray(
                die, pya.Trans(), pya.Vector(400000, 0), pya.Vector(0, 0), 2, 1
            )
        )
        with self.assertRaisesRegex(r.markers.Blocked, "ambiguous_placement"):
            r._transforms(top, cells)

    def test_hidden_reticle_overlay_blocks_even_with_same_visible_metal(self):
        layout = reticle()
        die = add_die(layout, pya.Trans())
        row = r.run2.observe(die, "GD04")
        layer = layout.layer(81, 0)
        top = layout.top_cell()
        before = pya.Region(top.begin_shapes_rec(layer)).merged()
        top.shapes(layer).insert(pya.Box(29400, 29400, 29500, 29500))
        after = pya.Region(top.begin_shapes_rec(layer)).merged()
        self.assertTrue((before ^ after).is_empty())
        with self.assertRaisesRegex(r.markers.Blocked, "foreign_reticle_metal"):
            r._project(die, pya.Trans(), row)

    def test_foreign_bbox_only_is_safe_but_translated_intersection_blocks(self):
        layout = reticle()
        die = add_die(layout, pya.Trans())
        row = r.run2.observe(die, "GD04")
        layer = layout.layer(81, 0)
        top = layout.top_cell()
        triangle = pya.Polygon(
            [pya.Point(0, 0), pya.Point(40000, 0), pya.Point(0, 40000)]
        )
        window = pya.Box(*r.verify.WINDOW)
        self.assertTrue(triangle.bbox().overlaps(window))
        self.assertTrue((pya.Region(triangle) & pya.Region(window)).is_empty())
        top.shapes(layer).insert(triangle)
        record, _ = r._project(die, pya.Trans(), row)
        self.assertEqual(record["count"], 70)
        sibling = layout.create_cell("other")
        sibling.shapes(layer).insert(triangle)
        top.insert(pya.CellInstArray(sibling, pya.Trans(20000, 20000)))
        with self.assertRaisesRegex(r.markers.Blocked, "foreign_reticle_metal"):
            r._project(die, pya.Trans(), row)

    def test_no_unknown_or_wrong_placement_is_projected(self):
        layout = reticle()
        die = add_die(layout, pya.Trans())
        row = r.run2.observe(die, "GD04")
        for fields, code in [
            (
                {"code": "FC01", "status": "unresolved", "qr_cell": None},
                "untrusted_placement",
            ),
            ({"placement_ok": False}, "untrusted_placement"),
            ({"missing_nm2": 1}, "geometry_mismatch"),
            ({"observed_id": "G802GD04"}, "decoded_mask_mismatch"),
        ]:
            with (
                self.subTest(fields=fields),
                self.assertRaisesRegex(r.markers.Blocked, code),
            ):
                r._project(die, pya.Trans(), row | fields)
        with self.assertRaisesRegex(r.markers.Blocked, "reticle_mismatch"):
            r._project(die, pya.Trans(1, 0), row)

    def test_pin_and_frozen_evidence_are_required(self):
        stale = self.root / "changed.json"
        stale.write_bytes(b"{}")
        with patch.object(r, "FINDINGS", stale):
            blocked = r.export(self.root, self.output)
        self.assertEqual(blocked["error"], "findings_changed")
        paths = [
            "data/manifest.csv",
            "reticle_analysis_map.csv",
            "projects.json",
            "layout/G802-part-aa",
            "layout/G802-part-ab",
        ]
        for relative in paths:
            path = self.root / relative
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"modified source")
        blocked = r.export(self.root, self.output)
        self.assertEqual(blocked["error"], "pinned_evidence_mismatch")
        self.assertIsNone(blocked["report_sha256"])
        self.assertFalse(self.output.exists())

    def test_changed_marker_metadata_or_geometry_fails_reload(self):
        metadata, geometry = synthetic_report()
        r._save(self.output, metadata, geometry)
        payload = self.output.read_bytes()
        for field, replacement in [
            ("multiplicity", "2"),
            ("visited", "true"),
            ("comment", "reviewed"),
            ("values/value", "polygon: (1,1;1,2;2,2;2,1)"),
            ("values/value[2]", "text: 'wrong ID'"),
        ]:
            with self.subTest(field=field):
                document = ET.fromstring(payload)
                item = document.find("./items/item/" + field)
                if item is None:
                    self.fail(f"Missing XML field {field}")
                item.text = replacement
                ET.ElementTree(document).write(self.output, encoding="utf-8")
                with self.assertRaisesRegex(r.markers.Blocked, "report_invalid"):
                    r._validate(self.output, metadata, geometry)

    def test_publish_rechecks_pins_and_never_replaces_a_destination(self):
        metadata, geometry = synthetic_report()
        with patch.object(r, "_build", return_value=(metadata, geometry)):
            changed = r.export(self.root, self.output)
            self.assertEqual(changed["error"], "inputs_changed")
            self.assertFalse(self.output.exists())

            def race(source):
                self.output.write_bytes(b"already here")

            with (
                patch.object(r, "_sources", side_effect=race),
                patch.object(r.run2, "pinned", return_value=b""),
            ):
                existing = r.export(self.root, self.output)
            self.assertEqual(existing["error"], "output_exists")
            self.assertEqual(self.output.read_bytes(), b"already here")
            self.output.unlink()
            with (
                patch.object(r, "_sources"),
                patch.object(r.run2, "pinned", return_value=b""),
            ):
                created = r.export(self.root, self.output)
            self.assertTrue(created["created"])
            self.assertEqual(
                created["report_sha256"],
                hashlib.sha256(self.output.read_bytes()).hexdigest(),
            )
            self.assertEqual(list(self.root.iterdir()), [self.output])

    def test_cli_exits_and_no_false_success_for_a_stale_file(self):
        def run(*args):
            return subprocess.run(
                [sys.executable, "-B", HERE / "run2_markers.py", *args],
                check=False,
                cwd=self.root,
                capture_output=True,
            )

        self.assertEqual(run().returncode, 2)
        self.output.write_bytes(b"stale")
        process = run(self.root, self.output)
        self.assertEqual(process.returncode, 1)
        self.assertEqual(len(process.stdout.splitlines()), 1)
        result = json.loads(process.stdout)
        self.assertEqual(result["error"], "output_exists")
        self.assertFalse(result["created"])
        self.assertIsNone(result["report_sha256"])
        self.assertEqual(self.output.read_bytes(), b"stale")


if __name__ == "__main__":
    unittest.main()
