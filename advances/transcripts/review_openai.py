"""One-file issue specimen. Requires only openai and its installed dependencies."""

import json
from itertools import permutations

import openai
from openai.lib._parsing import parse_chat_completion
from openai.types.chat import ChatCompletion, ChatCompletionMessageCustomToolCall, ParsedFunctionToolCall

WIRE = [
    {"type": "function", "id": "a", "function": {"name": "lookup", "arguments": '{ "q": "α" }'}},
    {"type": "custom", "id": "b", "custom": {"name": "format", "input": "μ\r\n  indented\n"}},
    {"type": "function", "id": "c", "function": {"name": "lookup", "arguments": r'{"q":"\u03b1"}'}},
]
EXPECTED = [
    ("a", "function", "lookup", '{ "q": "α" }'),
    ("b", "custom", "format", "μ\r\n  indented\n"),
    ("c", "function", "lookup", '{"q":"\\u03b1"}'),
]


def dumped(body):
    rows = []
    for call in body["choices"][0]["message"]["tool_calls"] or []:
        args = call.get(call["type"], {})
        rows.append(
            (call["id"], call["type"], args.get("name"), args.get("arguments", args.get("input")))
        )
    return rows


def probe():
    for order in permutations(range(3)):
        expected = [EXPECTED[i] for i in order]
        message = {"role": "assistant", "tool_calls": [WIRE[i] for i in order]}
        choice = {"index": 0, "finish_reason": "tool_calls", "message": message}
        raw = ChatCompletion(
            id="sample", model="fixture", created=0, object="chat.completion", choices=[choice]
        )
        if dumped(raw.model_dump()) != expected:
            raise AssertionError("Base ChatCompletion control changed")
        parsed = parse_chat_completion(
            chat_completion=raw, response_format=openai.omit, input_tools=openai.omit
        )
        typed = []
        for call in parsed.choices[0].message.tool_calls or []:
            if isinstance(call, ParsedFunctionToolCall):
                typed.append((call.id, call.type, call.function.name, call.function.arguments))
            elif isinstance(call, ChatCompletionMessageCustomToolCall):
                typed.append((call.id, call.type, call.custom.name, call.custom.input))
            else:
                raise TypeError(type(call))
        stages = (typed, dumped(parsed.model_dump()), dumped(json.loads(parsed.model_dump_json())))
        yield "".join(row[0] for row in expected), tuple(stage == expected for stage in stages)


if __name__ == "__main__":
    print(openai.__version__, "order / typed / model_dump / model_dump_json")
    results = list(probe())
    for order, matches in results:
        print(order, *matches)
    raise SystemExit(0 if all(all(matches) for _, matches in results) else 1)
