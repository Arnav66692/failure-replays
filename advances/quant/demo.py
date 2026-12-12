"""Re-audit saved public selections locally without importing Freqtrade or pandas."""

import json
from datetime import UTC, datetime
from pathlib import Path

from candle_audit import Candle, Choice, audit_choices


def clock(timestamp_ns):
    return datetime.fromtimestamp(timestamp_ns // 10**9, UTC).strftime("%H:%M")


def main():
    evidence = json.loads(
        Path(__file__).with_name("evidence.json").read_text(encoding="utf-8")
    )
    before, after = (evidence[key]["first_window"] for key in ("before", "after"))
    if before["candles"] != after["candles"] or len(before["choices"]) != 5:
        raise ValueError("Inconsistent demo window")
    candles = [Candle(**row) for row in before["candles"]]
    by_id = {c.source_id: c for c in candles}
    original, patched = (
        audit_choices(candles, [Choice(**item) for item in snapshot["choices"]])
        for snapshot in (before, after)
    )
    print("XRP/ETH  2019-10-11 UTC  |  Cutoff Audit on saved Freqtrade selections")
    print("Decision   Original close time    Early by   Patched close time")
    for old, new in zip(original, patched, strict=True):
        if old.selected_id is None or new.selected_id is None:
            raise ValueError("Missing example candle")
        if (old.query_id, old.cutoff_ns, old.expected_id) != (
            new.query_id,
            new.cutoff_ns,
            new.selected_id,
        ):
            raise ValueError("Unexpected patched selection")
        print(
            f"  {clock(old.cutoff_ns)}          {clock(by_id[old.selected_id].close_ns)}"
            f"              {old.early_ns // 10**9:3}s           {clock(by_id[new.selected_id].close_ns)}"
        )
    print(
        f"Early reads in this window: {sum(row.early_ns > 0 for row in original)} before, "
        f"{sum(row.early_ns > 0 for row in patched)} after."
    )


if __name__ == "__main__":
    main()
