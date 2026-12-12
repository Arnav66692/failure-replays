"""Replay each file order in a separate interpreter with and without a prior VOTable read."""

import argparse
import hashlib
import io
import json
import platform
import subprocess
import sys
import warnings
from pathlib import Path

import astropy
import numpy as np
from astropy import units as u
from astropy.io.votable import from_table, parse_single_table
from astropy.io.votable.exceptions import W50

from photometry import RATE, WIRE, read_rates
from products import RATES, read_gaia, read_tess, read_view, write_view
from reference import check, check_gaia, check_tess
from snapshots import SOURCES, load


def baseline_tess(data):
    # Recreate the issue's user path from a real FITS slice. Native FITS alone
    # does not populate Astropy's VOUnit custom-unit registry.
    view = read_tess(data)
    buf = io.BytesIO()
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        from_table(view).to_xml(buf, tabledata_format="tabledata")
        parse_single_table(io.BytesIO(buf.getvalue()))
    return {"writer_and_read_W50": sum(issubclass(w.category, W50) for w in caught)}


def baseline_gaia(data):
    try:
        read_rates(data, RATES["gaia"])
    except ValueError as exc:
        old_error = str(exc)
    else:
        raise ValueError("Original ID-only adapter unexpectedly accepted this Gaia file")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        original = parse_single_table(io.BytesIO(data)).to_table(use_names_over_ids=True)
    unknown = converted = 0
    for name in RATES["gaia"]:
        if isinstance(original[name].unit, u.UnrecognizedUnit):
            unknown += 1
        else:
            try:
                original[name].quantity.to_value(RATE)
            except u.UnitConversionError:
                continue
            converted += 1
    return {
        "original_adapter": old_error,
        "unrecognized": unknown,
        "convertible": converted,
        "read_warnings": len(caught),
    }


def adapted(product, data):
    read, verify = {"gaia": (read_gaia, check_gaia), "tess": (read_tess, check_tess)}[product]
    view = read(data)
    verify(data, view)
    encoded = write_view(view, product)
    result = read_view(encoded, product)
    checks = verify(data, result)
    masked = 0
    for name in RATES[product]:
        col = result[name]
        # Printed unit names and is_equivalent() can both be misleading here.
        values = col.quantity.to_value(RATE)
        mask = np.ma.getmaskarray(col)
        masked += int(mask.sum())
        np.testing.assert_array_equal(values[~mask], np.asarray(col)[~mask])
    return {
        **checks,
        "rows": len(result),
        "fields": len(result.colnames),
        "cells": len(result) * len(result.colnames),
        "masked_rates": masked,
        "rate_cells": len(result) * len(RATES[product]),
        "view_sha256": hashlib.sha256(encoded).hexdigest(),
    }


def worker(cache, order, mode):
    sources = {key: load(cache, key) for key in order}
    if mode == "baseline":
        functions = {"gaia": baseline_gaia, "tess": baseline_tess}
        return {key: functions[key](sources[key]) for key in order}
    if mode == "primed":
        baseline_tess(sources["tess"])
    return {key: adapted(key, sources[key]) for key in order}


def controls(cache):
    gaia = load(cache, "gaia")
    tess = load(cache, "tess")
    changes = [
        ("Gaia unit", read_gaia, gaia.replace(WIRE.encode(), b"Jy", 1)),
        (
            "Gaia band",
            read_gaia,
            gaia.replace(b'ucd="phot.flux;em.opt"', b'ucd="phot.flux;em.opt.B"', 1),
        ),
        ("TESS unit", read_tess, tess.replace(b"'e-/s    '", b"'Jy      '", 1)),
        (
            "TESS time",
            read_tess,
            tess.replace(b"BJDREFI =              2457000", b"BJDREFI =              2457999", 1),
        ),
    ]
    failures = {}
    for title, reader, changed in changes:
        try:
            reader(changed)
        except ValueError as exc:
            failures[title] = str(exc)
        else:
            raise ValueError(f"Failed control {title}")
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument(
        "--fetch", action="store_true", help="fetch missing, hash-pinned test inputs"
    )
    parser.add_argument("--worker", nargs=3, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        mode, *order = args.worker
        print(json.dumps(worker(args.cache, order, mode)))
        return
    for key in SOURCES:
        load(args.cache, key, fetch=args.fetch)
    report = {
        "astropy": astropy.__version__,
        "numpy": np.__version__,
        "python": platform.python_version(),
        "sources": SOURCES,
        "rejected": controls(args.cache),
    }
    reference = None
    for mode in ("baseline", "adapted", "primed"):
        report[mode] = {}
        for order in (("gaia", "tess"), ("tess", "gaia")):
            command = [
                sys.executable,
                "-B",
                __file__,
                "--cache",
                str(args.cache),
                "--worker",
                mode,
                *order,
            ]
            run = json.loads(subprocess.check_output(command))
            report[mode][" then ".join(order)] = run
            if mode == "baseline":
                check(
                    run["gaia"]["unrecognized"] == (6 if order[0] == "tess" else 0),
                    "Baseline changed. Recheck the upstream issue on this version.",
                )
                check(run["gaia"]["convertible"] == 0, "Baseline unit behavior changed")
            else:
                if reference is None:
                    reference = run
                check(reference == run, "Order or registry state changed the result")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
