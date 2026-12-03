"""Agent loop with native tool calling (ticket C1).

The heart of the core: send messages + tool schemas to the gateway,
execute requested tools, feed results back, repeat until the model
answers with plain text or the iteration limit is hit. No agent
libraries - plain HTTP contract per docs/job-radar-prd.md.

Events are plain dicts per contracts/agent_runner.py v1.2
(text_delta / tool_call_started / tool_call_finished / run_finished / error).
``_assistant_entry`` is an internal event for the runner's persistence
layer; runners must not re-emit it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator, List, Optional

from contracts.llm import (
    ChatMessage,
    message_to_entry,
    system_message,
    tool_result_message,
    user_message,
)

from agent_core.llm.client import LLMGateway
from agent_core.tools.registry import ToolRegistry


class LoopLimitExceeded(RuntimeError):
    """The model kept requesting tools until the iteration limit."""


@dataclass
class LoopConfig:
    system_prompt: Optional[str] = None
    max_iterations: int = 25


@dataclass
class LoopResult:
    final_text: str
    iterations: int
    prompt_tokens: int
    completion_tokens: int
    messages: List[ChatMessage] = field(default_factory=list)


class AgentLoop:
    def __init__(
        self,
        gateway: LLMGateway,
        registry: ToolRegistry,
        config: Optional[LoopConfig] = None,
    ) -> None:
        self.gateway = gateway
        self.registry = registry
        self.config = config or LoopConfig()

    def run(self, history: List[ChatMessage], user_text: str) -> LoopResult:
        """Run one user turn to completion. Raises ``LoopLimitExceeded``."""
        generator = self.run_iter(history, user_text)
        try:
            while True:
                next(generator)
        except StopIteration as stop:
            result = stop.value
        if result is None:  # defensive; run_iter always returns or raises
            raise LoopLimitExceeded("loop ended without a final answer")
        return result

    def run_iter(
        self, history: List[ChatMessage], user_text: str
    ) -> Iterator[dict]:
        """Stream contract events; ``return``s the :class:`LoopResult`."""
        messages: List[ChatMessage] = []
        if self.config.system_prompt:
            messages.append(system_message(self.config.system_prompt))
        messages.extend(history)
        messages.append(user_message(user_text))

        prompt_tokens = 0
        completion_tokens = 0
        for iteration in range(1, self.config.max_iterations + 1):
            response = self.gateway.chat(messages, self.registry.to_tool_defs() or None)
            prompt_tokens += response.usage.prompt_tokens
            completion_tokens += response.usage.completion_tokens
            messages.append(response.message)

            if response.message.tool_calls:
                # internal event: the runner persists the assistant tool_calls entry
                yield {"type": "_assistant_entry", "entry": message_to_entry(response.message)}
                for call in response.message.tool_calls:
                    yield {
                        "type": "tool_call_started",
                        "call_id": call.id,
                        "name": call.function.name,
                        "arguments": call.function.arguments,
                    }
                    result, ok = self.registry.execute(
                        call.function.name, call.function.arguments
                    )
                    messages.append(tool_result_message(call.id, result))
                    yield {
                        "type": "tool_call_finished",
                        "call_id": call.id,
                        "name": call.function.name,
                        "result_preview": result,
                        "ok": ok,
                    }
                continue

            text = response.message.content or ""
            yield {"type": "text_delta", "text": text}
            yield {
                "type": "run_finished",
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": prompt_tokens + completion_tokens,
                },
                "cost_usd": None,
                "iterations": iteration,
            }
            return LoopResult(
                final_text=text,
                iterations=iteration,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                messages=messages,
            )

        yield {
            "type": "error",
            "message": f"no final answer after {self.config.max_iterations} iterations",
            "error_type": "LoopLimitExceeded",
        }
        raise LoopLimitExceeded(
            f"no final answer after {self.config.max_iterations} iterations"
        )
