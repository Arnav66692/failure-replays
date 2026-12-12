"""Deliberate changes to synthetic turns. Never include these in SDK failure counts."""

import json

from anthropic.types import ParsedMessage

from fixtures import CHAT, MESSAGES, PATHS
from guard import Blocked, checked_json, decode, project, same
from sdk_adapter import observe, parse


def changed_turns():
    """Parse a changed copy, keeping the reference wire bytes fixed."""
    chat = ("choices", 0, "message", "tool_calls")
    for path, case, keys, replacement in [
        ("chat", "sandwich", ("id",), "other"),
        ("chat", "sandwich", (*chat, 0, "id"), "other"),
        ("chat", "sandwich", (*chat, 1, "id"), "a"),
        ("chat", "sandwich", (*chat, 0, "function", "name"), "renamed"),
        ("chat", "sandwich", (*chat, 0, "function", "arguments"), '{"q":"α"}'),
        ("chat", "sandwich", (*chat, 1, "custom", "input"), "μ\n  indented\n"),
        (
            "chat",
            "repeat",
            (*chat, 1),
            {"type": "custom", "id": "i", "custom": {"name": "lookup", "input": "{}"}},
        ),
        ("responses", "dual-id", ("output", 0, "id"), "other"),
        ("responses", "dual-id", ("output", 0, "call_id"), "other"),
        ("responses", "custom-first", ("output", 0, "input"), "Å"),
        ("messages", "toolsets", ("content", 0, "toolset_name"), "west"),
        ("messages", "server-client", ("content", 3, "input", "items", 0), 1),
        ("messages", "server-client", ("content", 0, "input", "query"), "changed"),
    ]:
        raw = PATHS[path][case]
        body = json.loads(raw)
        node = body
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = replacement
        label = f"{case} {'.'.join(map(str, keys))} -> {replacement!r}"
        yield label, path, raw, parse(path, json.dumps(body).encode())

    for label, order in [("delete middle", [0, 2]), ("reverse", [2, 1, 0]), ("duplicate", [0, 1, 1, 2])]:
        raw = CHAT["sandwich"]
        model = parse("chat", raw)
        message = model.choices[0].message
        message.tool_calls = [message.tool_calls[i] for i in order]
        yield label, "chat", raw, model

    raw = MESSAGES["toolsets"]
    model = parse("messages", raw)
    model.content.append(model.content[0].model_copy(update={"id": "extra"}))
    yield "insert new call", "messages", raw, model


def ordered_ids(record):
    return [call["id"] for call in record["calls"]]


def decision(path, raw, model):
    try:
        checked_json(path, raw, model)
    except Blocked as err:
        return str(err)
    return "pass"


def loss_controls():
    results = {}
    for label, path, raw, model in changed_turns():
        original = project(path, decode(raw))
        changed = observe(path, model)
        if same(original, changed):
            raise AssertionError(f"Ineffective control: {label}")
        results[label] = {
            "ordered_ids_match": ordered_ids(original) == ordered_ids(changed),
            "guard": decision(path, raw, model),
        }
    return results


def reinsert_custom():
    """Simulate an append-only patch, leaving the installed serializer untouched."""
    raw = CHAT["sandwich"]
    source = parse("chat", raw)
    parsed = parse("chat.parse", raw)
    message = parsed.choices[0].message
    functions = [c for c in message.tool_calls or [] if c.type == "function"]
    functions.insert(1, source.choices[0].message.tool_calls[1])
    message.tool_calls = functions
    return source, parsed


def partial_repair():
    source, parsed = reinsert_custom()
    return {
        "typed_matches_source": same(observe("chat", source), observe("chat.parse", parsed)),
        "model_dump_middle": parsed.model_dump()["choices"][0]["message"]["tool_calls"][1],
        "model_dump_json_middle": json.loads(parsed.model_dump_json())["choices"][0]["message"][
            "tool_calls"
        ][1],
        "guard": decision("chat.parse", CHAT["sandwich"], parsed),
    }


def version_control():
    """Independent, non-tool control for the Anthropic 2.19.0 parsed_output fix."""
    parsed = ParsedMessage[bool].model_validate_json(
        b'{"id":"control","type":"message","model":"fixture","role":"assistant",'
        b'"content":[{"type":"text","text":"false","parsed_output":false}],'
        b'"stop_reason":"end_turn","usage":{"input_tokens":1,"output_tokens":1}}'
    )
    if parsed.content[0].parsed_output is not False:
        raise AssertionError("Version control did not retain the boolean on the block")
    return parsed.parsed_output
