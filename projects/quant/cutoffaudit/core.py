"""Batch point-in-time join using integer Unix nanoseconds throughout."""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise

Key = tuple[str, str]


def _integer(name: str, value: int, minimum: int = -(1 << 63)) -> None:
    if type(value) is not int or not minimum <= value < 1 << 63:
        raise ValueError(f"{name} requires an integer in [{minimum}, {2**63 - 1}]")


def _label(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{name} must be nonempty without surrounding whitespace")


@dataclass(frozen=True, slots=True)
class Record:
    source_id: str
    feed: str
    instrument: str
    event_ns: int
    receipt_ns: int
    value: str
    order: int | None = None

    def __post_init__(self) -> None:
        _label("source_id", self.source_id)
        _label("feed", self.feed)
        _label("instrument", self.instrument)
        _integer("event_ns", self.event_ns)
        _integer("receipt_ns", self.receipt_ns)
        if not isinstance(self.value, str) or not self.value.strip():
            raise ValueError("value must be nonempty text")
        if self.order is not None:
            _integer("order", self.order, 0)

    @property
    def key(self) -> Key:
        return self.feed, self.instrument

    @property
    def rank(self) -> tuple[int, int, int]:
        return self.event_ns, self.receipt_ns, self.order or 0


@dataclass(frozen=True, slots=True)
class Query:
    query_id: str
    feed: str
    instrument: str
    cutoff_ns: int

    def __post_init__(self) -> None:
        _label("query_id", self.query_id)
        _label("feed", self.feed)
        _label("instrument", self.instrument)
        _integer("cutoff_ns", self.cutoff_ns)

    @property
    def key(self) -> Key:
        return self.feed, self.instrument


@dataclass(frozen=True, slots=True)
class Decision:
    query: Query
    event_only: Record | None
    corrected: Record | None
    reason: str

    @property
    def early_ns(self) -> int | None:
        if self.event_only is None:
            return None
        return max(0, self.event_only.receipt_ns - self.query.cutoff_ns)


def _unique(ids: Iterable[str], field: str) -> None:
    seen = set()
    for identifier in ids:
        if identifier in seen:
            raise ValueError(f"duplicate {field} {identifier!r}")
        seen.add(identifier)


def _check_ties(rows: list[Record]) -> None:
    for left, right in pairwise(rows):
        if (
            left.event_ns == right.event_ns
            and left.receipt_ns == right.receipt_ns
            and left.key == right.key
            and (left.order is None or right.order is None or left.order == right.order)
        ):
            raise ValueError(
                f"ambiguous tie between {left.source_id!r} and {right.source_id!r} "
                "requires distinct explicit order values"
            )


def _decide(
    q: Query,
    baseline: Record | None,
    known: Record | None,
    groups: set[Key],
    max_age_ns: int | None,
) -> Decision:
    if baseline is None:
        reason = "before_first_event" if q.key in groups else "unknown_key"
        return Decision(q, None, None, reason)
    if max_age_ns is not None and q.cutoff_ns - baseline.event_ns > max_age_ns:
        # All earlier events are stale too. Both methods use the same age rule.
        return Decision(q, None, None, "stale")
    if known is None:
        return Decision(q, baseline, None, "first_receipt_pending")
    if max_age_ns is not None and q.cutoff_ns - known.event_ns > max_age_ns:
        return Decision(q, baseline, None, "prior_event_stale")
    if known is baseline:
        reason = "same"
    elif known.event_ns == baseline.event_ns:
        reason = "same_event_update_pending"
    else:
        reason = "newer_event_pending"
    return Decision(q, baseline, known, reason)


def audit(
    records: Iterable[Record],
    queries: Iterable[Query],
    *,
    max_age_ns: int | None = None,
) -> list[Decision]:
    """Choose the largest (event, receipt, order) in each feed and instrument.

    The diagnostic baseline filters on event time alone. The corrected answer
    filters on both clocks. The optional event-age limit is inclusive.
    """
    if max_age_ns is not None:
        _integer("max_age_ns", max_age_ns, 0)
    by_event = sorted(
        records,
        key=lambda r: (r.event_ns, r.feed, r.instrument, r.receipt_ns, r.order or 0),
    )
    requests = list(queries)
    _unique((r.source_id for r in by_event), "source_id")
    _unique((q.query_id for q in requests), "query_id")
    _check_ties(by_event)
    groups = {r.key for r in by_event}
    by_ready = sorted(by_event, key=lambda r: max(r.event_ns, r.receipt_ns))

    # Advance two independent cursors for each cutoff. Late revisions to
    # older events can become eligible without displacing a newer event.
    baseline: dict[Key, Record] = {}
    known: dict[Key, Record] = {}
    i = j = 0
    results: dict[str, Decision] = {}
    for q in sorted(requests, key=lambda q: q.cutoff_ns):
        while i < len(by_event) and by_event[i].event_ns <= q.cutoff_ns:
            row = by_event[i]
            baseline[row.key] = row
            i += 1
        while j < len(by_ready):
            row = by_ready[j]
            if max(row.event_ns, row.receipt_ns) > q.cutoff_ns:
                break
            current = known.get(row.key)
            if current is None or current.rank < row.rank:
                known[row.key] = row
            j += 1
        results[q.query_id] = _decide(
            q, baseline.get(q.key), known.get(q.key), groups, max_age_ns
        )
    return [results[q.query_id] for q in requests]


def summarize(decisions: Iterable[Decision]) -> dict:
    """Count timing failures separately from changes in the reported value."""
    reasons: Counter[str] = Counter()
    early = changed = comparable = missing = future_event = future_receipt = 0
    max_early = 0
    for d in decisions:
        reasons[d.reason] += 1
        if d.early_ns:
            early += 1
            max_early = max(max_early, d.early_ns)
        if d.corrected is None:
            missing += 1
            continue
        future_event += d.corrected.event_ns > d.query.cutoff_ns
        future_receipt += d.corrected.receipt_ns > d.query.cutoff_ns
        if d.event_only is not None:
            comparable += 1
            changed += d.event_only.value != d.corrected.value
    return {
        "decisions": reasons.total(),
        "reasons": dict(sorted(reasons.items())),
        "event_only_early": early,
        "max_early_ns": max_early,
        "both_present": comparable,
        "value_changes_when_both_present": changed,
        "corrected_missing": missing,
        "corrected_future_event": future_event,
        "corrected_future_receipt": future_receipt,
    }
