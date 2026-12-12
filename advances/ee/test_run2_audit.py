"""Test the independent reticle checker offline with synthetic geometry only."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pya

import run2_audit as audit
import run2_markers as exporter
import run2_view as viewer

HERE = Path(__file__).resolve().parent


class Run2Audit(unittest.TestCase):
    frozen: dict
    targets: dict
    geometry: dict[tuple[str, str], pya.Region]
    groups: dict
    xml: bytes
    text: str

    @classmethod
    def setUpClass(cls):
        cls.frozen = audit.baseline()
        cls.targets = {
            r["cell_name"]: r
            for r in cls.frozen["placements"]
            if r["status"] in ("placeholder", "stale")
        }
        summary = json.loads((HERE / "evidence/run2_markers.json").read_bytes())
        for key in ("report_sha256", "created", "error"):
            del summary[key]
        # Construct differences from the two payloads alone. This tests report
        # handling without shipping the OAS or counting a simulation as a rerun.
        geometry = {}
        for name, row in cls.targets.items():
            box = audit.grid_window(name)
            expected = audit.mask(row["expected_id"], box)
            observed = audit.mask(row["observed_id"], box)
            geometry[name, "MISSING"] = (expected - observed).merged(True, 1)
            geometry[name, "EXTRA"] = (observed - expected).merged(True, 1)
        with TemporaryDirectory(dir=HERE) as scratch:
            report = Path(scratch) / "fixture.lyrdb"
            exporter._save(report, summary, geometry)
            cls.xml = report.read_bytes()
        cls.groups, cls.text = audit.parse_items(cls.xml, cls.targets)
        cls.geometry = geometry

    def test_geometry_matches_all_18_directions_and_slot_windows(self):
        audit.check_description(self.text, self.frozen, self.groups)
        self.assertEqual(
            viewer.digest(self.xml), viewer.audit_receipt()["report_sha256"]
        )
        self.assertEqual(len(self.geometry), 18)
        self.assertEqual(sum(len(self.groups[n][k]) for n, k in self.geometry), 644)
        for (name, kind), region in self.geometry.items():
            audit.compare(self.groups[name][kind], region)
            box = audit.grid_window(name)
            for p in self.groups[name][kind]:
                self.assertTrue(box.contains(p.bbox().p1) and box.contains(p.bbox().p2))
        first = audit.grid_window("GD04_chip_top_10_7")
        second = audit.grid_window("GD04_chip_top_8_7")
        self.assertEqual(first.left - second.left, 3992000)

    def test_shift_duplicate_and_copy_from_other_slot(self):
        truth = {name: self.geometry[name, "MISSING"] for name in self.targets}
        rejected = audit.negative_controls(self.groups, truth)
        self.assertEqual(
            set(rejected),
            {"shift_one_marker_1nm", "substitute_other_GD04", "duplicate_marker"},
        )

    def test_only_metadata_changed(self):
        for old, new in [
            (
                '"assignment_requirement":"unknown"',
                '"assignment_requirement":"verified"',
            ),
            ('"status":"unresolved"', '"status":"exact"'),
            ('"schema":1', '"schema":1,"schema":1'),
            ("G801WSLG", "G802WSLG"),
            ('"R0"', '"R90"'),
            ('"orientation":"R0"', '"orientation":"R0","offset_nm":[0,0]'),
            ('"layer":"81/0"', '"layer":"80/0"'),
        ]:
            with self.subTest(old=old):
                self.assertIn(old, self.text)
                with self.assertRaisesRegex(ValueError, "description"):
                    audit.check_description(
                        self.text.replace(old, new, 1), self.frozen, self.groups
                    )

    def test_reject_ambiguous_xml_and_mislabeled_finding(self):
        for old, new in [
            (b"</visited>", b"</visited><visited>true</visited>"),
            (b"</multiplicity>", b"</multiplicity><multiplicity>2</multiplicity>"),
            (b"</top-cell>", b"</top-cell><top-cell>wrong</top-cell>"),
            (b"</cell>", b"</cell><cell/>"),
            (b"<variant/>", b"<variant>other</variant>"),
            (b"<layout-name/>", b"<layout-name>other</layout-name>"),
            (b"<tags>", b"<tags><tag>accepted</tag>"),
            (b"Assigned Metal5", b"Extra Metal5"),
            (b"Assigned Metal5", b"bad</description><description>Assigned Metal5"),
            (b"observed G801WSLG", b"observed G802WSLG"),
            (b"<category>GD04_chip_top_10_7.", b"<category>FC01_TOP_12_6."),
        ]:
            with self.subTest(old=old):
                self.assertIn(old, self.xml)
                with self.assertRaises(ValueError):
                    audit.parse_items(self.xml.replace(old, new, 1), self.targets)

    def test_exact_nm_and_holes(self):
        value = "polygon: (0,0;0,10;10,10;10,0/1.001,1;2,1;2,2;1.001,2)"
        polygon = audit.read_polygon(value)
        self.assertEqual(polygon.holes(), 1)
        self.assertEqual(polygon.area(), 99_001_000)
        with self.assertRaisesRegex(ValueError, "Off-grid"):
            audit.read_polygon(value.replace("1.001", "1.0011"))

    def test_boundary_roundoff_is_distinct_from_physical_displacement(self):
        window = audit.grid_window("GD04_chip_top_10_7")

        def boundary(right):
            poly = pya.DPolygon(pya.DBox(20188.0, 18225.0, right, 18226.0))
            return viewer.marker_box(poly).p2

        self.assertTrue(window.contains(boundary(20188.800000000003)))
        self.assertFalse(window.contains(boundary(20188.801)))
        with self.assertRaisesRegex(ValueError, "Off-grid"):
            boundary(20188.8001)

    def test_no_ambiguous_gd04_or_fc01_focus(self):
        for target in ("GD04", "FC01_TOP_12_6", "unknown"):
            with (
                self.subTest(target=target),
                self.assertRaisesRegex(ValueError, "exact discrepancy"),
            ):
                viewer.focus(HERE, HERE, target, False)

    def test_view_rejects_unverified_artifacts(self):
        with (
            patch.object(viewer, "read_file", return_value=b"{}"),
            self.assertRaisesRegex(ValueError, "coordinate audit"),
        ):
            viewer.audit_receipt()
        with self.assertRaisesRegex(ValueError, "Unaudited"):
            viewer.load_report(HERE / "sample/clean.lyrdb", viewer.audit_receipt())
        with self.assertRaisesRegex(ValueError, "regular file"):
            viewer.read_file(HERE)


if __name__ == "__main__":
    unittest.main()
