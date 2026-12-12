"""Reload marker databases against synthetic saved layouts and saved verdicts."""

import hashlib
import importlib.util
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pya

import markers

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location(
    "gf180_fixtures", markers.EE / "fixtures.py"
)
if _spec is None or _spec.loader is None:
    raise ImportError("Cannot load the bundled GF180 fixtures")
fixtures = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixtures)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path: Path) -> pya.ReportDatabase:
    db = pya.ReportDatabase("test")
    db.load(str(path))
    return db


def polygons(db: pya.ReportDatabase, name: str) -> list[pya.Polygon]:
    return [
        next(item.each_value()).polygon().to_itype(0.001)
        for item in db.each_item()
        if db.category_by_id(item.category_id()).name() == name
    ]


class Markers(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.gds = self.root / "die.gds"
        self.manifest = self.root / "assignment.json"
        self.output = self.root / "check.lyrdb"
        self.receipt = self.root / "verified.json"

    def case(self, name):
        fixtures.write_case(fixtures.synthetic(), name, self.root)

    def run_cli(self, script, *args, status=0):
        process = subprocess.run(
            [sys.executable, "-B", script, self.gds, self.manifest, *args],
            cwd=self.root,
            check=False,
            capture_output=True,
        )
        self.assertEqual(process.returncode, status, process.stderr)
        self.assertEqual(len(process.stdout.splitlines()), 1)
        return process.stdout

    def blocked(self, error, receipt=None):
        result = markers.export(self.gds, self.manifest, self.output, receipt)
        self.assertFalse(result["created"], result)
        self.assertEqual(result["error"], error)
        self.assertIsNone(result["report_sha256"])
        self.assertIsNone(result["count"])
        self.assertFalse(self.output.exists())
        return result

    def test_clean_report_has_no_markers_and_repeats_byte_for_byte(self):
        self.case("clean")
        first = markers.export(self.gds, self.manifest, self.output)
        other = self.root / "other.lyrdb"
        second = markers.export(self.gds, self.manifest, other)
        self.assertTrue(first["created"] and first["verifier_ok"])
        self.assertEqual(first, second)
        self.assertEqual(self.output.read_bytes(), other.read_bytes())
        db = load(other)
        self.assertEqual(db.num_items(), 0)
        self.assertEqual(first["counts"], {"MISSING": 0, "EXTRA": 0})
        self.assertEqual(db.top_cell_name, "chip_top")
        self.assertEqual(json.loads(db.description)["code"], "verified")

    def test_cli_binds_receipt_without_changing_verdict_or_inputs(self):
        self.case("missing_module")
        self.receipt.write_bytes(self.run_cli(markers.EE / "verify.py", status=1))
        before = {p: (sha(p), p.stat().st_mtime_ns) for p in self.root.iterdir()}
        result = json.loads(
            self.run_cli(HERE / "markers.py", self.output, "--receipt", self.receipt)
        )
        self.assertTrue(result["created"])
        self.assertFalse(result["verifier_ok"])
        self.assertEqual(result["code"], "geometry")
        self.assertEqual(result["verdict"], json.loads(self.receipt.read_bytes()))
        self.assertEqual(result["report_sha256"], sha(self.output))
        self.assertEqual(before, {p: (sha(p), p.stat().st_mtime_ns) for p in before})
        db = load(self.output)
        fields = json.loads(db.description)
        for name, path in [
            ("receipt", self.receipt),
            ("gds", self.gds),
            ("manifest", self.manifest),
        ]:
            self.assertEqual(result[name + "_sha256"], sha(path))
            self.assertEqual(fields[name + "_sha256"], sha(path))
        self.assertEqual(fields["expected_id"], fields["decoded_id"])
        self.assertEqual(db.num_items_visited(), 0)
        self.assertIn(
            fields["reason"], list(next(db.each_item()).each_value())[1].string()
        )
        [poly] = polygons(db, "MISSING")
        self.assertEqual(poly.num_points(), 8)
        self.assertEqual(poly.area(), 42_540_800)
        self.assertEqual(poly.bbox(), pya.Box(155200, 26000, 162000, 32800))
        self.assertEqual(polygons(db, "EXTRA"), [])

    def test_all_named_and_flat_transformations(self):
        for name, rotation, x, y in [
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
                with self.subTest(name=name, mode=mode):
                    layout = fixtures.synthetic()
                    transform = pya.Trans(x, y) * rotation
                    next(layout.top_cell().each_inst()).trans = transform
                    metal = layout.cell(fixtures.QR).shapes(layout.layer(81, 0))
                    removed = next(
                        s for s in metal.each() if s.bbox().p1 == pya.Point(129200, 0)
                    )
                    expected = removed.polygon.transformed(transform)
                    metal.erase(removed)
                    if mode == "flat":
                        fixtures.mutate(layout, "flat")
                    fixtures.save(layout, self.gds)
                    fixtures.assignment(self.manifest, mode=mode, orientation=name)
                    output = self.root / f"{mode}-{name}.lyrdb"
                    result = markers.export(self.gds, self.manifest, output)
                    self.assertEqual(result["counts"], {"MISSING": 1, "EXTRA": 0})
                    self.assertEqual(polygons(load(output), "MISSING"), [expected])

    def test_nested_reflection_and_one_nm2_pinhole(self):
        layout = fixtures.synthetic()
        fixtures.mutate(layout, "pinhole_1nm2")
        fixtures.mutate(layout, "nested_orthogonal")
        fixtures.save(layout, self.gds)
        fixtures.assignment(self.manifest, orientation="M45")
        result = markers.export(self.gds, self.manifest, self.output)
        self.assertEqual(result["count"], 1)
        [poly] = polygons(load(self.output), "MISSING")
        self.assertEqual(poly.area(), 1)
        self.assertEqual(poly.bbox(), pya.Box(29400, 158600, 29401, 158601))

    def test_both_categories_preserve_holes(self):
        layout = fixtures.synthetic()
        fixtures.mutate(layout, "missing_module")
        shapes = layout.cell(fixtures.QR).shapes(layout.layer(81, 0))
        shapes.insert(pya.Box(130600, 1400, 131000, 1800))
        ring = pya.Polygon(pya.Box(49000, 1400, 52000, 4400))
        ring.insert_hole(pya.Box(50000, 2400, 51000, 3400))
        shapes.insert(ring)
        fixtures.save(layout, self.gds)
        fixtures.assignment(self.manifest)
        result = markers.export(self.gds, self.manifest, self.output)
        self.assertEqual(result["counts"], {"MISSING": 1, "EXTRA": 1})
        db = load(self.output)
        [missing], [extra] = polygons(db, "MISSING"), polygons(db, "EXTRA")
        self.assertEqual((missing.holes(), extra.holes()), (1, 1))
        self.assertEqual(missing.area(), 42_540_800 - 400**2)
        self.assertEqual(extra, ring.moved(26000, 26000))

    def test_half_nm2_triangles_touching_at_one_vertex_remain_distinct(self):
        layout = fixtures.synthetic()
        shapes = layout.cell(fixtures.QR).shapes(layout.layer(81, 0))
        triangles = pya.Region()
        for delta in (-1, 1):
            triangle = pya.Polygon(
                [
                    pya.Point(132600, 3400),
                    pya.Point(132600 + delta, 3400),
                    pya.Point(132600, 3400 + delta),
                ]
            )
            triangles.insert(triangle)
        cut = pya.Region(shapes) - triangles
        shapes.clear()
        shapes.insert(cut)
        fixtures.save(layout, self.gds)
        fixtures.assignment(self.manifest)
        result = markers.export(self.gds, self.manifest, self.output)
        self.assertEqual(result["verdict"]["missing_nm2"], 1)
        self.assertEqual(
            result["verdict"]["missing_bbox_nm"], [158599, 29399, 158601, 29401]
        )
        self.assertEqual(result["counts"], {"MISSING": 2, "EXTRA": 0})
        pieces = polygons(load(self.output), "MISSING")
        self.assertEqual([poly.area2() for poly in pieces], [1, 1])
        self.assertTrue((pya.Region(pieces) ^ triangles.moved(26000, 26000)).is_empty())

    def test_disjoint_extra_parts_are_individual_markers(self):
        self.case("square_module")
        result = markers.export(self.gds, self.manifest, self.output)
        self.assertEqual(result["counts"], {"MISSING": 0, "EXTRA": 4})
        extra = polygons(load(self.output), "EXTRA")
        self.assertTrue(all(p.num_points() == 3 for p in extra))
        self.assertEqual(sum(p.area() for p in extra), 3_699_200)

    def test_receipt_strictness_and_stale_cli(self):
        self.case("clean")
        verdict = markers.verify.verify(self.gds, self.manifest)
        for data in (
            b"[]",
            b"{} {}",
            b"\xff",
            b'{"ok":true,"\\u006fk":true}',
            b'{"x":NaN}',
        ):
            self.receipt.write_bytes(data)
            self.blocked("invalid_receipt", self.receipt)
        for change in (
            {"ok": 1},
            {"extra_nm2": False},
            {"missing_nm2": 0.0},
            {"code": "geometry"},
        ):
            self.receipt.write_text(json.dumps(verdict | change))
            self.blocked("receipt_mismatch", self.receipt)
        self.receipt.write_text(json.dumps(verdict))
        self.case("missing_module")
        result = json.loads(
            self.run_cli(
                HERE / "markers.py", self.output, "--receipt", self.receipt, status=1
            )
        )
        self.assertEqual(result["code"], "geometry")
        self.assertEqual(result["error"], "receipt_mismatch")
        self.assertFalse(self.output.exists())

    def test_no_markers_for_ambiguous_or_untrusted_locations(self):
        for name in (
            "offset_1nm",
            "duplicate",
            "overlay",
            "hidden_overlay",
            "outside_cell",
            "truncated",
            "wrong_dbu",
            "missing_reference",
        ):
            with self.subTest(case=name):
                self.case(name)
                result = self.blocked("unsupported_verdict")
                self.assertEqual(result["code"], fixtures.CASES[name][0])
        self.manifest.write_bytes(b"{}")
        self.assertEqual(self.blocked("unsupported_verdict")["code"], "manifest")
        self.gds.unlink()
        self.blocked("input_io")

    def test_no_clobber_even_if_destination_appears_during_validation(self):
        self.case("square_module")
        validate = markers._validate

        def simulate_race(*args):
            validate(*args)
            self.output.write_bytes(b"existing")

        with patch.object(markers, "_validate", side_effect=simulate_race):
            blocked = markers.export(self.gds, self.manifest, self.output)
        self.assertEqual(blocked["error"], "output_exists")
        again = markers.export(self.gds, self.manifest, self.output)
        self.assertEqual(again["error"], "output_exists")
        self.assertEqual(self.output.read_bytes(), b"existing")
        self.assertEqual(
            set(self.root.iterdir()), {self.gds, self.manifest, self.output}
        )

    def test_corrupt_staged_geometry_or_reason_never_published(self):
        self.case("missing_module")
        save = markers._save
        for old, new in [
            ("156.56,26", "156.5600001,26"),
            ("<multiplicity>1", "<multiplicity>2"),
            ("<visited>false", "<visited>true"),
            ("MISSING | geometry", "MISSING | other"),
            ("<top-cell>chip_top", "<top-cell>wrong"),
        ]:

            def corrupt(path, *args, before=old, after=new):
                save(path, *args)
                content = path.read_text()
                self.assertIn(before, content)
                path.write_text(content.replace(before, after))

            with patch.object(markers, "_save", side_effect=corrupt):
                self.blocked("report_invalid")

    def test_mutation_after_reload_blocks_publication(self):
        validate = markers._validate
        for target in (self.gds, self.manifest, self.receipt, None):
            with self.subTest(target=target):
                self.case("missing_module")
                verdict = markers.verify.verify(self.gds, self.manifest)
                self.receipt.write_text(json.dumps(verdict))

                def edit(path, *args, source=target):
                    validate(path, *args)
                    changed = source or path
                    changed.write_bytes(changed.read_bytes() + b" ")

                with patch.object(markers, "_validate", side_effect=edit):
                    error = "inputs_changed" if target else "report_invalid"
                    self.blocked(error, self.receipt)

    def test_sub_nanometre_shift_in_hole_is_rejected(self):
        layout = fixtures.synthetic()
        fixtures.mutate(layout, "missing_module")
        shapes = layout.cell(fixtures.QR).shapes(layout.layer(81, 0))
        shapes.insert(pya.Box(130600, 1400, 131000, 1800))
        fixtures.save(layout, self.gds)
        fixtures.assignment(self.manifest)
        save = markers._save

        def shift_hole(path, *args):
            save(path, *args)
            text = path.read_text()
            self.assertIn("/156.6,27.4", text)
            path.write_text(text.replace("/156.6,27.4", "/156.6000001,27.4"))

        with patch.object(markers, "_save", side_effect=shift_hole):
            self.blocked("report_invalid")

    def test_legacy_diagnostic_keeps_original_rejection_and_receipt(self):
        self.case("legacy")
        fixtures.assignment(self.manifest, die_id="00000000")
        verdict = markers.verify.verify(self.gds, self.manifest)
        self.receipt.write_text(json.dumps(verdict))
        result = markers.export(self.gds, self.manifest, self.output, self.receipt)
        self.assertEqual(result["verdict"], verdict)
        self.assertFalse(result["verifier_ok"])
        self.assertEqual(result["code"], "legacy")
        self.assertNotIn("decoded_id", verdict)
        self.assertEqual(result["counts"], {"MISSING": 37, "EXTRA": 26})
        diag = result["diagnostic"]
        self.assertEqual(diag["expected_id"], "00000000")
        self.assertEqual(diag["decoded_id"], "G802QZ80")
        self.assertEqual(diag["ecc"], "H")
        db = load(self.output)
        self.assertEqual(json.loads(db.description)["diagnostic"], diag)
        for kind in ("MISSING", "EXTRA"):
            self.assertEqual(sum(p.area() for p in polygons(db, kind)), 2_127_040_000)
            self.assertEqual(diag[kind.lower() + "_nm2"], 2_127_040_000)

    def test_legacy_requires_distinct_intact_mask_and_unique_ownership(self):
        self.case("legacy")
        self.blocked("unsupported_verdict")
        fixtures.assignment(self.manifest, die_id="00000000", mode="flat")
        self.blocked("unsupported_verdict")
        fixtures.assignment(self.manifest, die_id="00000000")
        for decoded in [("G802QZ80", "L"), (None, None), ("G802QZ81", "H")]:
            with patch.object(markers.verify, "decode", return_value=decoded):
                self.blocked("unsupported_verdict")
        for case in (
            "duplicate",
            "offset_1nm",
            "hidden_overlay",
            "outside_cell",
            "missing_module",
            "pinhole_1nm2",
            "also_named",
        ):
            with self.subTest(case=case):
                layout = fixtures.synthetic()
                if case != "also_named":
                    fixtures.mutate(layout, case)
                layout.cell(fixtures.QR).name = markers.verify.LEGACY_CELL
                if case == "also_named":
                    other = layout.create_cell(fixtures.QR)
                    layout.cell("chip_top").insert(
                        pya.CellInstArray(other, pya.Trans(900000, 0))
                    )
                fixtures.save(layout, self.gds)
                result = self.blocked("unsupported_verdict")
                self.assertEqual(result["code"], "legacy")
                self.assertIsNone(result["diagnostic"])

    def test_legacy_placeholder_under_nested_reflection(self):
        layout = fixtures.synthetic()
        shapes = layout.cell(fixtures.QR).shapes(layout.layer(81, 0))
        shapes.clear()
        shapes.insert(markers.verify.reference("00000000"))
        fixtures.mutate(layout, "nested_orthogonal")
        layout.cell(fixtures.QR).name = markers.verify.LEGACY_CELL
        fixtures.save(layout, self.gds)
        fixtures.assignment(self.manifest, orientation="M45")
        result = markers.export(self.gds, self.manifest, self.output)
        self.assertEqual(result["code"], "legacy")
        self.assertFalse(result["verifier_ok"])
        self.assertEqual(result["diagnostic"]["decoded_id"], "00000000")
        self.assertEqual(result["counts"], {"MISSING": 26, "EXTRA": 37})


if __name__ == "__main__":
    unittest.main()
