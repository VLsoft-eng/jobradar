"""Scripted mock gateway (ticket C1; also the base of the S0 test harness).

Implements the same ``chat()`` interface as :class:`OpenAICompatClient`,
so the agent loop is developed and tested without the real gateway (H1).
Per §11.0: C1 works against the contract + mock, live LiteLLM connects
later by config.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Union

from contracts.llm import (
    ChatMessage,
    ChatResponse,
    ToolDef,
    messages_to_wire,
    parse_chat_completion,
    tool_defs_to_wire,
)


class MockGateway:
    """Plays back a scripted sequence of replies, recording every request.

    Script entries are ``ChatResponse`` objects or wire-format dicts
    (as returned by a real gateway). Raises ``AssertionError`` when the
    script is exhausted - a test scenario mismatch, not a runtime error.
    """

    def __init__(self, script: List[Union[ChatResponse, Dict]]) -> None:
        self._script: List[ChatResponse] = [
            parse_chat_completion(item) if isinstance(item, dict) else item for item in script
        ]
        self.requests: List[Dict] = []

    def chat(
        self, messages: List[ChatMessage], tools: Optional[List[ToolDef]] = None
    ) -> ChatResponse:
        self.requests.append(
            {
                "messages": messages_to_wire(messages),
                "tools": tool_defs_to_wire(tools) if tools else None,
            }
        )
        if not self._script:
            raise AssertionError(
                "MockGateway script exhausted after "
                f"{len(self.requests)} request(s); add replies to the script"
            )
        return self._script.pop(0)

    @property
    def remaining(self) -> int:
        return len(self._script)
