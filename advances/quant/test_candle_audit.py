import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from candle_audit import Candle, Choice, Finding, audit_choices, summarize_findings

ROOT = Path(__file__).resolve().parent


class CandleAuditTests(unittest.TestCase):
    def test_three_minute_choices_against_five_minute_closes(self):
        minute = 60_000_000_000
        candles = [
            Candle(str(i), i * minute, (i + 5) * minute, str(i)) for i in (-5, 0, 5, 10)
        ]
        choices = [
            Choice(str(i), i * minute, "5" if i < 15 else "10")
            for i in (3, 6, 9, 12, 15)
        ]
        rows = audit_choices(candles, choices)
        self.assertEqual([r.expected_id for r in rows], ["-5", "0", "0", "5", "10"])
        self.assertEqual(
            [r.early_ns for r in rows], [7 * minute, 4 * minute, minute, 0, 0]
        )
        self.assertEqual(summarize_findings(rows)["values_changed"], 3)

    def test_client_receipt_delays_close_down_to_the_nanosecond(self):
        t = 2**63 - 1
        candles = [
            Candle("new", t - 8, t - 4, "1.02", t),
            Candle("old", t - 12, t - 8, "1.00"),
        ]
        choices = [Choice("at", t, "new"), Choice("before", t - 1, "new")]
        self.assertEqual(
            audit_choices(candles, choices),
            [
                Finding("at", t, "new", "new", 0, False),
                Finding("before", t - 1, "new", "old", 1, True),
            ],
        )

    def test_early_receipt_cannot_expose_unfinished_close(self):
        rows = audit_choices(
            [Candle("only", 0, 10, "10", 1)],
            [Choice("before", 9, "only"), Choice("at", 10, "only")],
        )
        self.assertEqual(rows[0], Finding("before", 9, "only", None, 1, False))
        self.assertEqual(rows[1], Finding("at", 10, "only", "only", 0, False))

    def test_receipt_coverage_counts_each_source_version_once(self):
        candles = [
            Candle("past", -5, 0, "v", receipt_ns=0),
            Candle("assumed", 0, 5, "v"),
            Candle("unused", 5, 10, "v", receipt_ns=12),
        ]
        choices = [Choice("first", 0, "past"), Choice("again", 1, "past")]
        report = summarize_findings(audit_choices(candles, choices), candles=candles)
        self.assertEqual(report["assumed_close_rows"], 1)
        self.assertEqual(report["observed_receipt_rows"], 2)
        self.assertEqual(report["decisions"], 2)

    def test_stale_missing_and_early_rows_are_distinct_even_when_prices_match(self):
        candles = [Candle("one", 0, 5, "v"), Candle("two", 5, 10, "v")]
        choices = [
            Choice("empty", 4, None),
            Choice("stale", 10, "one"),
            Choice("early", 9, "two"),
            Choice("missing", 11, None),
            Choice("earliest", -1, "two"),
        ]
        report = summarize_findings(audit_choices(candles, choices))
        self.assertEqual(
            report,
            {
                "decisions": 5,
                "future_reads": 2,
                "stale_selections": 1,
                "missing_selections": 1,
                "wrong_selections": 4,
                "values_changed": 0,
                "max_early_ns": 11,
                "first_future_read": {"query_position": 3, "early_ns": 1},
            },
        )

    def test_revision_at_receipt_and_older_revision_cannot_replace_newer_event(self):
        candles = [
            Candle("revision", 0, 5, "v2", 9),
            Candle("late", 0, 5, "v3", 12),
            Candle("original", 0, 5, "v1"),
            Candle("next", 5, 10, "v4"),
        ]
        requests = [Choice(str(i), i, None) for i in (12, 9, 8)]
        findings = audit_choices(candles, requests)
        self.assertEqual(
            [f.expected_id for f in findings], ["next", "revision", "original"]
        )

    def test_ambiguous_versions_duplicate_keys_and_unknown_selection_fail_closed(self):
        one = Candle("private", 0, 5, "v")
        q = Choice("private", 5, "private")
        for candles, choices in (
            ([one, Candle("tie", 0, 5, "v", 5)], [q]),
            ([one, one], [q]),
            ([one], [q, q]),
            ([], [q]),
        ):
            with self.subTest(candles=candles), self.assertRaises(ValueError) as error:
                audit_choices(candles, choices)
            self.assertNotIn("private", str(error.exception))
        self.assertEqual(audit_choices([], [Choice("q", 5, None)])[0].expected_id, None)

    def test_bad_clocks_and_malformed_keys(self):
        for args in (
            ("", 0, 1, "v"),
            ("r ", 0, 1, "v"),
            ("r", 1, 1, "v"),
            ("r", 2, 1, "v"),
            ("r", False, 1, "v"),
            ("r", 0, 1.0, "v"),
            ("r", 0, 1, "v", 2**63),
            ("r", 0, 1, "v", 0.5),
            ("r", 0, 1, " "),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                Candle(*args)
        for choice in (("", 1, "r"), ("q", True, "r"), ("q", 1, " r"), ("q", 1, "")):
            with self.subTest(args=choice), self.assertRaises(ValueError):
                Choice(*choice)


class CandleCliTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(dir=ROOT)
        self.addCleanup(scratch.cleanup)
        self.source = Path(scratch.name) / "private-candles.csv"
        self.queries = Path(scratch.name) / "private-queries.csv"
        self.source.write_text(
            "source_id,open_ns,close_ns,value\nprivate,0,5,private-value\n"
        )
        self.queries.write_text("query_id,cutoff_ns,selected_id\nprivate-q,5,private\n")

    def run_cli(self, *args):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(ROOT / "candle_audit.py"),
                self.source,
                self.queries,
                *args,
            ],
            cwd=self.source.parent,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.stderr, "")
        self.assertNotIn("private", result.stdout)
        self.assertNotIn(str(self.source.parent), result.stdout)
        return result.returncode, json.loads(result.stdout)

    def test_cli_covers_close_and_actual_receipt_without_exposing_identifiers(self):
        status, report = self.run_cli()
        self.assertEqual(status, 0)
        self.assertIsNone(report["first_future_read"])
        self.assertEqual(report["assumed_close_rows"], 1)
        self.assertEqual(report["observed_receipt_rows"], 0)
        self.source.write_text(
            "open_ns,source_id,close_ns,receipt_ns,value\n0,private,5,6,private-value\n"
        )
        status, report = self.run_cli()
        self.assertEqual(status, 1)
        self.assertEqual(report["assumed_close_rows"], 0)
        self.assertEqual(report["observed_receipt_rows"], 1)
        self.assertEqual(
            report["first_future_read"], {"query_position": 1, "early_ns": 1}
        )
        self.queries.write_text("query_id,cutoff_ns,selected_id\nprivate-q,6,\n")
        status, report = self.run_cli()
        self.assertEqual(status, 1)
        self.assertEqual(report["missing_selections"], 1)

    def test_explicit_receipt_column_requires_a_timestamp_in_every_row(self):
        for missing in ("", " "):
            self.source.write_text(
                "source_id,open_ns,close_ns,value,receipt_ns\n"
                "private,0,5,private-value,5\n"
                f"unused,5,10,private-value,{missing}\n"
            )
            with self.subTest(missing=missing):
                self.assertEqual(self.run_cli(), (2, {"error": "invalid_input"}))

    def test_cli_rejects_bad_inputs_without_echoing_them(self):
        expected = (2, {"error": "invalid_input"})
        self.assertEqual(self.run_cli("--private-flag"), expected)
        for query in (
            "query_id,cutoff_ns,selected_id\n",
            "query_id,cutoff_ns,selected_id\nprivate-q,private-time,private\n",
            "query_id,cutoff_ns,selected_id\nprivate-q,5,private-unknown\n",
            "query_id,cutoff_ns,cutoff_ns\nprivate-q,5,5\n",
            "query_id,cutoff_ns,selected_id\nprivate-q,5,private,extra\n",
        ):
            self.queries.write_text(query)
            self.assertEqual(self.run_cli(), expected)
        self.source.unlink()
        self.assertEqual(self.run_cli(), expected)
