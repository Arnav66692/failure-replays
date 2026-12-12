"""Optional read-only check of public transcriptions. No accounts, logs or user metadata saved."""

import hashlib
import json
import re
from pathlib import Path
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
API = "https://api.github.com/repos/wafer-space/platform.wafer.space/issues/"


def verify(condition, message):
    if not condition:
        raise ValueError(message)


def check_receipt(record, position):
    pinned = json.loads((HERE / "evidence" / "sources.json").read_text(encoding="utf-8"))
    expected_record = pinned["sources"][position]
    if (
        record["html_url"] != expected_record["source"]
        or hashlib.sha256(record["body"].encode()).hexdigest() != expected_record["body_sha256"]
    ):
        raise ValueError(
            f"Public source changed. Recheck the diagnosis at {expected_record['source']}"
        )


def fetch(path, sources):
    with urlopen(API + path, timeout=20) as response:
        record = json.load(response)
    check_receipt(record, len(sources))
    body = record["body"]
    sources.append(
        {
            "source": record["html_url"],
            "updated_at": record["updated_at"],
            "body_sha256": hashlib.sha256(body.encode()).hexdigest(),
        }
    )
    return body


def expected(issue):
    return json.loads((HERE / f"issue{issue}.json").read_text(encoding="utf-8"))


def check_460(body):
    verify(
        "Chip-on-Board enabled" in body
        and "gf180mcu_ws_ip__qrcode_id" in body
        and "identical" in body,
        "Recheck the scope and diagnosis for issue 460",
    )
    rows = []
    for line in body.splitlines():
        match = re.fullmatch(r"\| [^|]+ \| (\d+) → `error` \| (.+) \|", line)
        if not match:
            continue
        root = int(match[1])
        rows.append(
            {
                "id": root,
                "trigger_reason": "admin_rerun",
                "status": "error",
                "cob": True,
                "reason": "missing_qr",
            }
        )
        for retry in match[2].split(", "):
            check = re.fullmatch(r"(\d+) `(error|cancelled)`", retry)
            verify(check is not None, "Unexpected retry entry")
            detail = (
                {"reason": "missing_qr", "cob": True} if check[2] == "error" else {"reason": "none"}
            )
            rows.append(
                {
                    "id": int(check[1]),
                    "trigger_reason": "retry",
                    "status": check[2],
                    "parent_check_id": root,
                    **detail,
                }
            )
    verify(rows == expected(460), "Issue 460 transcription changed")
    return len(rows)


def check_292(body, repeat, correction, sweep):
    ids = [int(x) for x in re.findall(r"\*\*(?:retry )?#(\d+)\*\*", body)]
    verify(ids[-2:] == [411, 413] and "--cob" in body, "Check 411/413 identity")
    decks = re.findall(r"#(\d+)\*\* failed decks: `([^`]+)`", repeat)
    verify([x[0] for x in decks] == ["411", "413"], "Check repeated deck failures")
    first, second = [set(x[1].split(", ")) for x in decks]
    verify(first == second and len(first) == 8, "Different failure sets")
    verify(
        "oom_kill" in correction
        and "32.00 GiB" in correction
        and "38.7 GiB" in sweep
        and "pass (0 viol)" in sweep,
        "Review OOM follow-up",
    )
    rows = [
        {
            "id": 411,
            "trigger_reason": "unknown",
            "status": "error",
            "reason": "deck_failure",
            "cob": True,
        },
        {
            "id": 413,
            "trigger_reason": "retry",
            "parent_check_id": 411,
            "status": "error",
            "reason": "deck_failure",
            "cob": True,
        },
    ]
    verify(rows == expected(292), "Issue 292 transcription changed")
    return len(rows)


def main():
    sources = []
    count460 = check_460(fetch("460", sources))
    count292 = check_292(
        fetch("292", sources),
        fetch("comments/4904180821", sources),
        fetch("comments/4912333816", sources),
        fetch("comments/4919848777", sources),
    )
    print(
        json.dumps(
            {"checked_rows": {"460": count460, "292": count292}, "sources": sources}, indent=2
        )
    )


if __name__ == "__main__":
    main()
