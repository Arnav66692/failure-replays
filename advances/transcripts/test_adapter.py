"""Small, in-memory probes of the pinned model adapters."""

import json
import unittest

from sdk_adapter import observe, parse, types_seen


def _wire(**fields):
    return json.dumps({"id": "turn", "model": "synthetic", **fields}).encode()


def _chat(*calls):
    message = {"role": "assistant", "tool_calls": calls or None}
    choice = {"index": 0, "finish_reason": "tool_calls" if calls else "stop", "message": message}
    return _wire(object="chat.completion", created=0, choices=[choice])


def _messages(*blocks):
    return _wire(
        type="message",
        role="assistant",
        stop_reason="tool_use",
        content=blocks,
        usage={"input_tokens": 1, "output_tokens": 1},
    )


class AdapterTests(unittest.TestCase):
    def test_chat_preserves_duplicates_and_exact_text(self):
        args = ' { "x": "\\u00e9" }\n'
        fn = {"type": "function", "id": "a", "function": {"name": "read", "arguments": args}}
        expected = {"kind": "function", "id": "a", "name": "read", "payload": args}
        for path, cls in [
            ("chat", "ChatCompletionMessageFunctionToolCall"),
            ("chat.parse", "ParsedFunctionToolCall"),
        ]:
            with self.subTest(path=path):
                model = parse(path, _chat(fn, fn))
                self.assertEqual(types_seen(path, model), [cls, cls])
                self.assertEqual(
                    observe(path, model), {"response_id": "turn", "calls": [expected, expected]}
                )
                self.assertEqual(observe(path, parse(path, _chat()))["calls"], [])

    def test_typed_custom_call_is_observable_if_restored(self):
        custom = {"type": "custom", "id": "a", "custom": {"name": "format", "input": "x\ny"}}
        source = parse("chat", _chat(custom))
        parsed = parse("chat.parse", _chat())
        # Simulate a future fix. No assertion depends on the current omission.
        parsed.choices[0].message.tool_calls = source.choices[0].message.tool_calls
        expected = [{"kind": "custom", "id": "a", "name": "format", "payload": "x\ny"}]
        self.assertEqual(observe("chat.parse", parsed)["calls"], expected)
        parsed.choices[0].message.tool_calls = [custom]
        with self.assertRaises(ValueError):
            observe("chat.parse", parsed)

    def test_response_item_and_call_ids_are_distinct(self):
        raw = _wire(
            object="response",
            created_at=0,
            status="completed",
            parallel_tool_calls=True,
            tool_choice="auto",
            tools=[],
            output=[
                {"type": "function_call", "id": "i", "call_id": "a", "name": "get", "arguments": " {}"},
                {
                    "type": "message",
                    "id": "m",
                    "role": "assistant",
                    "status": "completed",
                    "content": [],
                },
                {"type": "custom_tool_call", "id": "j", "call_id": "b", "name": "get", "input": " -- "},
            ],
        )
        model = parse("responses", raw)
        self.assertEqual(
            types_seen("responses", model), ["ResponseFunctionToolCall", "ResponseCustomToolCall"]
        )
        self.assertEqual(
            observe("responses", model)["calls"],
            [
                {"kind": "function_call", "id": "a", "item_id": "i", "name": "get", "payload": " {}"},
                {
                    "kind": "custom_tool_call",
                    "id": "b",
                    "item_id": "j",
                    "name": "get",
                    "payload": " -- ",
                },
            ],
        )

    def test_messages_preserve_toolset_and_detach_input(self):
        data = {"items": [True, None, 9007199254740993]}
        model = parse(
            "messages",
            _messages(
                {"type": "text", "text": "start"},
                {"type": "server_tool_use", "id": "s", "name": "web_search", "input": {"query": "x"}},
                {"type": "web_search_tool_result", "tool_use_id": "s", "content": []},
                {"type": "tool_use", "id": "a", "name": "read", "toolset_name": "local", "input": data},
            ),
        )
        self.assertEqual(types_seen("messages", model), ["ServerToolUseBlock", "ToolUseBlock"])
        snapshot = observe("messages", model)
        model.content[-1].input["items"].clear()
        self.assertEqual(
            snapshot["calls"],
            [
                {"kind": "server_tool_use", "id": "s", "name": "web_search", "payload": {"query": "x"}},
                {
                    "kind": "tool_use",
                    "id": "a",
                    "name": "read",
                    "toolset_name": "local",
                    "payload": data,
                },
            ],
        )

    def test_unknown_or_untyped_models_are_not_silently_ignored(self):
        with self.assertRaises(ValueError):
            parse("other", _chat())
        with self.assertRaises(ValueError):
            observe("chat", {})
        model = parse(
            "messages", _messages({"type": "thinking", "thinking": "x", "signature": "synthetic"})
        )
        with self.assertRaises(ValueError):
            observe("messages", model)
        model.content = [{"type": "text", "text": "raw"}]
        with self.assertRaises(ValueError):
            types_seen("messages", model)
