"""Offline projections of concrete SDK objects, independent of wire decoding."""

from collections.abc import Iterator
from copy import deepcopy

from anthropic import types as messages
from openai import omit
from openai.lib._parsing import parse_chat_completion
from openai.types import chat, responses
from openai.types.chat.chat_completion import Choice
from openai.types.chat.chat_completion_message_custom_tool_call import Custom
from openai.types.chat.chat_completion_message_function_tool_call import Function

Model = chat.ChatCompletion | responses.Response | messages.Message


def parse(path: str, raw: bytes) -> Model:
    """Validate a completed response. Only chat.parse runs the SDK postprocessor."""
    if path == "messages":
        return messages.Message.model_validate_json(raw)
    if path == "responses":
        return responses.Response.model_validate_json(raw)
    if path == "chat":
        return chat.ChatCompletion.model_validate_json(raw)
    if path == "chat.parse":
        return parse_chat_completion(
            chat_completion=chat.ChatCompletion.model_validate_json(raw),
            input_tools=omit,
            response_format=omit,
        )
    raise ValueError("Unsupported SDK path")


def _chat_calls(model: chat.ChatCompletion) -> Iterator[tuple[str, dict]]:
    if (
        not isinstance(model.choices, list)
        or len(model.choices) != 1
        or not isinstance(model.choices[0], Choice)
    ):
        raise ValueError("Expected one typed chat choice")
    message = model.choices[0].message
    if not isinstance(message, chat.ChatCompletionMessage) or message.function_call is not None:
        raise ValueError("Expected a typed assistant message without legacy function_call")
    if message.tool_calls is None:
        return
    if not isinstance(message.tool_calls, list):
        raise TypeError("Expected a list of chat calls")
    parsed = isinstance(model, chat.ParsedChatCompletion)
    for call in message.tool_calls:
        if isinstance(call, chat.ChatCompletionMessageFunctionToolCall) and call.type == "function":
            if not isinstance(call.function, Function):
                raise ValueError("Expected a typed function")
            if (
                isinstance(call, chat.ParsedFunctionToolCall) != parsed
                or isinstance(call.function, chat.ParsedFunction) != parsed
            ):
                raise ValueError("Function does not match the selected parser")
            name, payload = call.function.name, call.function.arguments
        elif isinstance(call, chat.ChatCompletionMessageCustomToolCall) and call.type == "custom":
            if not isinstance(call.custom, Custom):
                raise ValueError("Expected a typed custom tool")
            name, payload = call.custom.name, call.custom.input
        else:
            raise ValueError("Unsupported or untyped chat call")
        yield type(call).__name__, {"kind": call.type, "id": call.id, "name": name, "payload": payload}


def _response_calls(model: responses.Response) -> Iterator[tuple[str, dict]]:
    if not isinstance(model.output, list):
        raise TypeError("Expected a list of Responses items")
    for item in model.output:
        if isinstance(item, responses.ResponseOutputMessage) and item.type == "message":
            continue
        if isinstance(item, responses.ResponseFunctionToolCall) and item.type == "function_call":
            payload = item.arguments
        elif isinstance(item, responses.ResponseCustomToolCall) and item.type == "custom_tool_call":
            payload = item.input
        else:
            raise ValueError("Unsupported or untyped Responses item")
        yield (
            type(item).__name__,
            {
                "kind": item.type,
                "id": item.call_id,
                "item_id": item.id,
                "name": item.name,
                "payload": payload,
            },
        )


def _message_calls(model: messages.Message) -> Iterator[tuple[str, dict]]:
    if not isinstance(model.content, list):
        raise TypeError("Expected a list of Messages blocks")
    for block in model.content:
        if isinstance(block, messages.TextBlock) and block.type == "text":
            continue
        if (
            isinstance(block, messages.WebSearchToolResultBlock)
            and block.type == "web_search_tool_result"
        ):
            continue
        if isinstance(block, messages.ToolUseBlock) and block.type == "tool_use":
            toolset = block.toolset_name
        elif (
            isinstance(block, messages.ServerToolUseBlock)
            and block.type == "server_tool_use"
            and block.name == "web_search"
        ):
            toolset = None
        else:
            raise ValueError("Unsupported or untyped Messages block")
        call = {"kind": block.type, "id": block.id, "name": block.name, "payload": deepcopy(block.input)}
        if toolset is not None:
            call["toolset_name"] = toolset
        yield type(block).__name__, call


def _calls(path: str, model: Model) -> Iterator[tuple[str, dict]]:
    if (
        path in ("chat", "chat.parse")
        and isinstance(model, chat.ChatCompletion)
        and isinstance(model, chat.ParsedChatCompletion) == (path == "chat.parse")
    ):
        return _chat_calls(model)
    if path == "responses" and isinstance(model, responses.Response):
        return _response_calls(model)
    if path == "messages" and isinstance(model, messages.Message):
        return _message_calls(model)
    raise ValueError("Unsupported SDK path or unexpected model type")


def observe(path: str, model: Model) -> dict:
    """Read actual call fields in encounter order, preserving duplicate entries."""
    calls = [call for _, call in _calls(path, model)]
    return {"response_id": model.id, "calls": calls}


def types_seen(path: str, model: Model) -> list[str]:
    """Report runtime call classes in the same order as the observation."""
    return [name for name, _ in _calls(path, model)]
