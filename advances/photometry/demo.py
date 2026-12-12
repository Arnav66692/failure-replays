"""Two generated samples. No catalog values or downloads required."""

import io
import xml.etree.ElementTree as ET

from astropy.io import fits

from photometry import NAMESPACE, RATE, WIRE
from products import (
    CLOCK,
    GAIA,
    RATES,
    TESS,
    read_gaia,
    read_tess,
    read_view,
    write_view,
)
from replay import baseline_gaia, baseline_tess


def gaia_sample():
    root = ET.Element("VOTABLE", xmlns=NAMESPACE, version="1.4")
    resource = ET.SubElement(root, "RESOURCE", type="results")
    ET.SubElement(resource, "INFO", name="QUERY_STATUS", value="OK")
    ET.SubElement(resource, "INFO", name="QUERY", value="SELECT * FROM gaiadr3.gaia_source")
    ET.SubElement(
        resource, "PARAM", name="RELEASE", value="Gaia DR3", datatype="char", arraysize="*"
    )
    table = ET.SubElement(resource, "TABLE")
    fields = {"unapproved": ("double", "phot.flux;em.opt", WIRE), **GAIA}
    for name, (kind, ucd, unit) in fields.items():
        f = ET.SubElement(table, "FIELD", name=name, datatype=kind, ucd=ucd)
        if unit:
            f.set("unit", unit)
        ET.SubElement(f, "DESCRIPTION").text = "Generated " + name
    rows = ET.SubElement(ET.SubElement(table, "DATA"), "TABLEDATA")
    for i in range(2):
        row = ET.SubElement(rows, "TR")
        for j, name in enumerate(fields):
            value = 2**53 + 1 + i if name == "source_id" else (j + 0.5) * (-1) ** i
            ET.SubElement(row, "TD").text = str(value)
    return ET.tostring(root)


def tess_sample():
    primary = fits.PrimaryHDU()
    primary.header.update(
        TELESCOP="TESS", ORIGIN="NASA/Ames", PROCVER="spoc-demo", TICID=1, SECTOR=1
    )
    columns = []
    for i, (name, (kind, unit)) in enumerate(TESS.items()):
        values = [i, i + 1] if kind != "E" else [0.25 + i, -0.25 - i]
        if name == "PDCSAP_FLUX":
            values[0] = float("nan")
        columns.append(fits.Column(name=name, format=kind, unit=unit, array=values))
    light = fits.BinTableHDU.from_columns(columns, name="LIGHTCURVE")
    light.header.update(**CLOCK, TELESCOP="TESS", TICID=1, SIMDATA=False)
    data = io.BytesIO()
    fits.HDUList([primary, light]).writeto(data)
    return data.getvalue()


if __name__ == "__main__":
    gaia, tess = gaia_sample(), tess_sample()
    baseline_tess(tess)
    print("Generated samples, unadapted Gaia after TESS export", baseline_gaia(gaia))
    for product, reader, data in (("gaia", read_gaia, gaia), ("tess", read_tess, tess)):
        view = read_view(write_view(reader(data), product), product)
        for key in RATES[product]:
            view[key].quantity.to_value(RATE)
        print(product, len(RATES[product]), "convertible rate fields")
