"""Strict CSV parsing and atomic, no-overwrite publication."""

import csv
import os
import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, TypeVar

from .core import Decision, Query, Record, audit, summarize

_Row = TypeVar("_Row", Record, Query)

RECORD_FIELDS = ("source_id", "feed", "instrument", "event_ns", "receipt_ns", "value")
QUERY_FIELDS = ("query_id", "feed", "instrument", "cutoff_ns")
CANDIDATE_FIELDS = ("source_id", "event_ns", "receipt_ns", "order", "value", "age_ns")
OUTPUT_FIELDS = (
    *QUERY_FIELDS,
    "reason",
    "event_only_early_ns",
    *(
        f"{method}_{field}"
        for method in ("event_only", "corrected")
        for field in CANDIDATE_FIELDS
    ),
)


def parse_integer(field: str, raw: str) -> int:
    if not re.fullmatch(r"-?[0-9]+", raw):
        raise ValueError(f"{field} requires a decimal integer, got {raw!r}")
    return int(raw)


def _read(path: Path, cls: type[_Row]) -> Iterator[_Row]:
    allow_order = cls is Record
    required = RECORD_FIELDS if allow_order else QUERY_FIELDS
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file, strict=True)
        try:
            fields = next(reader, [])
            allowed = set(required)
            if allow_order and "order" in fields:
                allowed.add("order")
            if len(fields) != len(allowed) or set(fields) != allowed:
                suffix = " and optional order" if allow_order else ""
                raise ValueError(f"expected columns {', '.join(required)}{suffix}")
            for cells in reader:
                if len(cells) != len(fields):
                    raise ValueError(
                        f"expected {len(fields)} fields, found {len(cells)}"
                    )
                row: dict[str, Any] = dict(zip(fields, cells, strict=True))
                for name in fields:
                    if name.endswith("_ns") or name == "order":
                        raw = row[name]
                        row[name] = (
                            None
                            if name == "order" and not raw
                            else parse_integer(name, raw)
                        )
                yield cls(**row)
        except (csv.Error, ValueError) as exc:
            raise ValueError(f"{path} line {reader.line_num}: {exc}") from exc


def _candidate(record: Record | None, cutoff_ns: int) -> tuple:
    if record is None:
        return (None,) * len(CANDIDATE_FIELDS)
    return (
        record.source_id,
        record.event_ns,
        record.receipt_ns,
        record.order,
        record.value,
        cutoff_ns - record.event_ns,
    )


def write_csv(destination: Path, decisions: Iterable[Decision]) -> None:
    """The final path only appears once the entire file has been written."""
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", dir=destination.parent, encoding="utf-8", newline="", delete=False
        ) as file:
            temporary = file.name
            writer = csv.writer(file, lineterminator="\n", quoting=csv.QUOTE_ALL)
            writer.writerow(OUTPUT_FIELDS)
            for d in decisions:
                q = d.query
                writer.writerow(
                    (
                        q.query_id,
                        q.feed,
                        q.instrument,
                        q.cutoff_ns,
                        d.reason,
                        d.early_ns,
                        *_candidate(d.event_only, q.cutoff_ns),
                        *_candidate(d.corrected, q.cutoff_ns),
                    )
                )
            file.flush()
            os.fsync(file.fileno())
        # A hard link in the same directory fails if anyone won the race
        # for this destination, including a pre-existing dangling symlink.
        os.link(temporary, destination)
    finally:
        if temporary is not None:
            os.unlink(temporary)


def run_csv(
    sources: Path, queries: Path, output: Path, *, max_age_ns: int | None = None
) -> dict:
    decisions = audit(
        _read(sources, Record),
        _read(queries, Query),
        max_age_ns=max_age_ns,
    )
    report = summarize(decisions)
    write_csv(output, decisions)
    return report
