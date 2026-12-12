"""Literal synthetic wire data. Nothing here imports a vendor or reads the oracle."""


# Use JSON text, not json.dumps of a float, so the decimal test reaches the SDK intact.
def chat(turn: str, calls: str) -> bytes:
    return (
        r"""{"id":"%s","object":"chat.completion","created":0,"model":"fixture",
      "choices":[{"index":0,"finish_reason":"tool_calls",
      "message":{"role":"assistant","content":null,"tool_calls":[%s]}}]}"""
        % (turn, calls)
    ).encode()


def responses(turn: str, output: str) -> bytes:
    return (
        r"""{"id":"%s","object":"response","created_at":0,"model":"fixture",
      "parallel_tool_calls":true,"status":"completed","tool_choice":"auto",
      "tools":[],"output":[%s]}"""
        % (turn, output)
    ).encode()


def message(turn: str, content: str) -> bytes:
    return (
        r"""{"id":"%s","type":"message","model":"fixture","role":"assistant",
      "stop_reason":"tool_use","stop_sequence":null,"usage":{"input_tokens":1,"output_tokens":2},
      "content":[%s]}"""
        % (turn, content)
    ).encode()


def number(token: str) -> bytes:
    return message(
        "m-num", r"""{"type":"tool_use","id":"n","name":"measure","input":{"amount":%s}}""" % token
    )


CHAT = {
    "sandwich": chat(
        "c1",
        r"""
        {"type":"function","id":"a","function":{"name":"lookup","arguments":"{ \"q\": \"α\" }"}},
        {"type":"custom","id":"b","custom":{"name":"format","input":"μ\r\n  indented\n"}},
        {"type":"function","id":"c","function":{"name":"lookup","arguments":"{\"q\":\"\\u03b1\"}"}}""",
    ),
    "custom": chat(
        "c2",
        r"""
        {"type":"custom","id":"d","custom":{"name":"format","input":""}}""",
    ),
    "bookends": chat(
        "c3",
        r"""
        {"type":"custom","id":"e","custom":{"name":"format","input":"one "}},
        {"type":"function","id":"f","function":{"name":"lookup","arguments":"{}"}},
        {"type":"custom","id":"g","custom":{"name":"format","input":" two"}}""",
    ),
    "repeat": chat(
        "c4",
        r"""
        {"type":"function","id":"h","function":{"name":"lookup","arguments":"{}"}},
        {"type":"function","id":"i","function":{"name":"lookup","arguments":"{}"}}""",
    ),
}

RESPONSES = {
    "dual-id": responses(
        "r1",
        r"""
        {"type":"function_call","id":"fc1","call_id":"j","name":"lookup","arguments":"{ \"q\": 1 }","status":"completed"},
        {"type":"custom_tool_call","id":"ct2","call_id":"k","name":"format","input":"\tλ\n"},
        {"type":"function_call","id":"fc3","call_id":"l","name":"lookup","arguments":"{\"q\":2}","status":"completed"}""",
    ),
    "custom-first": responses(
        "r2",
        r"""
        {"type":"custom_tool_call","id":"ct4","call_id":"p","name":"format","input":"A\u030a"},
        {"type":"function_call","id":"fc5","call_id":"q","name":"lookup","arguments":"{}","status":"completed"}""",
    ),
}

MESSAGES = {
    "server-client": message(
        "m1",
        r"""
        {"type":"server_tool_use","id":"srv","name":"web_search","input":{"query":"sample"}},
        {"type":"web_search_tool_result","tool_use_id":"srv","content":[]},
        {"type":"text","text":"Sample"},
        {"type":"tool_use","id":"u","name":"lookup","input":{"items":[true,1,null,{"q":"μ"}],"scale":0.000000001}}""",
    ),
    "toolsets": message(
        "m2",
        r"""
        {"type":"tool_use","id":"v","name":"lookup","toolset_name":"east","input":{"q":1}},
        {"type":"tool_use","id":"w","name":"lookup","toolset_name":"west","input":{"q":1}}""",
    ),
    "integer": number("9007199254740993"),
    "exact": number("9007199254740992.0"),
    "rounded": number("9007199254740993.0"),
}

PATHS = {"chat": CHAT, "chat.parse": CHAT, "responses": RESPONSES, "messages": MESSAGES}
