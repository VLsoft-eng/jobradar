"""W2 integration point (§11.0, C1×H1): GatewayClient -> LLMGateway adapter.

Wraps the platform gateway client (R2's H1, the only allowed path to LLM
providers per contracts/gateway.md) so the agent loop can run against the
live LiteLLM gateway instead of the mock. ``platform_core`` is imported
lazily - agent_core itself stays stdlib-only; switching mock -> live is a
construction choice, not a code change.
"""
from __future__ import annotations

from typing import List, Optional

from contracts.llm import (
    ChatMessage,
    ChatResponse,
    FunctionCall,
    ToolCall,
    ToolDef,
    Usage,
    message_to_wire,
    tool_defs_to_wire,
)


class GatewayLLMGateway:
    def __init__(self, client=None, *, tier: str = "smart", skill: Optional[str] = None) -> None:
        if client is None:
            from platform_core.gateway.client import GatewayClient  # lazy import (H1)

            client = GatewayClient()
        self._client = client
        self._tier = tier
        self._skill = skill

    def set_tier(self, tier: str) -> None:
        """Switch tier on the fly (/model cheap|smart) — no rebuild needed."""
        self._tier = tier

    def chat(self, messages: List[ChatMessage], tools: Optional[List[ToolDef]] = None) -> ChatResponse:
        result = self._client.chat(
            [message_to_wire(message) for message in messages],
            tier=self._tier,
            tools=tool_defs_to_wire(tools) if tools else None,
            skill=self._skill,
        )
        tool_calls = [
            ToolCall(id=tc.id, function=FunctionCall(name=tc.name, arguments=tc.arguments))
            for tc in result.tool_calls
        ]
        usage = result.usage
        return ChatResponse(
            message=ChatMessage(role="assistant", content=result.content, tool_calls=tool_calls or None),
            finish_reason=result.finish_reason or "stop",
            usage=Usage(usage.prompt_tokens, usage.completion_tokens, usage.total_tokens),
        )
