"""Exercise the released CLI and saved GDS round trips, independent of network data."""

import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pya

import fixtures
import verify

ROOT = fixtures.ROOT


class SavedLayouts(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.gds = self.folder / "die.gds"
        self.manifest = self.folder / "assignment.json"
        fixtures.assignment(self.manifest)

    def check(self, layout, **changes):
        fixtures.save(layout, self.gds)
        fixtures.assignment(self.manifest, **changes)
        return verify.verify(self.gds, self.manifest)

    def case(self, name):
        return verify.verify(
            *fixtures.write_case(fixtures.synthetic(), name, self.folder)
        )

    def test_saved_controls_and_faults(self):
        for name, (expected, _) in fixtures.CASES.items():
            with self.subTest(case=name):
                row = self.case(name)
                self.assertEqual(row["code"], expected, row)
                self.assertEqual(row["ok"], expected == "verified", row)
                if row["ok"]:
                    self.assertEqual(row["decoded_id"], "G802QZ80")
                    self.assertEqual((row["missing_nm2"], row["extra_nm2"]), (0, 0))
                    self.assertEqual(row["ecc"], "H")

    def test_exact_missing_module_and_pinhole_even_with_correct_decode(self):
        for name, missing, extra in [
            ("missing_module", 42_540_800, 0),
            ("pinhole_1nm2", 1, 0),
            ("square_module", 0, 3_699_200),
            ("overlay", 0, 10_000),
            ("hidden_overlay", 0, 0),
        ]:
            with self.subTest(case=name):
                row = self.case(name)
                self.assertFalse(row["ok"])
                self.assertEqual(row["decoded_id"], "G802QZ80")
                self.assertEqual(row["missing_nm2"], missing)
                self.assertEqual(row["extra_nm2"], extra)
                self.assertEqual(row["foreign_metal"], "overlay" in name)

    def test_defect_boxes_use_top_coordinates_even_under_nested_reflection(self):
        for name, field, box in [
            ("missing_module", "missing_bbox_nm", [155200, 26000, 162000, 32800]),
            ("pinhole_1nm2", "missing_bbox_nm", [158600, 29400, 158601, 29401]),
            ("square_module", "extra_bbox_nm", [155200, 26000, 162000, 32800]),
            ("overlay", "extra_bbox_nm", [75600, 164000, 75700, 164100]),
            ("hidden_overlay", "foreign_bbox_nm", [29400, 165400, 29500, 165500]),
            ("outside_cell", "outside_bbox_nm", [25000, 26100, 25500, 26600]),
        ]:
            with self.subTest(case=name):
                self.assertEqual(self.case(name)[field], box)
        layout = fixtures.synthetic()
        fixtures.mutate(layout, "missing_module")
        fixtures.mutate(layout, "nested_orthogonal")
        row = self.check(layout, orientation="M45")
        self.assertEqual(row["code"], "geometry")
        self.assertEqual(row["missing_bbox_nm"], [26000, 155200, 32800, 162000])

    def test_every_declared_orthogonal_orientation_named_and_flat(self):
        for name, direction, x, y in [
            ("R0", pya.Trans.R0, 26000, 26000),
            ("R90", pya.Trans.R90, 168800, 26000),
            ("R180", pya.Trans.R180, 168800, 168800),
            ("R270", pya.Trans.R270, 26000, 168800),
            ("M0", pya.Trans.M0, 26000, 168800),
            ("M45", pya.Trans.M45, 26000, 26000),
            ("M90", pya.Trans.M90, 168800, 26000),
            ("M135", pya.Trans.M135, 168800, 168800),
        ]:
            for mode in ("named", "flat"):
                with self.subTest(orientation=name, mode=mode):
                    layout = fixtures.synthetic()
                    next(layout.top_cell().each_inst()).trans = (
                        pya.Trans(x, y) * direction
                    )
                    if mode == "flat":
                        fixtures.mutate(layout, "flat")
                    row = self.check(layout, orientation=name, mode=mode)
                    self.assertTrue(row["ok"], row)

    def test_metal_inside_a_subcell_of_the_qr_is_owned(self):
        layout = fixtures.synthetic()
        qr = layout.cell(fixtures.QR)
        child = layout.create_cell("pixels")
        layer = layout.layer(81, 0)
        child.shapes(layer).insert(qr.shapes(layer))
        qr.shapes(layer).clear()
        qr.insert(pya.CellInstArray(child, pya.Trans()))
        row = self.check(layout)
        self.assertTrue(row["ok"], row)

    def test_alias_cell_cannot_supply_a_flat_window(self):
        layout = fixtures.synthetic()
        layout.cell(fixtures.QR).name = "pixels"
        row = self.check(layout, mode="flat")
        self.assertEqual(row["code"], "overlay")

    def test_equivalent_split_polygons_are_accepted(self):
        layout = fixtures.synthetic()
        shapes = layout.cell(fixtures.QR).shapes(layout.layer(81, 0))
        region = pya.Region(shapes)
        half = pya.Region(pya.Box(0, 0, 71400, 142800))
        pieces = (region & half) + (region - half)
        shapes.clear()
        shapes.insert(pieces)
        row = self.check(layout)
        self.assertTrue(row["ok"], row)

    def test_zero_prefixed_numeric_id(self):
        layout = fixtures.synthetic()
        shapes = layout.cell(fixtures.QR).shapes(layout.layer(81, 0))
        shapes.clear()
        shapes.insert(verify.reference("00000001"))
        row = self.check(layout, die_id="00000001")
        self.assertTrue(row["ok"], row)
        self.assertEqual(row["decoded_id"], "00000001")

    def test_swapped_manufacturing_id(self):
        layout = fixtures.synthetic()
        shapes = layout.cell(fixtures.QR).shapes(layout.layer(81, 0))
        shapes.clear()
        shapes.insert(verify.reference("G801QZ80"))
        row = self.check(layout)
        self.assertEqual(row["code"], "identity")
        self.assertEqual(row["decoded_id"], "G801QZ80")

    def test_wrong_layer(self):
        layout = fixtures.synthetic()
        layer = layout.layer(81, 0)
        layout.set_info(layer, pya.LayerInfo(81, 1))
        self.assertEqual(self.check(layout)["code"], "missing_metal")

    def test_invalid_payload(self):
        layout = fixtures.synthetic()
        metal = layout.cell(fixtures.QR).shapes(layout.layer(81, 0))
        metal.clear()
        metal.insert(pya.Box(0, 0, 400, 450))
        self.assertEqual(self.check(layout)["code"], "unreadable")

    def test_decode_is_mandatory_when_the_reference_mask_matches(self):
        with patch.object(verify, "decode", return_value=(None, None)):
            self.assertEqual(self.case("clean")["code"], "unreadable")
        with patch.object(verify, "decode", return_value=("G802QZ80", "L")):
            self.assertEqual(self.case("clean")["code"], "ecc")

    def test_corrupt_body_with_valid_header_and_footer(self):
        self.gds.write_bytes(b"\x00\x06\x00\x02\x02X\x00\x04\x04\x00")
        self.assertEqual(verify.verify(self.gds, self.manifest)["code"], "gds")

    def test_extra_libraries_and_malformed_records(self):
        fixtures.save(fixtures.synthetic(), self.gds)
        data = self.gds.read_bytes()
        footer = data[-4:]
        for case, damaged in {
            "concatenated": data + data,
            "trailing_garbage": data + b"ABCD" + footer,
            "double_endlib": data + footer,
            "second_header": data[:6] + data,
            "odd_length": data[:6] + b"\x00\x1b" + data[8:],
            "zero_length": data[:6] + b"\x00\x00" + data[8:],
            "short_length": data[:6] + b"\x00\x02" + data[8:],
            "truncated_record": data[:-6] + footer,
            "dangling_byte": data[:-4] + b"X" + footer,
        }.items():
            with self.subTest(case=case):
                self.gds.write_bytes(damaged)
                row = verify.verify(self.gds, self.manifest)
                self.assertEqual(row["code"], "gds", row)
                self.assertFalse(row["ok"])

    def test_record_markers_embedded_in_coordinates(self):
        layout = fixtures.synthetic()
        # The two x coordinates happen to encode ENDLIB and HEADER record bytes.
        layout.top_cell().shapes(layout.layer(81, 0)).insert(
            pya.Box(0x00040400, 1000, 0x00060002, 2000)
        )
        row = self.check(layout)
        self.assertGreater(self.gds.read_bytes().count(b"\x00\x04\x04\x00"), 1)
        self.assertTrue(row["ok"], row)

    def test_unresolved_reference_even_outside_window(self):
        layout = fixtures.synthetic()
        helper = layout.create_cell("extra_geometry")
        helper.shapes(layout.layer(73, 0)).insert(pya.Box(0, 0, 100, 100))
        layout.cell("chip_top").insert(
            pya.CellInstArray(helper, pya.Trans(500000, 500000))
        )
        fixtures.save(layout, self.gds)
        data = self.gds.read_bytes()
        # Remove the helper's complete BGNSTR..ENDSTR while preserving the SREF.
        marker = data.index(b"\x06\x06extra_geometry")
        start = data.rindex(b"\x00\x1c\x05\x02", 0, marker)
        end = data.index(b"\x00\x04\x07\x00", marker) + 4
        self.gds.write_bytes(data[:start] + data[end:])
        self.assertEqual(verify.verify(self.gds, self.manifest)["code"], "unresolved")

    def test_bad_manifests_cannot_reach_layout_loading(self):
        valid = json.loads(self.manifest.read_bytes())
        bad = [
            b"[]",
            b"null",
            b"\xff",
            b"{",
            b'{"schema":1,"schema":1}',
            b'{"die_id":"G801QZ80",' + self.manifest.read_bytes()[1:],
            b'{"\\u0064ie_id":"G801QZ80",' + self.manifest.read_bytes()[1:],
        ]
        for field in valid:
            bad.append(
                json.dumps({k: v for k, v in valid.items() if k != field}).encode()
            )
        for field, value in [
            ("schema", True),
            ("schema", 1.0),
            ("schema", 2),
            ("unknown", "ignored"),
            ("mode", "auto"),
            ("mode", ["named"]),
            ("orientation", "R45"),
            ("top", ""),
            ("top", "chip_top\n"),
            ("top", None),
            ("die_id", "G802QZ8"),
            ("die_id", "G802QZ800"),
            ("die_id", "g802QZ80"),
            ("die_id", "G802QZ8０"),
            ("die_id", "G802QZ8\n"),
            ("die_id", 12345678),
            ("window_nm", None),
            ("window_nm", [26000.0, 26000, 168800, 168800]),
            ("window_nm", [26001, 26000, 168801, 168800]),
            ("window_nm", []),
        ]:
            bad.append(json.dumps(valid | {field: value}).encode())
        for data in bad:
            with self.subTest(data=data):
                self.manifest.write_bytes(data)
                row = verify.verify(self.gds, self.manifest)
                self.assertFalse(row["ok"])
                self.assertEqual(row["code"], "manifest")

    def test_missing_file(self):
        self.assertEqual(verify.verify(self.gds, self.manifest)["code"], "io")

    def run_script(self, filename, *args):
        return subprocess.run(
            [sys.executable, "-B", ROOT / filename, *args],
            check=False,
            capture_output=True,
            text=True,
            cwd=self.folder,
        )

    def test_cli_determinism_exit_codes_and_hashes(self):
        good, manifest = fixtures.write_case(fixtures.synthetic(), "clean", self.folder)
        first = self.run_script("verify.py", good, manifest)
        second = self.run_script("verify.py", good, manifest)
        self.assertEqual((first.returncode, second.returncode), (0, 0))
        self.assertEqual(first.stdout, second.stdout)
        row = json.loads(first.stdout)
        self.assertEqual(
            row["gds_sha256"], hashlib.sha256(good.read_bytes()).hexdigest()
        )
        self.assertEqual(
            row["manifest_sha256"], hashlib.sha256(manifest.read_bytes()).hexdigest()
        )
        bad = self.run_script(
            "verify.py",
            *fixtures.write_case(fixtures.synthetic(), "missing_module", self.folder),
        )
        self.assertEqual(bad.returncode, 1)
        self.assertEqual(json.loads(bad.stdout)["code"], "geometry")
        self.assertEqual(self.run_script("verify.py").returncode, 2)

    def test_demo_exports_reproducible_pair_and_refuses_to_overwrite(self):
        dest = self.folder / "demo"
        for folder in (dest, self.folder / "again"):
            result = self.run_script("demo.py", "--output", folder)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(result.stdout.splitlines()), 5)
            for line in result.stdout.splitlines():
                self.assertTrue(json.loads(line)["met_expectation"])
            for filename in ("valid.gds", "tampered.gds", "manifest.json"):
                self.assertEqual(
                    (dest / filename).read_bytes(), (folder / filename).read_bytes()
                )
        self.assertTrue(verify.verify(dest / "valid.gds", dest / "manifest.json")["ok"])
        self.assertEqual(
            verify.verify(dest / "tampered.gds", dest / "manifest.json")["code"],
            "geometry",
        )
        self.assertNotEqual(self.run_script("demo.py", "--output", dest).returncode, 0)


if __name__ == "__main__":
    unittest.main()
