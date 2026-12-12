"""Offline DuckDB interval replay. The reference uses the Python input triples."""

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
TAGS = ("standard", "express")  # Declaration order is deliberately nonalphabetic.
DAY = 86_400_000_000
TYPE = "UNION(standard INTERVAL, express INTERVAL)"
Span = tuple[int, int, int]


@dataclass(frozen=True)
class Row:
    id: int
    tag: str | None
    span: Span | None

    @property
    def ticks(self):
        if self.span is None:
            return None
        months, days, micros = self.span
        return (30 * months + days) * DAY + micros

    @property
    def sort_key(self):
        tag = len(TAGS) if self.tag is None else TAGS.index(self.tag)
        return tag, self.ticks is None, self.ticks, self.id


def predecessor(request, rules):
    """Linear scan by tag. Break equal-duration ties with the smallest id."""
    if request.ticks is None:
        return None
    eligible = (
        r
        for r in rules
        if r.tag == request.tag and r.ticks is not None and r.ticks <= request.ticks
    )
    return max(eligible, key=lambda r: (r.ticks, -r.id), default=None)


def fixture():
    spans = [
        (1, 0, 0),
        (0, 40, 0),
        (0, 30, 0),
        (0, 0, 0),
        (-1, 30, -1),
        (0, 0, -1),
        (12, 0, 0),
        (0, 364, 0),
        (4_000_000, 0, 1),
        (4_000_000, 0, 0),
        (1, -1, 0),
        (0, 29, 0),
        (0, 0, DAY + 5),
        (0, 1, 5),
        (0, -1, -91_927_000_037),
    ]
    rules, requests = [], []
    for i, tag in enumerate(TAGS):
        for j, (m, d, us) in enumerate(spans):
            rules.append(Row(i * 100 + j, tag, (m, d, us)))
            for delta in (-1, 0, 1):
                requests.append(Row(len(requests), tag, (m, d, us + delta)))
        rules.append(Row(i * 100 + 99, tag, None))
        requests.append(Row(len(requests), tag, None))
        for days in (35, 362):
            requests.append(Row(len(requests), tag, (0, days, 0)))
    rules.append(Row(200, None, None))
    requests.append(Row(len(requests), None, None))
    return rules, requests


def connect():
    con = duckdb.connect(
        ":memory:", config={"enable_external_access": "false", "threads": 1}
    )
    con.execute((HERE / "keys.sql").read_text())
    return con


def load_rows(con, table, rows):
    if table not in ("rules", "probes"):
        raise ValueError("unexpected table name")
    con.execute(f"CREATE TEMP TABLE {table}(id INTEGER PRIMARY KEY, v {TYPE})")
    values = []
    for r in rows:
        if r.tag not in TAGS and (r.tag is not None or r.span is not None):
            raise ValueError("unknown or missing tag")
        parts = (None, None, None) if r.span is None else r.span
        values.append((r.id, r.tag, *parts))
    if values:
        con.executemany(
            f"""
            INSERT INTO {table}
            SELECT id, CASE kind
                WHEN 'standard' THEN union_value(standard := x)::{TYPE}
                WHEN 'express' THEN union_value(express := x)::{TYPE}
            END
            FROM (SELECT ? AS id, ? AS kind,
                      to_months(?::INTEGER) + to_days(?::INTEGER)
                      + to_microseconds(?::BIGINT) AS x)
            """,
            values,
        )


def verify_panel(con, rules, requests):
    load_rows(con, "rules", rules)
    load_rows(con, "probes", requests)
    originals = {}
    for table, source in (("rules", rules), ("probes", requests)):
        expected = {
            r.id: (
                r.tag,
                TAGS.index(r.tag) if r.tag is not None else None,
                r.ticks,
                r.tag is None,
            )
            for r in source
        }
        actual = {}
        for row_id, tag, kind, ticks, missing, display in con.execute(f"""
            WITH keyed AS MATERIALIZED (SELECT id, v, span_key(v) AS k FROM {table})
            SELECT id, union_tag(v)::VARCHAR, k.kind, k.ticks, k IS NULL, v::VARCHAR FROM keyed
        """).fetchall():
            actual[row_id] = (tag, kind, ticks, missing)
            if table == "rules":
                originals[row_id] = (tag, display)
        if actual != expected:
            raise AssertionError(f"key mismatch in {table}")

    order = [r.id for r in sorted(rules, key=lambda r: r.sort_key)]
    layouts = {
        "union": "{}",
        "struct": "struct_pack(v := {})",
        "list": "[{}]",
        "array": "array_value({})",
    }
    positions = {}
    for name, template in layouts.items():
        counts = {}
        for label, expr in (("native", "v"), ("key", "span_key(v)")):
            sql = (
                f"SELECT id FROM rules ORDER BY {template.format(expr)} NULLS LAST, id"
            )
            got = [r[0] for r in con.execute(sql).fetchall()]
            counts[label] = sum(a != b for a, b in zip(order, got, strict=True))
        if counts["key"]:
            raise AssertionError(f"{name} order disagrees with Python")
        positions[name] = counts

    expected_matches = {}
    for p in requests:
        hit = predecessor(p, rules)
        expected_matches[p.id] = (
            (None, None, None) if hit is None else (hit.id, *originals[hit.id])
        )
    got = con.execute("""
        SELECT id, match_id, union_tag(matched)::VARCHAR, matched::VARCHAR
        FROM predecessors('probes', 'rules')
    """).fetchall()
    if (
        len(got) != len(requests)
        or {i: (j, t, v) for i, j, t, v in got} != expected_matches
    ):
        raise AssertionError(
            "predecessor, tag, original payload or cardinality changed"
        )
    return {
        "rules": len(rules),
        "requests": len(requests),
        "keys_checked": len(rules) + len(requests),
        "misplaced_ids": positions,
        "matches": sum(r[1] is not None for r in got),
        "no_match": sum(r[1] is None for r in got),
        "lookup_mismatches": 0,
        "baselines": compare_baselines(con, requests, expected_matches),
    }


def compare_baselines(con, requests, expected):
    # Hold the tag partition and tie winner constant. Change only the ASOF
    # inequality or the treatment of null probes in these two controls.
    prepare = """
        WITH prepared AS MATERIALIZED (SELECT id, v, span_key(v) k FROM rules),
        candidates AS MATERIALIZED (
            SELECT * FROM prepared WHERE k.ticks IS NOT NULL
            QUALIFY row_number() OVER (PARTITION BY k.kind, k.ticks ORDER BY id) = 1
        ), leftrows AS MATERIALIZED (SELECT id, v, span_key(v) k FROM probes)
    """
    native = con.execute(
        prepare
        + """
        SELECT p.id, r.id FROM (SELECT * FROM leftrows WHERE k.ticks IS NOT NULL) p
        ASOF LEFT JOIN candidates r ON p.k.kind = r.k.kind AND p.v >= r.v
    """
    ).fetchall()
    unguarded = con.execute(
        prepare
        + """
        SELECT p.id, r.id FROM leftrows p ASOF LEFT JOIN candidates r
        ON p.k.kind = r.k.kind AND p.k.ticks >= r.k.ticks
    """
    ).fetchall()
    valid = {r.id for r in requests if r.ticks is not None}
    for rows, ids in ((native, valid), (unguarded, set(expected))):
        if len(rows) != len(ids) or {i for i, _ in rows} != ids:
            raise AssertionError("control lost or duplicated a probe")
    return {
        "non_null_requests": len(valid),
        "native_mismatches": sum(j != expected[i][0] for i, j in native),
        "unguarded_null_hits": sorted(
            i for i, j in unguarded if i not in valid and j is not None
        ),
    }


def run():
    with connect() as con:
        version, revision, _ = con.execute("PRAGMA version").fetchone()
        demo = con.execute((HERE / "demo.sql").read_text()).fetchone()
        if demo != (None, 30, 10, "standard", "1 month"):
            raise AssertionError(f"35-day baseline or correction changed: {demo!r}")
        controls = con.execute("""
            SELECT INTERVAL '1 month' < INTERVAL '40 days',
                   union_value(x := INTERVAL '1 month') < union_value(x := INTERVAL '40 days'),
                   INTERVAL '12 months' = INTERVAL '360 days',
                   epoch(INTERVAL '12 months') / 86400,
                   INTERVAL '1 month -1 day' = INTERVAL '29 days',
                   union_value(x := NULL::INTERVAL) = union_value(x := NULL::INTERVAL)
        """).fetchone()
        if controls[:4] != (True, True, True, 365.25):
            raise AssertionError("scalar control or EPOCH counterexample changed")
        panel = verify_panel(con, *fixture())
        if any(not counts["native"] for counts in panel["misplaced_ids"].values()):
            raise AssertionError("expected native order failure on these releases")
        pair = con.execute("""
            SELECT list(id ORDER BY v.standard) AS scalar,
                   list(id ORDER BY struct_pack(x := v.standard)) AS wrapped_scalar,
                   list(id ORDER BY v) AS tagged,
                   min(v)::VARCHAR AS native_min, max(v)::VARCHAR AS native_max,
                   first(v ORDER BY span_key(v), id)::VARCHAR AS keyed_min,
                   first(v ORDER BY span_key(v) DESC, id)::VARCHAR AS keyed_max
            FROM rules WHERE id IN (0, 1)
        """)
        pair_results = dict(
            zip([d[0] for d in pair.description], pair.fetchone(), strict=True)
        )
        if (pair_results["keyed_min"], pair_results["keyed_max"]) != (
            "1 month",
            "40 days",
        ):
            raise AssertionError("ordered extrema did not preserve the chosen values")
        return {
            "duckdb": version,
            "revision": revision,
            "pair_0_month_1_forty_days": pair_results,
            "demo": dict(
                zip(
                    (
                        "native_id",
                        "lost_tag_id",
                        "corrected_id",
                        "tag",
                        "original_value",
                    ),
                    demo,
                    strict=True,
                )
            ),
            "controls": dict(
                zip(
                    (
                        "scalar_lt",
                        "union_lt",
                        "year_equals_360_days",
                        "epoch_year_days",
                        "mixed_sign_equality",
                        "tagged_null_equality",
                    ),
                    controls,
                    strict=True,
                )
            ),
            "panel": panel,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = run()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        demo, panel = report["demo"], report["panel"]
        print(f"DuckDB {report['duckdb']}   35 days, standard")
        print(f"Native missed   Stripped tag chose express #{demo['lost_tag_id']}")
        print(
            f"Corrected #{demo['corrected_id']}   {demo['tag']}   {demo['original_value']}"
        )
        print(
            f"{panel['requests']} lookups matched the oracle, including {panel['no_match']} with no predecessor."
        )
        controls = panel["baselines"]
        print(
            f"Native ASOF missed or misselected {controls['native_mismatches']} of {controls['non_null_requests']} non-null lookups."
        )
        print("Misplaced row IDs per layout (native, corrected)")
        for shape, counts in panel["misplaced_ids"].items():
            print(f"  {shape:8} {counts['native']:2}  {counts['key']:2}")
