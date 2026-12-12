"""Check both the query workaround and failure controls in a fresh memory database."""

import json
import random
import unittest

from oracle import (
    DAY,
    HERE,
    TAGS,
    Row,
    connect,
    duckdb,
    fixture,
    load_rows,
    predecessor,
    run,
    verify_panel,
)


class NestedTest(unittest.TestCase):
    def test_saved_release_and_native_failure_controls(self):
        report = run()
        version = report["duckdb"]
        self.assertIn(version, ("v1.5.6", "v2.0.1"))
        self.assertEqual(report, json.loads((HERE / f"{version}.json").read_text()))
        self.assertEqual(report["demo"]["corrected_id"], 10)
        panel = report["panel"]
        self.assertEqual((panel["matches"], panel["no_match"]), (92, 5))
        self.assertEqual(panel["baselines"]["native_mismatches"], 36)
        self.assertEqual(
            panel["baselines"]["unguarded_null_hits"],
            [45, 93] if version == "v1.5.6" else [],
        )
        for layout in panel["misplaced_ids"].values():
            self.assertEqual(layout, {"native": 18, "key": 0})

    def test_insertion_order_does_not_break_ties(self):
        rules, requests = fixture()
        rng = random.Random(30194)
        rng.shuffle(rules)
        rng.shuffle(requests)
        with connect() as con:
            self.assertEqual(verify_panel(con, rules, requests)["matches"], 92)

    def test_smallest_id_keeps_original_duration(self):
        rules = [Row(20, "standard", (0, 30, 0)), Row(10, "standard", (1, 0, 0))]
        probe = Row(1, "standard", (0, 30, 0))
        self.assertEqual(predecessor(probe, rules).id, 10)
        with connect() as con:
            verify_panel(con, rules, [probe])
            result = con.execute(
                "SELECT match_id, matched::VARCHAR FROM predecessors('probes','rules')"
            ).fetchone()
            self.assertEqual(result, (10, "1 month"))

    def test_cross_tag_cannot_supply_missing_predecessor(self):
        with connect() as con:
            result = verify_panel(
                con, [Row(1, "standard", (0, 20, 0))], [Row(2, "express", (0, 25, 0))]
            )
            self.assertEqual(result["no_match"], 1)

    def test_null_tags_are_distinct_but_never_eligible(self):
        rows = [Row(1, "express", None), Row(2, None, None), Row(3, "standard", None)]
        with connect() as con:
            self.assertEqual(verify_panel(con, rows, rows)["no_match"], 3)
            order = con.execute(
                "SELECT id FROM rules ORDER BY span_key(v) NULLS LAST"
            ).fetchall()
            self.assertEqual(order, [(3,), (1,), (2,)])

    def test_constant_outer_and_tagged_nulls_bind(self):
        with connect() as con:
            result = con.execute("""
                SELECT span_key(NULL::UNION(standard INTERVAL, express INTERVAL)),
                    span_key(union_value(standard := NULL::INTERVAL)::UNION(standard INTERVAL, express INTERVAL)),
                    span_key(union_value(express := NULL::INTERVAL)::UNION(standard INTERVAL, express INTERVAL))
            """).fetchone()
        self.assertEqual(
            result, (None, {"kind": 0, "ticks": None}, {"kind": 1, "ticks": None})
        )

    def test_empty_right_side_preserves_requests(self):
        with connect() as con:
            self.assertEqual(
                verify_panel(
                    con, [], [Row(1, "express", (0, 1, 0)), Row(2, None, None)]
                )["no_match"],
                2,
            )

    def test_schema_with_reversed_tags_is_rejected(self):
        with (
            connect() as con,
            self.assertRaisesRegex(duckdb.InvalidInputException, "expected UNION"),
        ):
            con.execute(
                "SELECT span_key(union_value(standard := INTERVAL '1 day')::UNION(express INTERVAL, standard INTERVAL))"
            )

    def test_duplicate_ids_rejected_by_fixture_contract(self):
        with connect() as con, self.assertRaises(duckdb.ConstraintException):
            load_rows(
                con,
                "rules",
                [Row(1, "standard", (1, 0, 0)), Row(1, "express", (0, 2, 0))],
            )

    def test_unknown_tag_rejected(self):
        with connect() as con, self.assertRaisesRegex(ValueError, "tag"):
            load_rows(con, "rules", [Row(1, "other", (0, 1, 0))])

    def check_extremes(self, components):
        rows = [Row(i, "standard", span) for i, span in enumerate(components)]
        with connect() as con:
            self.assertEqual(verify_panel(con, rows, rows)["matches"], len(rows))

    def test_signed_month_boundaries(self):
        self.check_extremes([(-(2**31), 0, 0), (2**31 - 1, 0, 0)])

    def test_signed_day_boundaries(self):
        self.check_extremes([(0, -(2**31), 0), (0, 2**31 - 1, 0)])

    def test_signed_microsecond_and_combined_boundaries(self):
        low, high = -(2**31), 2**31 - 1
        self.check_extremes(
            [
                (0, 0, -(2**63)),
                (0, 0, 2**63 - 1),
                (low, low, -(2**63)),
                (high, high, 2**63 - 1),
            ]
        )

    def test_microseconds_beyond_int64_remain_distinct(self):
        lower = Row(2, "standard", (4_000_000, 0, 0))
        higher = Row(1, "standard", (4_000_000, 0, 1))
        self.assertGreater(lower.ticks, 2**63)
        self.assertEqual(higher.ticks - lower.ticks, 1)
        self.check_extremes([higher.span, lower.span])

    def test_epoch_and_calendar_counterexamples(self):
        with connect() as con:
            actual = con.execute("""
                SELECT span_us(INTERVAL '1 year'), epoch(INTERVAL '1 year') / 86400,
                    DATE '2020-01-01' + INTERVAL '1 month' = DATE '2020-01-01' + INTERVAL '30 days'
            """).fetchone()
        self.assertEqual(actual, (360 * DAY, 365.25, False))

    def test_random_signed_components(self):
        rng = random.Random(30194)

        def row(i):
            return Row(
                i,
                rng.choice(TAGS),
                (
                    rng.randrange(-26, 27),
                    rng.randrange(-50, 51),
                    rng.randrange(-3 * DAY, 3 * DAY),
                ),
            )

        with connect() as con:
            result = verify_panel(
                con, [row(i) for i in range(47)], [row(i) for i in range(101)]
            )
            self.assertEqual(result["keys_checked"], 148)
