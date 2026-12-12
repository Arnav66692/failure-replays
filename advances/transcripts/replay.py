"""Run one installed SDK pair offline. Emit only synthetic observations."""

import json
import logging
import sys
from decimal import Decimal
from importlib.metadata import version
from io import StringIO
from pathlib import Path

from controls import decision, loss_controls, ordered_ids, partial_repair, version_control
from fixtures import PATHS
from guard import Blocked, decode, project
from sdk_adapter import observe, parse, types_seen

ROOT = Path(__file__).resolve().parent


def deny_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.sendmsg"}:
        raise RuntimeError(f"Unexpected network operation: {event}")


def fingerprint(value):
    """Independent reference comparator, with type tags to prevent True == 1."""
    if isinstance(value, dict):
        return ("object", tuple((k, fingerprint(v)) for k, v in sorted(value.items())))
    if isinstance(value, list):
        return ("array", tuple(map(fingerprint, value)))
    if isinstance(value, (float, Decimal)):
        number = Decimal(str(value))
        return ("decimal", number, number.is_signed())
    return (type(value).__name__, value)


def first_difference(expected, actual, path=""):
    """Show one concrete witness, only from the bundled synthetic corpus."""
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            return f"{path} count {len(expected)} -> {len(actual)}"
        for i, (left, right) in enumerate(zip(expected, actual, strict=True)):
            if fingerprint(left) != fingerprint(right):
                return first_difference(left, right, f"{path}[{i}]")
    if isinstance(expected, dict) and isinstance(actual, dict) and expected.keys() == actual.keys():
        for key in expected:
            if fingerprint(expected[key]) != fingerprint(actual[key]):
                return first_difference(expected[key], actual[key], f"{path}.{key}".lstrip("."))
    return f"{path} {expected} -> {actual}"


def evaluate(path, name, raw, expected):
    # The oracle is hand-authored. A fixture or wire projector error must fail the run.
    reference = fingerprint(expected)
    if fingerprint(project(path, decode(raw))) != reference:
        raise AssertionError(f"{path}/{name} wire disagrees with oracle")
    model = parse(path, raw)
    readers = {
        "typed": lambda: observe(path, model),
        "dump": lambda: project(path, model.model_dump(by_alias=True)),
        "json": lambda: project(path, decode(model.model_dump_json(by_alias=True))),
    }
    failed, invalid = [], {}
    stages = {}
    for label, read in readers.items():
        try:
            stages[label] = read()
        except (ValueError, TypeError, AttributeError, KeyError, IndexError) as err:
            invalid[label] = str(err) if isinstance(err, Blocked) else type(err).__name__
        if label in invalid or fingerprint(stages[label]) != reference:
            failed.append(label)
    witness = None
    if failed:
        stage = failed[0]
        witness = invalid.get(stage) or first_difference(expected, stages[stage])
    typed = stages.get("typed")
    guard = decision(path, raw, model)
    if bool(failed) != (guard != "pass"):
        raise AssertionError(f"{path}/{name} guard disagrees with independent oracle")
    return {
        "path": path,
        "case": name,
        "expected_ids": ordered_ids(expected),
        "typed": typed,
        "classes": types_seen(path, model) if typed else [],
        "mismatch": failed,
        "first_difference": witness,
        "invalid": invalid,
        "guard": guard,
    }


def with_warnings(action):
    """Keep warnings on injected controls separate from observed SDK behavior."""
    logger = logging.getLogger("openai.lib.parsing")
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    old_level = logger.level
    logger.setLevel(logging.WARNING)
    logger.addHandler(handler)
    try:
        return action(), stream.getvalue().splitlines()
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)


def replay(label: str):
    expected = json.loads((ROOT / "oracle.json").read_bytes(), parse_float=Decimal)
    if set(expected) != {name for cases in PATHS.values() for name in cases}:
        raise AssertionError("Unpaired fixture or oracle")
    rows, warnings = with_warnings(
        lambda: [
            evaluate(path, name, raw, expected[name])
            for path, cases in PATHS.items()
            for name, raw in cases.items()
        ]
    )
    repair, injected_warnings = with_warnings(partial_repair)
    packages = [
        line.split("==")[0] for line in (ROOT / f"requirements-{label}.txt").read_text().splitlines()
    ]
    return {
        "versions": {p: version(p) for p in packages},
        "parser_warnings": warnings,
        "rows": rows,
        "injected": loss_controls(),
        "partial_repair": {**repair, "parser_warnings": injected_warnings},
        "parsed_output_control": version_control(),
    }


if __name__ == "__main__":
    sys.addaudithook(deny_network)
    logging.basicConfig(handlers=[logging.NullHandler()])
    if sys.argv[1:] not in (["old"], ["new"]):
        raise SystemExit("Usage: replay.py old|new")
    print(json.dumps(replay(sys.argv[1]), allow_nan=False))
