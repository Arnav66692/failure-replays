"""Review a redacted precheck export offline. This module never touches a queue."""

import argparse
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

# GenerateID 1.7.4 checks the eight-character ID before it looks for this cell.
QR = "gf180mcu_ws_ip__qrcode_id"
MISSING = f"Error: Couldn't find ID cell: '{QR}'."
GENERATOR = "ba96091b6bff11cb40713765689465d6f8fc4d49e982cae71572c90abaaf8ff0"
DIGEST = re.compile("[a-f0-9]{64}")
REASONS = {"missing_qr", "deck_failure", "transport_timeout", "unknown", "none"}
TRIGGERS = {"initial", "admin_rerun", "retry", "drc_update", "cob_change", "duplicated", "unknown"}


@dataclass(frozen=True)
class Job:
    id: int
    trigger_reason: str
    status: str
    reason: str
    parent_check_id: int | None = None
    cob: bool | None = None
    runtime_ms: int | None = None
    proof: dict | None = None

    def __post_init__(self):
        if type(self.id) is not int or self.id <= 0:
            raise ValueError("Expected a positive check ID")
        if self.parent_check_id is not None and (
            type(self.parent_check_id) is not int
            or self.parent_check_id <= 0
            or self.parent_check_id == self.id
        ):
            raise ValueError("Expected a distinct positive parent ID")
        if self.trigger_reason not in TRIGGERS or self.reason not in REASONS:
            raise ValueError("Unknown trigger or reason. Use 'unknown' for missing evidence.")
        if self.status not in {"error", "cancelled", "finished", "pending", "running", "unknown"}:
            raise ValueError("Invalid status")
        if self.cob is not None and type(self.cob) is not bool:
            raise ValueError("Expected a boolean CoB flag")
        if self.runtime_ms is not None and (
            type(self.runtime_ms) is not int or self.runtime_ms <= 0
        ):
            raise ValueError("Expected positive observed container milliseconds or null")
        if self.proof is not None and not isinstance(self.proof, dict):
            raise ValueError("Expected a stage proof object or null")


def valid_hash(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def stage_confirms_missing(proof):
    """Require an isolated child result AND a second reader on the same input bytes."""
    if not proof:
        return False
    return (
        proof.get("generator_sha256") == GENERATOR
        and valid_hash(proof.get("input_sha256"))
        and proof["input_sha256"] == proof.get("inventory_sha256")
        and proof.get("qr_present") is False
        and type(proof.get("child_exit")) is int
        and proof["child_exit"] == 1
        and proof.get("stdout") == MISSING + "\n"
        and proof.get("stderr") == ""
        and proof.get("output_created") is False
    )


def classify(job):
    """One decision per attempt. No future outcomes or repeat counts enter this function."""
    if job.status != "error":
        return "no_error_decision"
    if job.reason == "deck_failure":
        return "tool_failure"
    if job.reason == "transport_timeout":
        return "possible_transient"
    if job.reason != "missing_qr" or job.cob is not True:
        return "insufficient"
    proof = job.proof or {}
    required = {
        "check_id",
        "generator_sha256",
        "input_sha256",
        "inventory_sha256",
        "qr_present",
        "child_exit",
        "stdout",
        "stderr",
        "output_created",
        "execution_context_sha256",
        "wrapper_exit",
        "only_failure_before_drc",
    }
    if (
        set(proof) == required
        and type(proof["check_id"]) is int
        and proof["check_id"] == job.id
        and stage_confirms_missing(proof)
        and valid_hash(proof.get("execution_context_sha256"))
        and type(proof.get("wrapper_exit")) is int
        and proof["wrapper_exit"] == 1
        and proof.get("only_failure_before_drc") is True
    ):
        return "design_candidate"
    return "layout_report_only"


def linked_retries(jobs):
    """Parent links also exist for DRC updates and option changes. Never count those as retries."""
    indexed = {job.id: job for job in jobs}
    if len(indexed) != len(jobs):
        raise ValueError("Duplicate check ID. Use one environment per audit.")
    # A contradictory non-retry ancestor can invalidate the whole sibling group.
    # Stop at external parents, which are permitted for non-retry rows.
    verified = set()
    for job in jobs:
        cursor = job.id
        visiting = set()
        while cursor in indexed and cursor not in verified:
            if cursor in visiting:
                raise ValueError("Cycle in check ancestry")
            visiting.add(cursor)
            cursor = indexed[cursor].parent_check_id
        verified.update(visiting)

    groups = defaultdict(list)
    for job in jobs:
        if job.trigger_reason != "retry":
            continue
        parent = indexed.get(job.parent_check_id)
        if not parent or parent.trigger_reason == "retry" or parent.status != "error":
            raise ValueError("Retry needs its original failed check in this export")
        groups[parent.id].append(job)
        if len(groups[parent.id]) > 3:
            raise ValueError("More than three siblings. Investigate this history separately.")
    for key in sorted(groups):
        yield indexed[key], sorted(groups[key], key=lambda j: j.id)


def same_execution(root, child):
    if classify(root) != "design_candidate" or classify(child) != "design_candidate":
        return False
    return all(
        root.proof[k] == child.proof[k] for k in ("input_sha256", "execution_context_sha256")
    )


def audit(jobs):
    labels = Counter(classify(job) for job in jobs)
    histories = []
    matched = []
    queued = cancelled = 0
    for root, children in linked_retries(jobs):
        repeats = [
            j
            for j in children
            if j.status == "error"
            and j.reason == root.reason
            and root.reason not in {"unknown", "none"}
        ]
        stopped = [j for j in children if j.status == "cancelled"]
        queued += len(children)
        cancelled += len(stopped)
        # A recovered, changed or unresolved retry defeats the retrospective estimate.
        # A cancellation proves neither a repeated failure nor an absence of runtime.
        completed = [j for j in children if j.status != "cancelled"]
        eligible = completed if all(same_execution(root, j) for j in completed) else []
        matched.extend(eligible)
        histories.append(
            {
                "root": root.id,
                "root_assessment": classify(root),
                "queued": [j.id for j in children],
                "same_reason_errors": [j.id for j in repeats],
                "cancelled": [j.id for j in stopped],
                "matched_for_estimate": [j.id for j in eligible],
            }
        )
    timed = [j for j in matched if j.runtime_ms is not None]
    elapsed = sum(j.runtime_ms for j in timed)
    estimate = None
    if matched and len(timed) == len(matched):
        estimate = format((Decimal(elapsed) / Decimal(60000)).normalize(), "f")
    return {
        "observed": {
            "checks": len(jobs),
            "queued_retries": queued,
            "same_reason_retry_errors": sum(len(h["same_reason_errors"]) for h in histories),
            "cancelled_retries": cancelled,
            "classes": dict(sorted(labels.items())),
        },
        "histories": histories,
        "counterfactual": {
            "matched_retries": len(matched),
            "with_duration": len(timed),
            "observed_matched_runtime_ms": elapsed if timed else None,
            "estimated_container_minutes_avoided": estimate,
            "measured_savings_minutes": None,
        },
    }


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return result


def load(path):
    raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    if not isinstance(raw, list) or not all(isinstance(row, dict) for row in raw):
        raise ValueError("Expected a JSON array of jobs")
    return [Job(**row) for row in raw]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, nargs="+", help="one JSON array per environment")
    args = parser.parse_args()
    try:
        reports = [audit(load(path)) for path in args.file]
    except (OSError, ValueError, TypeError) as error:
        parser.error(str(error))
    for report in reports:
        print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
