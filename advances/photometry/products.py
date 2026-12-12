"""Validate and transport two explicit photometry views with their native field metadata."""

import io
import json
import re
from xml.dom import Node

import astropy.units as u
import numpy as np
from astropy.io import fits
from astropy.table import MaskedColumn, Table
from defusedxml.minidom import parseString

from photometry import NAMESPACE, RATE, WIRE, read_rates, write_rates

# These are product contracts, not a dictionary of global unit aliases.
GAIA = {"source_id": ("long", "meta.id", "")}
for band, suffix in (("g", ""), ("bp", ".B"), ("rp", ".R")):
    prefix = f"phot_{band}_mean_"
    flux = "phot.flux;em.opt" + suffix
    GAIA[prefix + "flux"] = ("double", flux, WIRE)
    GAIA[prefix + "flux_error"] = ("float", "stat.error;" + flux, WIRE)
    GAIA[prefix + "flux_over_error"] = ("float", "stat.snr;" + flux, "")
    GAIA[prefix + "mag"] = ("float", "phot.mag;em.opt" + suffix, "mag")

TESS = {
    "TIME": ("D", "BJD - 2457000, days"),
    "CADENCENO": ("J", None),
    "QUALITY": ("J", None),
    **{
        name: ("E", "e-/s")
        for name in (
            "SAP_FLUX",
            "SAP_FLUX_ERR",
            "SAP_BKG",
            "SAP_BKG_ERR",
            "PDCSAP_FLUX",
            "PDCSAP_FLUX_ERR",
        )
    },
}
CLOCK = {
    "TIMESYS": "TDB",
    "BJDREFI": 2457000,
    "BJDREFF": 0,
    "TIMEUNIT": "d",
    "TIMEREF": "SOLARSYSTEM",
}
SCHEMAS = {"gaia": GAIA, "tess": TESS}
RATES = {
    key: tuple(k for k, spec in schema.items() if spec[-1] in {WIRE, "e-/s"})
    for key, schema in SCHEMAS.items()
}
INFO = "photometry.original.v1"


def children(parent, name):
    return [
        node
        for node in parent.childNodes
        if node.nodeType == Node.ELEMENT_NODE
        and node.localName == name
        and node.namespaceURI == NAMESPACE
    ]


def one(items, what):
    if len(items) != 1:
        raise ValueError(f"Expected exactly one {what}")
    return items[0]


def read_gaia(data: bytes) -> Table:
    """Project a trusted, local Gaia DR3 gaia_source TABLEDATA response by unique name."""
    with parseString(data, forbid_dtd=True) as doc:
        root = doc.documentElement
        resource = one(
            [n for n in children(root, "RESOURCE") if n.getAttribute("type") == "results"],
            "result resource",
        )
        for node in children(root, "RESOURCE"):
            if node is not resource:
                if node.getAttribute("type") != "meta" or node.getElementsByTagNameNS("*", "TABLE"):
                    raise ValueError("Unexpected resource")
                root.removeChild(node)
        table = one(children(resource, "TABLE"), "result table")
        payload = one(children(one(children(table, "DATA"), "DATA"), "TABLEDATA"), "TABLEDATA")
        releases = [
            x.getAttribute("value")
            for x in children(resource, "PARAM")
            if x.getAttribute("name") == "RELEASE"
        ]
        status = [
            x.getAttribute("value")
            for x in children(resource, "INFO")
            if x.getAttribute("name") == "QUERY_STATUS"
        ]
        queries = [
            x.getAttribute("value")
            for x in children(resource, "INFO")
            if x.getAttribute("name") == "QUERY"
        ]
        query = one(queries, "Gaia query")
        if (
            releases != ["Gaia DR3"]
            or status != ["OK"]
            or not re.search(r"\bfrom\s+gaiadr3\.gaia_source\b", query, re.IGNORECASE)
        ):
            raise ValueError("Require a complete Gaia DR3 response")
        fields = children(table, "FIELD")
        names = [f.getAttribute("name") for f in fields]
        ids = [f.getAttribute("ID") for f in fields if f.hasAttribute("ID")]
        if not all(names) or len(set(names)) != len(names) or len(set(ids)) != len(ids):
            raise ValueError("Ambiguous Gaia names or IDs")
        if not GAIA.keys() <= set(names):
            raise ValueError("Missing Gaia field")
        metadata = {}
        for f, name in zip(fields, names, strict=True):
            if f.getAttribute("ID") in GAIA and f.getAttribute("ID") != name:
                raise ValueError("ID shadows a projected field")
            if name not in GAIA:
                table.removeChild(f)
                continue
            signature = tuple(f.getAttribute(k) for k in ("datatype", "ucd", "unit"))
            if (
                signature != GAIA[name]
                or f.hasAttribute("arraysize")
                or f.getAttribute("ID") not in ("", name, name.upper())
            ):
                raise ValueError(f"Gaia field conflict for {name}")
            description = one(children(f, "DESCRIPTION"), f"{name} description")
            metadata[name] = {
                "attrs": dict(f.attributes.items()),
                "description": "".join(
                    n.data
                    for n in description.childNodes
                    if n.nodeType in (n.TEXT_NODE, n.CDATA_SECTION_NODE)
                ),
            }
            # Temporary IDs only after checking identity, scalar type, UCD and literal unit.
            f.setAttribute("ID", name)
        for row in children(payload, "TR"):
            cells = children(row, "TD")
            if len(cells) != len(names):
                raise ValueError("Gaia row width differs from field count")
            for name, cell in zip(names, cells, strict=True):
                if name not in GAIA:
                    row.removeChild(cell)
        view = read_rates(doc.toxml(encoding="utf-8"), RATES["gaia"])[list(GAIA)]
    view.meta["origin"] = {"release": releases[0]}
    for name in GAIA:
        view[name].meta["original"] = metadata[name]
    return view


def _valid_target(origin):
    return all(type(origin.get(k)) is int and origin[k] > 0 for k in ("TICID", "SECTOR"))


def _check_tess_headers(primary, light):
    """Do not silently choose among duplicate or contradictory declarations."""
    keys = (*CLOCK, "TICID", "SECTOR", "SIMDATA", "TELESCOP", "ORIGIN", "PROCVER")
    for header in (primary, light):
        for key in (*keys, "TIMEZERO", "TIMEOFFS"):
            if key in header and header.count(key) != 1:
                raise ValueError(f"Duplicate TESS card {key}")
        if any(header.get(key, 0) != 0 for key in ("TIMEZERO", "TIMEOFFS")):
            raise ValueError("Unsupported TESS time offset")
    for key in keys:
        if key in primary and key in light and primary[key] != light[key]:
            raise ValueError(f"Conflicting TESS card {key}")


def read_tess(data: bytes) -> Table:
    """Read unscaled TESS SPOC light curves without rejecting flagged cadences."""
    with fits.open(io.BytesIO(data), memmap=False) as hdus:
        primary = hdus[0].header
        light = one([h for h in hdus if h.name == "LIGHTCURVE"], "LIGHTCURVE")
        header = light.header
        _check_tess_headers(primary, header)
        if (
            not _valid_target(primary)
            or primary.get("TELESCOP") != "TESS"
            or primary.get("ORIGIN") != "NASA/Ames"
            or not primary.get("PROCVER", "").startswith("spoc-")
            or header.get("TICID") != primary["TICID"]
            or header.get("TELESCOP") != "TESS"
            or header.get("SIMDATA") is not False
            or any(header.get(k) != v for k, v in CLOCK.items())
        ):
            raise ValueError("Unexpected TESS producer or time reference")
        names = light.columns.names
        if len({n.upper() for n in names}) != len(names) or not TESS.keys() <= set(names):
            raise ValueError("Missing or duplicate TESS columns")
        view = Table(masked=True)
        view.meta["origin"] = {k: header[k] for k in (*CLOCK, "TICID")}
        view.meta["origin"].update({k: primary[k] for k in ("SECTOR", "PROCVER", "ORIGIN")})
        for name, spec in TESS.items():
            index = names.index(name) + 1
            keys = [f"{key}{index}" for key in ("TTYPE", "TFORM", "TUNIT", "TDISP")]
            raw = {k: header[k] for k in keys if k in header}
            if (
                (header[keys[1]], header.get(keys[2])) != spec
                or any(header.count(k) != 1 for k in raw)
                or any(f"{key}{index}" in header for key in ("TSCAL", "TZERO", "TDIM", "TNULL"))
            ):
                raise ValueError(f"TESS field conflict for {name}")
            values = light.data[name]
            unit = RATE if name in RATES["tess"] else (u.d if name == "TIME" else None)
            view[name] = MaskedColumn(values, mask=np.isnan(values), unit=unit, copy=True)
            view[name].meta["original"] = raw
    return view


def validate(view, product):
    schema = SCHEMAS[product]
    origin = view.meta["origin"]
    if product == "gaia" and origin.get("release") != "Gaia DR3":
        raise ValueError("Changed Gaia release")
    if product == "tess" and (
        not _valid_target(origin)
        or any(origin.get(k, 0) != 0 for k in ("TIMEZERO", "TIMEOFFS"))
        or any(origin.get(k) != v for k, v in CLOCK.items())
        or origin.get("ORIGIN") != "NASA/Ames"
        or not origin.get("PROCVER", "").startswith("spoc-")
    ):
        raise ValueError("Missing TESS target or changed time reference or producer")
    if view.colnames != list(schema):
        raise ValueError("Unexpected projection")
    for name in schema:
        if view[name].ndim != 1:
            raise ValueError(f"Expected scalar values for {name}")
        expected = (
            RATE
            if name in RATES[product]
            else (u.d if name == "TIME" else u.mag if name.endswith("_mag") else None)
        )
        raw = view[name].meta["original"]
        if product == "gaia":
            attrs = raw["attrs"]
            signature = (attrs["datatype"], attrs["ucd"], attrs.get("unit", ""))
            if (
                attrs["name"] != name
                or signature != schema[name]
                or view[name].meta["ucd"] != attrs["ucd"]
                or raw["description"] != view[name].description
            ):
                raise ValueError(f"Changed Gaia metadata for {name}")
        else:
            index = one(
                [k[5:] for k in raw if k.startswith("TTYPE") and raw[k] == name],
                f"{name} type card",
            )
            if (raw["TFORM" + index], raw.get("TUNIT" + index)) != schema[name]:
                raise ValueError(f"Changed TESS metadata for {name}")
        dtype = {"D": "f8", "double": "f8", "E": "f4", "float": "f4", "long": "i8", "J": "i4"}[
            schema[name][0]
        ]
        if view[name].dtype.newbyteorder("=") != np.dtype(dtype):
            raise ValueError(f"Unexpected projected precision for {name}")
        if view[name].unit != expected:
            raise ValueError(f"Unexpected projected unit for {name}")


def write_view(view: Table, product: str) -> bytes:
    """Bundle native declarations in RESOURCE/INFO without assigning them as VOUnits."""
    validate(view, product)
    packet = {
        "product": product,
        "origin": view.meta["origin"],
        "fields": {name: view[name].meta["original"] for name in view.colnames},
    }
    # Astropy uses a display hint to round TABLEDATA. Keep the declaration in
    # the packet without changing either the caller's table or its measurements.
    staging = view
    if product == "gaia":
        staging = view.copy()
        for column in staging.itercols():
            column.meta.pop("precision", None)
    with parseString(write_rates(staging, RATES[product]), forbid_dtd=True) as doc:
        resource = one(children(doc.documentElement, "RESOURCE"), "resource")
        info = doc.createElementNS(NAMESPACE, "INFO")
        info.setAttribute("name", INFO)
        info.setAttribute("value", json.dumps(packet, separators=(",", ":"), sort_keys=True))
        resource.insertBefore(info, one(children(resource, "TABLE"), "table"))
        return doc.toxml(encoding="utf-8")


def read_view(data: bytes, product: str) -> Table:
    """Read this module's own trusted projections. Product choice is explicit."""
    with parseString(data, forbid_dtd=True) as doc:
        resource = one(children(doc.documentElement, "RESOURCE"), "resource")
        info = one(
            [n for n in children(resource, "INFO") if n.getAttribute("name") == INFO],
            "source metadata record",
        )
        fields = children(one(children(resource, "TABLE"), "table"), "FIELD")
        if [f.getAttribute("name") for f in fields] != list(SCHEMAS[product]) or any(
            (f.getAttribute("name") != f.getAttribute("ID") or f.hasAttribute("arraysize"))
            for f in fields
        ):
            raise ValueError("Changed projected field identity")
        packet = json.loads(info.getAttribute("value"))
        if packet["product"] != product or packet["fields"].keys() != SCHEMAS[product].keys():
            raise ValueError("Mismatched product metadata")
    view = read_rates(data, RATES[product])
    view.meta["origin"] = packet["origin"]
    for name in view.colnames:
        view[name].meta["original"] = packet["fields"][name]
        if product == "gaia":
            raw = packet["fields"][name]
            if " ".join((view[name].description or "").split()) != " ".join(
                raw["description"].split()
            ):
                raise ValueError(f"Description mismatch for {name}")
            # Astropy word-wraps descriptions on write.
            view[name].description = raw["description"]
    validate(view, product)
    return view
