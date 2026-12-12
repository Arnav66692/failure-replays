import json
import subprocess
import sys
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from demo import synthetic_job, synthetic_jobs
from retry_audit import Job, audit, classify, load
from stage_replay import PRIOR_PATCH, checked_class, require_digest
from verify_public import check_receipt

HERE = Path(__file__).resolve().parent


def altered(job, **keys):
    return replace(job, proof={**job.proof, **keys})


class Public(unittest.TestCase):
    def test_source_drift_with_old_keywords_is_rejected(self):
        pinned = json.loads((HERE / "evidence" / "sources.json").read_text(encoding="utf-8"))
        for position, original in enumerate(pinned["sources"]):
            stale = {
                "html_url": original["source"],
                "body": "oom_kill 32.00 GiB changed conclusion",
            }
            with self.assertRaisesRegex(ValueError, "Public source changed"):
                check_receipt(stale, position)

    def test_unrelated_patch_rejected(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "irrelevant.patch"
            path.write_text("diff --git a/README b/README\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Unexpected prior patch"):
                require_digest(path, PRIOR_PATCH, "prior patch")

    def test_matrix_drift_rejected(self):
        with self.assertRaisesRegex(ValueError, "Parser matrix changed"):
            checked_class(lambda text, status: "design", "worker failure", "system")

    def test_production_history(self):
        result = audit(load(HERE / "issue460.json"))
        self.assertEqual(
            result["observed"],
            {
                "checks": 16,
                "queued_retries": 12,
                "cancelled_retries": 2,
                "same_reason_retry_errors": 10,
                "classes": {"layout_report_only": 14, "no_error_decision": 2},
            },
        )
        self.assertEqual([h["root"] for h in result["histories"]], [819, 821, 823, 826])
        self.assertEqual([len(h["same_reason_errors"]) for h in result["histories"]], [2, 2, 3, 3])
        self.assertIsNone(result["counterfactual"]["estimated_container_minutes_avoided"])

    def test_repeated_tool_failure_is_not_a_layout(self):
        result = audit(load(HERE / "issue292.json"))
        self.assertEqual(result["observed"]["classes"], {"tool_failure": 2})
        self.assertEqual(result["histories"][0]["same_reason_errors"], [413])
        self.assertEqual(result["counterfactual"]["matched_retries"], 0)

    def test_order_independence(self):
        rows = load(HERE / "issue460.json")
        self.assertEqual(audit(rows), audit(rows[::-1]))


class Decision(unittest.TestCase):
    def test_no_future_observations_needed(self):
        self.assertEqual(classify(synthetic_job(1)), "design_candidate")

    def test_every_proof_key_is_required(self):
        job = synthetic_job(1)
        for key in job.proof:
            with self.subTest(missing=key):
                partial = {k: v for k, v in job.proof.items() if k != key}
                self.assertEqual(classify(replace(job, proof=partial)), "layout_report_only")

    def test_conflicting_or_bad_evidence(self):
        job = synthetic_job(1)
        for change in (
            {"check_id": 2},
            {"inventory_sha256": "f" * 64},
            {"generator_sha256": "f" * 64},
            {"execution_context_sha256": "short"},
            {"input_sha256": None, "inventory_sha256": None},
            {"qr_present": True},
            {"stdout": job.proof["stdout"] + "ERROR: tool crashed"},
            {"stderr": "transport timeout"},
            {"wrapper_exit": 137},
            {"wrapper_exit": True},
            {"child_exit": 0},
            {"child_exit": True},
            {"only_failure_before_drc": False},
            {"output_created": True},
            {"unrecognized_extra": True},
        ):
            with self.subTest(change=change):
                self.assertNotEqual(classify(altered(job, **change)), "design_candidate")

    def test_disabled_or_unknown_cob(self):
        for flag in (False, None):
            self.assertEqual(classify(replace(synthetic_job(1), cob=flag)), "insufficient")

    def test_finished_cancelled_and_live(self):
        for status in ("running", "pending", "finished", "cancelled", "unknown"):
            self.assertEqual(
                classify(replace(synthetic_job(1), status=status)), "no_error_decision"
            )

    def test_possible_transient(self):
        timeout = Job(1, "initial", "error", "transport_timeout")
        self.assertEqual(classify(timeout), "possible_transient")


class Accounting(unittest.TestCase):
    def test_measured_and_estimated_are_separate(self):
        result = audit(synthetic_jobs())["counterfactual"]
        self.assertEqual(
            result,
            {
                "matched_retries": 2,
                "with_duration": 2,
                "observed_matched_runtime_ms": 120000,
                "estimated_container_minutes_avoided": "2",
                "measured_savings_minutes": None,
            },
        )

    def test_no_extrapolation(self):
        sample = [
            synthetic_job(1, runtime_ms=90000),
            synthetic_job(2, 1, 30000),
            synthetic_job(3, 1),
        ]
        counter = audit(sample)["counterfactual"]
        self.assertEqual(counter["observed_matched_runtime_ms"], 30000)
        self.assertIsNone(counter["estimated_container_minutes_avoided"])

    def test_changed_or_recovered_sibling_voids_estimate(self):
        sibling = synthetic_job(3, 1, 15000)
        for changed in (
            replace(sibling, status="finished"),
            replace(sibling, status="running"),
            replace(sibling, reason="transport_timeout"),
            replace(sibling, proof=None),
            altered(sibling, execution_context_sha256="c" * 64),
            altered(sibling, input_sha256="d" * 64, inventory_sha256="d" * 64),
        ):
            sample = [synthetic_job(1), synthetic_job(2, 1, 30000), changed]
            self.assertEqual(audit(sample)["counterfactual"]["matched_retries"], 0)

    def test_parent_links_alone_are_not_retries(self):
        for trigger in ("drc_update", "cob_change", "admin_rerun", "duplicated"):
            sample = [synthetic_job(1), replace(synthetic_job(2, 1, 60000), trigger_reason=trigger)]
            self.assertEqual(audit(sample)["observed"]["queued_retries"], 0)

    def test_cycle_even_with_nonretry_parent(self):
        root = replace(synthetic_job(1), parent_check_id=2)
        with self.assertRaisesRegex(ValueError, "Cycle"):
            audit([root, synthetic_job(2, 1, 60000)])
        with self.assertRaisesRegex(ValueError, "Cycle"):
            audit([root, replace(synthetic_job(2), parent_check_id=3), synthetic_job(3, 1, 1000)])

    def test_external_ancestor_allowed_for_nonretry(self):
        root = replace(synthetic_job(1), parent_check_id=98)
        self.assertEqual(
            audit([root, synthetic_job(2, 1, 60000)])["counterfactual"]["matched_retries"], 1
        )

    def test_missing_parent_duplicate_ids_nested_or_over_limit(self):
        root, retry = synthetic_job(1), synthetic_job(2, 1)
        for invalid in (
            [retry],
            [root, root],
            [root, retry, synthetic_job(3, 2)],
            [root] + [synthetic_job(i, 1) for i in range(2, 6)],
        ):
            with self.assertRaises(ValueError):
                audit(invalid)

    def test_cancelled_runtime_is_not_credit(self):
        cancelled = Job(2, "retry", "cancelled", "none", parent_check_id=1, runtime_ms=60000)
        self.assertIsNone(
            audit([synthetic_job(1), cancelled])["counterfactual"][
                "estimated_container_minutes_avoided"
            ]
        )

    def test_invalid_types(self):
        for changes in (
            {"id": True},
            {"id": 0},
            {"id": None},
            {"id": "1"},
            {"cob": "true"},
            {"parent_check_id": 1},
            {"runtime_ms": 0},
            {"runtime_ms": -1},
            {"runtime_ms": 1.5},
            {"runtime_ms": True},
        ):
            with self.assertRaises(ValueError):
                replace(synthetic_job(1), **changes)

    def test_cli_rejects_duplicate_keys_without_partial_output(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.json"
            path.write_text('[{"id":1,"id":2}]', encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-B", HERE / "retry_audit.py", HERE / "issue460.json", path],
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"Duplicate JSON key", proc.stderr)
            self.assertEqual(proc.stdout, b"")

    def test_cli_normalized_roundtrip(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs.json"
            path.write_text(json.dumps([asdict(row) for row in synthetic_jobs()]), encoding="utf-8")
            self.assertEqual(load(path), synthetic_jobs())


if __name__ == "__main__":
    unittest.main(verbosity=2)
