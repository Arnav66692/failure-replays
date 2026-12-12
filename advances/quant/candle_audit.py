"""Audit one stream of selected candle IDs against close and receipt cutoffs."""

import csv
import json
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

# Use this workspace's Cutoff Audit without requiring a package installation.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "projects" / "quant"))
try:
    from cutoffaudit import Query, Record, audit
    from cutoffaudit._cli import SafeParser
    from cutoffaudit.core import _integer, _label
    from cutoffaudit.csvio import parse_integer
finally:
    sys.path.pop(0)


@dataclass(frozen=True, slots=True)
class Candle:
    source_id: str
    open_ns: int
    close_ns: int
    value: str
    receipt_ns: int | None = None

    def __post_init__(self) -> None:
        _label("source_id", self.source_id)
        _integer("open_ns", self.open_ns)
        _integer("close_ns", self.close_ns)
        if self.close_ns <= self.open_ns:
            raise ValueError("Candle close must follow open")
        if self.receipt_ns is not None:
            _integer("receipt_ns", self.receipt_ns)
        if not isinstance(self.value, str) or not self.value.strip():
            raise ValueError("Candle value must be nonempty text")

    @property
    def available_ns(self) -> int:
        """The final close cannot be known before the interval ends."""
        if self.receipt_ns is None:
            return self.close_ns
        return max(self.close_ns, self.receipt_ns)


@dataclass(frozen=True, slots=True)
class Choice:
    query_id: str
    cutoff_ns: int
    selected_id: str | None

    def __post_init__(self) -> None:
        _label("query_id", self.query_id)
        _integer("cutoff_ns", self.cutoff_ns)
        if self.selected_id is not None:
            _label("selected_id", self.selected_id)


@dataclass(frozen=True, slots=True)
class Finding:
    query_id: str
    cutoff_ns: int
    selected_id: str | None
    expected_id: str | None
    early_ns: int
    value_changed: bool


def audit_choices(candles: list[Candle], choices: list[Choice]) -> list[Finding]:
    """Compare actual selections with the latest closed and received version.

    Use one instrument, feed and interval per call. The candle label is its
    open time. Equality at cutoff is eligible. Versions sharing both open
    and availability are ambiguous and rejected by Cutoff Audit.
    """
    stream = ("candles", "single")
    rows = [
        Record(c.source_id, *stream, c.open_ns, c.available_ns, c.value)
        for c in candles
    ]
    requests = [Query(q.query_id, *stream, q.cutoff_ns) for q in choices]
    try:
        decisions = audit(rows, requests)
    except ValueError:
        # Keep duplicate IDs and tied version names out of diagnostics.
        raise ValueError("Duplicate IDs or ambiguous candle versions") from None

    by_id = {row.source_id: row for row in rows}
    findings = []
    for choice, decision in zip(choices, decisions, strict=True):
        selected = (
            by_id.get(choice.selected_id) if choice.selected_id is not None else None
        )
        if choice.selected_id is not None and selected is None:
            raise ValueError("Selected candle ID is absent from the source stream")
        expected = decision.corrected
        findings.append(
            Finding(
                choice.query_id,
                choice.cutoff_ns,
                choice.selected_id,
                expected.source_id if expected is not None else None,
                max(0, selected.receipt_ns - choice.cutoff_ns) if selected else 0,
                selected is not None
                and expected is not None
                and selected.value != expected.value,
            )
        )
    return findings


def summarize_findings(
    findings: list[Finding], *, candles: Sequence[Candle] | None = None
) -> dict:
    """Report counts and one-based row positions without IDs, values or dates.

    Supply the original candles to count receipt coverage once per source
    version, including candles that were never selected.
    """
    first = None
    future = stale = missing = changed = max_early = 0
    for position, row in enumerate(findings, 1):
        if row.early_ns:
            future += 1
            max_early = max(max_early, row.early_ns)
            if first is None:
                first = {"query_position": position, "early_ns": row.early_ns}
        elif row.selected_id != row.expected_id:
            if row.selected_id is None:
                missing += 1
            else:
                stale += 1
        changed += row.value_changed
    report: dict = {
        "decisions": len(findings),
        "future_reads": future,
        "wrong_selections": future + stale + missing,
        "stale_selections": stale,
        "missing_selections": missing,
        "values_changed": changed,
        "max_early_ns": max_early,
        "first_future_read": first,
    }
    if candles is not None:
        observed = sum(c.receipt_ns is not None for c in candles)
        report["assumed_close_rows"] = len(candles) - observed
        report["observed_receipt_rows"] = observed
    return report


def _rows(path: Path, required: set[str], optional: set[str]) -> Iterator[dict]:
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file, strict=True)
        fields = next(reader, [])
        names = set(fields)
        if len(names) != len(fields) or not required <= names <= required | optional:
            raise ValueError("Unexpected CSV header")
        for cells in reader:
            row: dict[str, str | int | None] = {}
            for field, value in zip(fields, cells, strict=True):
                if not value and field == "selected_id":
                    row[field] = None
                elif field.endswith("_ns"):
                    row[field] = parse_integer(field, value)
                else:
                    row[field] = value
            yield row


def main(argv: Sequence[str] | None = None) -> int:
    parser = SafeParser(prog="candle_audit.py", description=__doc__)
    parser.add_argument(
        "candles",
        type=Path,
        help="source_id,open_ns,close_ns,value[,receipt_ns] (omit receipt column to assume close)",
    )
    parser.add_argument(
        "choices", type=Path, help="query_id,cutoff_ns,selected_id (blank if missing)"
    )
    try:
        args = parser.parse_args(argv)
        sources = _rows(
            args.candles, {"source_id", "open_ns", "close_ns", "value"}, {"receipt_ns"}
        )
        choices = _rows(args.choices, {"query_id", "cutoff_ns", "selected_id"}, set())
        candles = [Candle(**r) for r in sources]
        findings = audit_choices(candles, [Choice(**r) for r in choices])
        if not findings:
            raise ValueError("No decisions")
    except (ValueError, OSError, csv.Error):
        print(json.dumps({"error": "invalid_input"}))
        return 2
    report = summarize_findings(findings, candles=candles)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if report["wrong_selections"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
