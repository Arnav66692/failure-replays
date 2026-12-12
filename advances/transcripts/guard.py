"""A narrow transcript assertion. No fixture knowledge, execution or partial fallback."""

import json
from decimal import Decimal, InvalidOperation

from sdk_adapter import Model, observe


class Blocked(ValueError):
    """Discard the whole turn. Messages identify fields, never payload values."""


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise Blocked(reason)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def _nonfinite(_):
    raise Blocked("non-finite number")


def decode(data: str | bytes) -> dict:
    obj = json.loads(data, object_pairs_hook=_unique, parse_float=Decimal, parse_constant=_nonfinite)
    require(isinstance(obj, dict), "expected JSON object")
    return obj


def same(left, right) -> bool:
    """Ignore object key order. Distinguish booleans, integers and decimal numbers."""
    if type(left) is float:
        left = Decimal(str(left))
    if type(right) is float:
        right = Decimal(str(right))
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same(v, right[k]) for k, v in left.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right, strict=True))
    if isinstance(left, Decimal):
        return left.is_finite() and left == right and left.is_signed() == right.is_signed()
    return left == right


def _label(value):
    require(isinstance(value, str) and value.strip() and value == value.strip(), "bad ID or name")
    return value


def _openai(call: dict, *, response: bool) -> dict:
    kind = call["type"]
    if response:
        require(kind in ("function_call", "custom_tool_call"), "unknown Responses item")
        require(call.get("status") in (None, "completed"), "unfinished item")
        require(
            all(call.get(k) is None for k in ("namespace", "caller", "async", "async_")),
            "unsupported context",
        )
        identity = {"id": _label(call["call_id"]), "item_id": _label(call["id"])}
        body = call
    else:
        require(kind in ("function", "custom"), "unknown Chat call")
        require(kind in call, f"missing {kind} payload")
        require(not ("function" in call and "custom" in call), "ambiguous Chat call")
        identity = {"id": _label(call["id"])}
        body = call[kind]
    function = kind in ("function", "function_call")
    require(("arguments" in body) != ("input" in body), "ambiguous payload")
    payload = body["arguments" if function else "input"]
    require(isinstance(payload, str), "expected string payload")
    if function:
        decode(payload)  # Require complete object arguments without rewriting their text.
    return {**identity, "kind": kind, "name": _label(body["name"]), "payload": payload}


def _messages(body):
    require(
        body["type"] == "message" and body["role"] == "assistant" and body["stop_reason"] == "tool_use",
        "expected completed tool_use turn",
    )
    require(isinstance(body["content"], list), "invalid content")
    pending = set()
    for block in body["content"]:
        kind = block["type"]
        if kind == "text":
            continue
        if kind == "web_search_tool_result":
            require(block["tool_use_id"] in pending, "unmatched server result")
            pending.remove(block["tool_use_id"])
            continue
        require(
            kind in ("tool_use", "server_tool_use") and block.get("caller") is None, "unsupported block"
        )
        require(isinstance(block["input"], dict), "expected object input")
        call = {
            "kind": kind,
            "id": _label(block["id"]),
            "name": _label(block["name"]),
            "payload": block["input"],
        }
        if kind == "server_tool_use":
            require(
                call["name"] == "web_search" and block.get("toolset_name") is None,
                "unsupported server call",
            )
            pending.add(call["id"])
        elif block.get("toolset_name") is not None:
            call["toolset_name"] = _label(block["toolset_name"])
        yield call
    require(not pending, "missing server result")


def project(path: str, body: dict) -> dict:
    """Project either wire JSON or a whole model dump. Empty calls are observable losses."""
    if path in ("chat", "chat.parse"):
        choices = body["choices"]
        require(
            body["object"] == "chat.completion" and isinstance(choices, list) and len(choices) == 1,
            "expected single choice",
        )
        choice = choices[0]
        msg = choice["message"]
        require(
            type(choice["index"]) is int
            and choice["index"] == 0
            and choice["finish_reason"] == "tool_calls"
            and msg["role"] == "assistant"
            and msg.get("function_call") is None,
            "invalid Chat turn",
        )
        entries = msg["tool_calls"]
        require(entries is None or isinstance(entries, list), "invalid calls")
        calls = [_openai(c, response=False) for c in entries or []]
    elif path == "responses":
        require(
            body["object"] == "response"
            and body["status"] == "completed"
            and isinstance(body["output"], list),
            "expected completed response",
        )
        calls = []
        items = body["output"]
        require(len({_label(c["id"]) for c in items}) == len(items), "duplicate item ID")
        for item in items:
            if item["type"] == "message":
                require(
                    item["role"] == "assistant" and item["status"] == "completed", "unfinished message"
                )
            else:
                calls.append(_openai(item, response=True))
    elif path == "messages":
        calls = list(_messages(body))
        require(any(c["kind"] == "tool_use" for c in calls), "missing client call")
    else:
        raise Blocked("unknown path")
    require(len({c["id"] for c in calls}) == len(calls), "duplicate call ID")
    return {"response_id": _label(body["id"]), "calls": calls}


def checked_json(path: str, raw: bytes, model: Model) -> str:
    """Return the SDK's own complete JSON only after every comparison succeeds."""
    stage = "wire"
    try:
        source = project(path, decode(raw))
        require(bool(source["calls"]), "empty tool turn")
        stage = "typed"
        require(same(source, observe(path, model)), "calls changed")
        stage = "model_dump"
        dump = model.model_dump(by_alias=True)
        require(same(source, project(path, dump)), "calls changed")
        stage = "model_dump_json"
        serialized = model.model_dump_json(by_alias=True)
        require(same(source, project(path, decode(serialized))), "calls changed")
        return serialized
    except Blocked as err:
        raise Blocked(f"{stage} / {err}") from None
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        IndexError,
        RecursionError,
        InvalidOperation,
    ):
        raise Blocked(f"invalid {stage}") from None
