"""Offline regression tests. The independent real-source comparison lives in replay.py."""

import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from astropy import units as u
from astropy.io import fits
from defusedxml.common import DTDForbidden

from demo import gaia_sample, tess_sample
from photometry import RATE, WIRE
from products import RATES, read_gaia, read_tess, read_view, write_view
from snapshots import SOURCES, load


class Products(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gaia = gaia_sample()
        cls.tess = tess_sample()

    def test_both_orders_after_implicit(self):
        u.Unit("electron.s-1", format="vounit", parse_strict="silent")
        readers = {"gaia": read_gaia, "tess": read_tess}
        first = {}
        for key in ("gaia", "tess", "tess", "gaia"):
            view = readers[key](getattr(self, key))
            wire = write_view(view, key)
            self.assertEqual(wire, first.setdefault(key, wire))
            result = read_view(wire, key)
            self.assertEqual(view.meta, result.meta)
            for name in view.colnames:
                self.assertEqual(view[name].meta, result[name].meta)
                self.assertEqual(view[name].description, result[name].description)
                self.assertEqual(view[name].unit, result[name].unit)
                np.testing.assert_array_equal(view[name].mask, result[name].mask)
                mask = view[name].mask
                np.testing.assert_array_equal(view[name][~mask], result[name][~mask])
                if name in RATES[key]:
                    result[name].quantity.to_value(RATE)

    def test_custom_unit_outside_contract_is_excluded(self):
        view = read_gaia(self.gaia)
        self.assertNotIn("unapproved", view.colnames)
        self.assertEqual(int(view["source_id"][0]), 2**53 + 1)
        self.assertLess(view["phot_bp_mean_flux"][1], 0)
        self.assertEqual(view["phot_g_mean_mag"].unit, u.mag)

    def test_unrelated_unit_does_not_affect_selected_fields(self):
        changed = self.gaia.replace(WIRE.encode(), b"'furlong'", 1)
        self.assertEqual(
            write_view(read_gaia(changed), "gaia"), write_view(read_gaia(self.gaia), "gaia")
        )

    def test_wrong_release_or_query(self):
        for before, after in (
            (b"Gaia DR3", b"Gaia DR4"),
            (b"gaiadr3.gaia_source", b"unrelated"),
            (b'value="OK"', b'value="OVERFLOW"'),
        ):
            with self.assertRaises(ValueError):
                read_gaia(self.gaia.replace(before, after))

    def test_ambiguous_name_or_id(self):
        for replacement in (b'name="phot_g_mean_flux"', b'name="x" ID="phot_g_mean_flux"'):
            with self.assertRaises(ValueError):
                read_gaia(self.gaia.replace(b'name="unapproved"', replacement))

    def test_rejects_conflicting_fields(self):
        for before, after in (
            (WIRE.encode(), b"Jy"),
            (b"em.opt.B", b"em.opt.R"),
            (b'name="phot_g_mean_flux"', b'name="phot_g_mean_flux" arraysize="1"'),
        ):
            with self.assertRaises(ValueError):
                read_gaia(self.gaia.replace(before, after))

    def test_width_mismatch(self):
        with self.assertRaises(ValueError):
            read_gaia(self.gaia.replace(b"</TR>", b"<TD/></TR>", 1))

    def test_dtd(self):
        with self.assertRaises(DTDForbidden):
            read_gaia(b"<!DOCTYPE VOTABLE>" + self.gaia)

    def test_mask_reference_and_precision(self):
        view = read_view(write_view(read_tess(self.tess), "tess"), "tess")
        self.assertEqual(view["PDCSAP_FLUX"].mask.tolist(), [True, False])
        self.assertEqual(view["TIME"].unit, u.d)
        self.assertEqual(view.meta["origin"]["BJDREFI"], 2457000)
        self.assertEqual(view["SAP_FLUX"].dtype.itemsize, 4)

    def test_wrong_tess_units_or_clock(self):
        for before, after in ((b"e-/s", b"Jy  "), (b"TDB", b"UTC"), (b"spoc-", b"anon-")):
            with self.assertRaises(ValueError):
                read_tess(self.tess.replace(before, after))

    def test_precision_is_a_hint_not_a_rounding_instruction(self):
        name = "phot_g_mean_flux"
        raw = self.gaia.replace(b'name="phot_g_mean_flux"', b'name="phot_g_mean_flux" precision="1"')
        raw = raw.replace(b">2.5<", b">2.54321012345<")
        table = read_gaia(raw)
        before = table[name].meta.copy()
        result = read_view(write_view(table, "gaia"), "gaia")
        self.assertEqual(table[name].meta, before)
        self.assertEqual(result[name].meta["original"]["attrs"]["precision"], "1")
        self.assertEqual(result[name][0], 2.54321012345)

    def test_tess_time_offsets_and_conflicts(self):
        for index, key, value, error in (
            (0, "TIMEOFFS", 42, "time offset"),
            (1, "TIMEZERO", 42, "time offset"),
            (1, "BJDREFI", 2457001, "Duplicate"),
            (1, "TIMEUNIT", "s", "Duplicate"),
            (0, "TICID", 1, "Duplicate"),
            (1, "SECTOR", 42, "Conflicting"),
            (0, "SIMDATA", True, "Conflicting"),
        ):
            with self.subTest(card=key), fits.open(io.BytesIO(self.tess)) as hdus:
                hdus[index].header.append((key, value))
                buf = io.BytesIO()
                hdus.writeto(buf)
                with self.assertRaisesRegex(ValueError, error):
                    read_tess(buf.getvalue())

    def test_target_and_sector_required_at_both_boundaries(self):
        for key in ("TICID", "SECTOR"):
            with self.subTest(card=key):
                view = read_tess(self.tess)
                raw = write_view(view, "tess")
                del view.meta["origin"][key]
                with self.assertRaisesRegex(ValueError, "Missing TESS target"):
                    write_view(view, "tess")
                with self.assertRaisesRegex(ValueError, "Missing TESS target"):
                    read_view(raw.replace(key.encode(), b"other"), "tess")

    def test_rejects_vector_ids_flags_and_rates(self):
        for product, reader, name in (
            ("gaia", read_gaia, "source_id"),
            ("tess", read_tess, "QUALITY"),
            ("tess", read_tess, "SAP_FLUX"),
        ):
            with self.subTest(field=name):
                view = reader(getattr(self, product))
                xml = write_view(view, product)
                view.replace_column(name, view[name].reshape(len(view), 1))
                with self.assertRaisesRegex(ValueError, "Expected scalar"):
                    write_view(view, product)
                field = f'ID="{name}"'.encode()
                with self.assertRaises(ValueError):
                    read_view(xml.replace(field, field + b' arraysize="1"'), product)

    def test_writer_rejects_changed_units(self):
        table = read_tess(self.tess)
        table["SAP_FLUX"].unit = u.Jy
        with self.assertRaises(ValueError):
            write_view(table, "tess")

    def test_changed_source_metadata(self):
        table = read_gaia(self.gaia)
        table["phot_g_mean_flux"].meta["original"]["attrs"]["unit"] = "Jy"
        with self.assertRaises(ValueError):
            write_view(table, "gaia")

    def test_changed_projected_metadata(self):
        raw = write_view(read_tess(self.tess), "tess")
        for before, after in (
            (b"2457000", b"2457001"),
            (b"e-/s", b"Jy"),
            (b'name="SAP_FLUX"', b'name="wrong"'),
        ):
            with self.assertRaises(ValueError):
                read_view(raw.replace(before, after), "tess")

    def test_wrong_product(self):
        with self.assertRaises(ValueError):
            read_view(write_view(read_tess(self.tess), "tess"), "gaia")

    def test_missing_and_bad_cache(self):
        with TemporaryDirectory() as path:
            with self.assertRaises(FileNotFoundError):
                load(path, "gaia")
            Path(path, SOURCES["gaia"][1]).write_bytes(b"not a catalog")
            with self.assertRaises(ValueError):
                load(path, "gaia", fetch=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
