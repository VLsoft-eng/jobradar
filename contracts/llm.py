"""OpenAI-compatible chat wire contract (frozen, day 0).

The LLM gateway (platform_core, ticket H1, LiteLLM) exposes
``POST {base_url}/v1/chat/completions`` with OpenAI request/response JSON
(gateway.md v1.0: base URL env ``JOBRAWARD_GATEWAY_URL``, default
``http://127.0.0.1:4000``). This module is the single mapping between wire
dicts and Python objects used by both streams (R1 core, R2 platform).

Any change: separate ``[contract]`` commit + entry in ``contracts/CHANGELOG.md``.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class FunctionCall:
    """Model request to call a function. ``arguments`` is a JSON string."""

    name: str
    arguments: str  # JSON-encoded arguments object


@dataclass
class ToolCall:
    id: str
    function: FunctionCall
    type: str = "function"  # only "function" is supported


@dataclass
class ChatMessage:
    """One message of the chat transcript (OpenAI roles)."""

    role: str  # "system" | "user" | "assistant" | "tool"
    content: Optional[str] = None
    tool_calls: Optional[List[ToolCall]] = None  # assistant only
    tool_call_id: Optional[str] = None  # tool only
    name: Optional[str] = None  # optional, tool only


@dataclass
class ToolDef:
    """Tool exposed to the model (JSON Schema parameters)."""

    name: str
    description: str
    parameters: Dict[str, Any]  # JSON Schema object


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def add(self, other: "Usage") -> None:
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.total_tokens += other.total_tokens


@dataclass
class ChatResponse:
    """One gateway answer: assistant message + finish reason + token usage."""

    message: ChatMessage
    finish_reason: str  # "stop" | "tool_calls" | ...
    usage: Usage = field(default_factory=Usage)


# ---------------------------------------------------------------------------
# Wire mapping helpers (the frozen part of the protocol)
# ---------------------------------------------------------------------------


def message_to_wire(message: ChatMessage) -> Dict[str, Any]:
    out: Dict[str, Any] = {"role": message.role}
    if message.content is not None:
        out["content"] = message.content
    if message.tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.id,
                "type": tc.type,
                "function": {"name": tc.function.name, "arguments": tc.function.arguments},
            }
            for tc in message.tool_calls
        ]
    if message.tool_call_id is not None:
        out["tool_call_id"] = message.tool_call_id
    if message.name is not None:
        out["name"] = message.name
    return out


def messages_to_wire(messages: List[ChatMessage]) -> List[Dict[str, Any]]:
    return [message_to_wire(m) for m in messages]


def tool_defs_to_wire(tools: List[ToolDef]) -> List[Dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in tools
    ]


def parse_message(data: Dict[str, Any]) -> ChatMessage:
    tool_calls = None
    if data.get("tool_calls"):
        tool_calls = [
            ToolCall(
                id=tc["id"],
                type=tc.get("type", "function"),
                function=FunctionCall(
                    name=tc["function"]["name"],
                    arguments=tc["function"].get("arguments", "{}"),
                ),
            )
            for tc in data["tool_calls"]
        ]
    return ChatMessage(
        role=data.get("role", "assistant"),
        content=data.get("content"),
        tool_calls=tool_calls,
        tool_call_id=data.get("tool_call_id"),
        name=data.get("name"),
    )


def parse_chat_completion(payload: Dict[str, Any]) -> ChatResponse:
    """Parse a gateway JSON response (OpenAI chat.completion shape)."""
    choice = payload["choices"][0]
    usage_data = payload.get("usage") or {}
    usage = Usage(
        prompt_tokens=usage_data.get("prompt_tokens", 0),
        completion_tokens=usage_data.get("completion_tokens", 0),
        total_tokens=usage_data.get("total_tokens", 0),
    )
    return ChatResponse(
        message=parse_message(choice["message"]),
        finish_reason=choice.get("finish_reason", "stop"),
        usage=usage,
    )


def tool_result_message(tool_call_id: str, content: str) -> ChatMessage:
    """Build a tool result message (role="tool")."""
    return ChatMessage(role="tool", content=content, tool_call_id=tool_call_id)


def user_message(content: str) -> ChatMessage:
    return ChatMessage(role="user", content=content)


def system_message(content: str) -> ChatMessage:
    return ChatMessage(role="system", content=content)


def assistant_json_reply(text: str, usage: Optional[Usage] = None) -> ChatResponse:
    """Convenience for mocks/tests: plain text assistant reply."""
    return ChatResponse(
        message=ChatMessage(role="assistant", content=text),
        finish_reason="stop",
        usage=usage or Usage(),
    )


def assistant_tool_calls_reply(
    tool_calls: List[ToolCall], usage: Optional[Usage] = None
) -> ChatResponse:
    """Convenience for mocks/tests: assistant reply requesting tool calls."""
    return ChatResponse(
        message=ChatMessage(role="assistant", content=None, tool_calls=tool_calls),
        finish_reason="tool_calls",
        usage=usage or Usage(),
    )


def dump_json(value: Dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False)


# ---------------------------------------------------------------------------
# SessionStore entry <-> ChatMessage bridge (contract v1.2)
# Store entries are flat dicts (see session_store.py); the loop speaks
# ChatMessage. tool_calls / tool_call_id travel inside entry ``meta``.
# ---------------------------------------------------------------------------


def message_to_entry(message: ChatMessage) -> Dict[str, Any]:
    """ChatMessage -> store entry (role/content/meta without ts)."""
    meta: Dict[str, Any] = {}
    if message.tool_calls:
        meta["tool_calls"] = [
            {
                "id": tc.id,
                "type": tc.type,
                "function": {"name": tc.function.name, "arguments": tc.function.arguments},
            }
            for tc in message.tool_calls
        ]
    if message.tool_call_id is not None:
        meta["tool_call_id"] = message.tool_call_id
    if message.name is not None:
        meta["name"] = message.name
    return {"role": message.role, "content": message.content or "", "meta": meta}


def entry_to_message(entry: Dict[str, Any]) -> ChatMessage:
    """Store entry -> ChatMessage (for replaying history into the loop)."""
    meta = entry.get("meta") or {}
    tool_calls = None
    for tc in meta.get("tool_calls") or []:
        call = ToolCall(
            id=tc["id"],
            type=tc.get("type", "function"),
            function=FunctionCall(
                name=tc["function"]["name"],
                arguments=tc["function"].get("arguments", "{}"),
            ),
        )
        tool_calls = [] if tool_calls is None else tool_calls
        tool_calls.append(call)
    return ChatMessage(
        role=entry.get("role", "user"),
        content=entry.get("content"),
        tool_calls=tool_calls,
        tool_call_id=meta.get("tool_call_id"),
        name=meta.get("name"),
    )
