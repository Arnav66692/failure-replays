"""Independent checks of the two pinned source layouts. Never parse via Astropy here."""

import math
import struct

import numpy as np
from defusedxml import ElementTree as ET

# Riello et al. (2021), Table 3, rounded VEGAMAG zero points.
ZEROPOINT = {"g": 25.6874, "bp": 25.3385, "rp": 24.7479}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def compare(column, expected, dtype, unit, native):
    name = column.name
    check(column.meta["original"] == native, f"{name} native declaration")
    check(column.dtype.newbyteorder("=") == np.dtype(dtype), f"{name} precision")
    check(str(column.unit) == unit, f"{name} unit")
    values = np.array(expected, dtype=dtype)
    mask = np.isnan(values)
    np.testing.assert_array_equal(np.ma.getmaskarray(column), mask, err_msg=name)
    # Compare numerical representations after standardizing byte order, including signed zero.
    check(
        np.asarray(column[~mask], dtype=dtype).tobytes() == values[~mask].tobytes(),
        f"{name} changed values",
    )


def check_gaia(raw, view):
    root = ET.fromstring(raw, forbid_dtd=True)
    table = root.find(".//{*}TABLE")
    fields = table.findall("{*}FIELD")
    rows = [r.findall("{*}TD") for r in table.findall(".//{*}TR")]
    check(len(rows) == len(view) == 2 and len(view.columns) == 13, "Gaia dimensions")
    check(view.meta["origin"] == {"release": "Gaia DR3"}, "Gaia release")
    for index, field in enumerate(fields):
        name = field.get("name")
        if name not in view.colnames:
            continue
        desc = field.findtext("{*}DESCRIPTION")
        unit = {"'electron'.s**-1": "electron / s", "mag": "mag", None: "None"}[field.get("unit")]
        dtype = {"long": "i8", "double": "f8", "float": "f4"}[field.get("datatype")]
        compare(
            view[name],
            [r[index].text for r in rows],
            dtype,
            unit,
            {"attrs": field.attrib, "description": desc},
        )
        check(
            view[name].description == desc and view[name].meta["ucd"] == field.get("ucd"),
            f"{name} VO metadata",
        )
    delta, ratios = [], []
    for band, zero in ZEROPOINT.items():
        for row in view:
            prefix = f"phot_{band}_mean_"
            flux = float(row[prefix + "flux"])
            error = float(row[prefix + "flux_error"])
            snr = float(row[prefix + "flux_over_error"])
            delta.append(abs(zero - 2.5 * math.log10(flux) - float(row[prefix + "mag"])))
            ratios.append(abs(flux / error / snr - 1))
    check(max(delta) < 0.000051, "Gaia zero point mismatch")
    check(max(ratios) < 1e-7, "Gaia flux/error ratio mismatch")
    return {
        "magnitude_checks": len(delta),
        "max_abs_mag": max(delta),
        "snr_checks": len(ratios),
        "max_relative_snr": max(ratios),
    }


def header(data, offset):
    """Read the simple, non-escaped scalar cards used here. Not a general FITS parser."""
    result = {}
    while offset + 80 <= len(data):
        card = data[offset : offset + 80].decode("ascii")
        offset += 80
        if card[:8].strip() == "END":
            return result, ((offset + 2879) // 2880) * 2880
        if card[8:10] == "= ":
            value = card[10:].strip()
            result[card[:8].strip()] = (
                value.split("'")[1].rstrip()
                if value.startswith("'")
                else value.split("/")[0].strip()
            )
    raise ValueError("Missing FITS header END")


def check_tess(raw, view):
    primary, start = header(raw, 0)
    ext, start = header(raw, start)
    check(primary["NAXIS"] == "0" and ext["EXTNAME"] == "LIGHTCURVE", "FITS layout")
    check(len(view) == int(ext["NAXIS2"]) == 100 and len(view.columns) == 9, "TESS dimensions")
    origin = view.meta["origin"]
    for k in (
        "TICID",
        "BJDREFI",
        "BJDREFF",
        "TIMEREF",
        "TIMEUNIT",
        "TIMESYS",
        "SECTOR",
        "PROCVER",
        "ORIGIN",
    ):
        value = ext[k] if k in ext else primary[k]
        check(
            str(origin[k]) == value if isinstance(origin[k], str) else origin[k] == float(value),
            f"{k} time or source reference",
        )
    forms = "".join(ext[f"TFORM{i}"] for i in range(1, 11))
    check(forms == "DEJEEEEEEJ", "Unexpected TESS binary layout")
    width = int(ext["NAXIS1"])
    rows = [struct.unpack_from(">dfi6fi", raw, start + i * width) for i in range(len(view))]
    for i in (1, 3, 4, 5, 6, 7, 8, 9, 10):
        name = ext[f"TTYPE{i}"]
        unit = {"BJD - 2457000, days": "d", "e-/s": "electron / s", None: "None"}[
            ext.get(f"TUNIT{i}")
        ]
        dtype = {"J": "i4", "D": "f8", "E": "f4"}[forms[i - 1]]
        keys = [f"{key}{i}" for key in ("TTYPE", "TFORM", "TUNIT", "TDISP")]
        compare(
            view[name],
            [row[i - 1] for row in rows],
            dtype,
            unit,
            {key: ext[key] for key in keys if key in ext},
        )
    return {"flagged_cadences": int(np.count_nonzero(view["QUALITY"])), "cadences": len(rows)}
