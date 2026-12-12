"""Explicit field contracts for electron rates in a single local VOTable 1.4 TABLEDATA table."""
import io
from xml.dom import Node

import astropy.units as u
from astropy.io.votable import from_table, parse_single_table
from astropy.io.votable.exceptions import W50
from astropy.table import Column, Table
from defusedxml.minidom import parseString
from warnings import catch_warnings, simplefilter

WIRE = "'electron'.s**-1"
RATE = u.electron / u.s
NAMESPACE = "http://www.ivoa.net/xml/VOTable/v1.3"


def _ids(ids):
    ids = tuple(ids)
    if not ids or len(set(ids)) != len(ids) or not all(isinstance(x, str) and x for x in ids):
        raise ValueError("Provide distinct, nonempty electron rate column IDs")
    return ids


def _wire(data, ids, *, writing):
    with parseString(data, forbid_dtd=True) as doc:
        root = doc.documentElement
        if (root.namespaceURI, root.localName, root.getAttribute("version")) != (
            NAMESPACE, "VOTABLE", "1.4"
        ):
            raise ValueError("Expected VOTable 1.4")
        tables = doc.getElementsByTagNameNS("*", "TABLE")
        if len(tables) != 1 or tables[0].namespaceURI != NAMESPACE:
            raise ValueError("Expected exactly one TABLE")
        table = tables[0]
        if len(table.getElementsByTagNameNS(NAMESPACE, "TABLEDATA")) != 1:
            raise ValueError("Expected an inline TABLEDATA payload")
        if any(doc.getElementsByTagNameNS("*", name) for name in ("STREAM", "BINARY", "BINARY2", "FITS")):
            raise ValueError("External or binary payload not supported")
        fields = {}
        for field in table.childNodes:
            if field.nodeType != Node.ELEMENT_NODE or field.localName != "FIELD":
                continue
            key = field.getAttribute("ID")
            if not key or key in fields or field.namespaceURI != NAMESPACE:
                raise ValueError("Invalid, missing or duplicate field ID")
            fields[key] = field
        for key in ids:
            if key not in fields:
                raise ValueError(f"{key} field missing")
            field = fields[key]
            if field.getAttribute("datatype") not in {"float", "double"} or field.hasAttribute("arraysize"):
                raise ValueError(f"{key} must be a scalar float or double")
            if writing:
                if field.hasAttribute("unit"):
                    raise ValueError(f"{key} unexpected unit after staging")
                field.setAttribute("unit", WIRE)
            else:
                if field.getAttribute("unit") != WIRE:
                    raise ValueError(f"{key} requires the exact declared unit {WIRE}")
                # Bind from the caller's field contract only, bypassing custom-unit lookup.
                field.removeAttribute("unit")
        return doc.toxml(encoding="utf-8")


def read_rates(data: bytes, column_ids) -> Table:
    """Decode the approved field IDs only. Caller must know the producer's physical units."""
    ids = _ids(column_ids)
    xml = _wire(data, ids, writing=False)
    result = parse_single_table(io.BytesIO(xml), verify="exception").to_table()
    for key in ids:
        if key not in result.colnames or result[key].unit is not None:
            raise ValueError(f"Column mapping changed for {key}")
        result[key].unit = RATE
    return result


def write_rates(table: Table, column_ids) -> bytes:
    """Encode an Astropy Table without relabelling numbers measured in different units."""
    ids = _ids(column_ids)
    staged = table.copy()
    for key in ids:
        if key not in table.colnames or not isinstance(table[key], Column) or table[key].unit != RATE:
            raise ValueError(f"{key} must already be an Astropy column in electrons per second")
        staged[key].unit = None
    buf = io.BytesIO()
    with catch_warnings():
        simplefilter("error", W50)
        from_table(staged).to_xml(buf, tabledata_format="tabledata")
    return _wire(buf.getvalue(), ids, writing=True)
