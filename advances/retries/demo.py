"""Compare two public histories with deliberately generated examples."""

from dataclasses import replace
from pathlib import Path

from retry_audit import GENERATOR, MISSING, Job, audit, load


def synthetic_job(key, parent=None, runtime_ms=None):
    proof = {
        "check_id": key,
        "generator_sha256": GENERATOR,
        "input_sha256": "a" * 64,
        "inventory_sha256": "a" * 64,
        "qr_present": False,
        "child_exit": 1,
        "stdout": MISSING + "\n",
        "stderr": "",
        "output_created": False,
        "execution_context_sha256": "b" * 64,
        "wrapper_exit": 1,
        "only_failure_before_drc": True,
    }
    return Job(
        key,
        "retry" if parent else "admin_rerun",
        "error",
        "missing_qr",
        parent_check_id=parent,
        cob=True,
        runtime_ms=runtime_ms,
        proof=proof,
    )


def synthetic_jobs():
    return [
        synthetic_job(1),
        synthetic_job(2, 1, 90000),
        synthetic_job(3, 1, 30000),
        Job(4, "retry", "cancelled", "none", parent_check_id=1),
        Job(5, "initial", "error", "transport_timeout"),
        Job(6, "retry", "finished", "none", parent_check_id=5, runtime_ms=70000),
        replace(synthetic_job(7), proof=None),
    ]


def main():
    here = Path(__file__).resolve().parent
    print("Public observations, one environment at a time")
    for issue in (460, 292):
        report = audit(load(here / f"issue{issue}.json"))
        counts = report["observed"]
        assessment = {
            "layout_report_only": "Missing QR reported. Independent proof unavailable.",
            "tool_failure": "Repeated checker failure. Investigate infrastructure.",
        }[report["histories"][0]["root_assessment"]]
        print(
            f"#{issue}  Queued {counts['queued_retries']}, "
            f"repeated errors {counts['same_reason_retry_errors']}, "
            f"cancelled {counts['cancelled_retries']}. {assessment}"
        )
    print("Avoided minutes unknown for both reports.")
    hypothetical = audit(synthetic_jobs())
    estimate = hypothetical["counterfactual"]["estimated_container_minutes_avoided"]
    print(f"Synthetic only  90 s + 30 s yields {estimate} estimated container minutes.")
    print("The timeout followed by recovery adds nothing. No savings have been measured.")


if __name__ == "__main__":
    main()
