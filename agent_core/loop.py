"""Agent loop with native tool calling (ticket C1).

The heart of the core: send messages + tool schemas to the gateway,
execute requested tools, feed results back, repeat until the model
answers with plain text or the iteration limit is hit. No agent
libraries - plain HTTP contract per docs/job-radar-prd.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterator, List, Optional

from contracts.agent_runner import (
    EVENT_ASSISTANT_MESSAGE,
    EVENT_ERROR,
    EVENT_FINAL_ANSWER,
    EVENT_TOOL_CALL_FINISHED,
    EVENT_TOOL_CALL_STARTED,
    RunnerEvent,
)
from contracts.llm import ChatMessage, system_message, tool_result_message, user_message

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
        final: Optional[dict] = None
        for event in self.run_iter(history, user_text):
            if event.type == EVENT_FINAL_ANSWER:
                final = event.payload
        if final is None:  # defensive; run_iter always yields final or raises
            raise LoopLimitExceeded("loop ended without a final answer")
        return LoopResult(
            final_text=final["text"],
            iterations=final["iterations"],
            prompt_tokens=final["prompt_tokens"],
            completion_tokens=final["completion_tokens"],
            messages=final["messages"],
        )

    def run_iter(
        self, history: List[ChatMessage], user_text: str
    ) -> Iterator[RunnerEvent]:
        """Same as :meth:`run` but streams events (see contracts.agent_runner)."""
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
            yield RunnerEvent(
                EVENT_ASSISTANT_MESSAGE,
                {"message": response.message, "iteration": iteration},
            )

            if response.message.tool_calls:
                for call in response.message.tool_calls:
                    yield RunnerEvent(
                        EVENT_TOOL_CALL_STARTED,
                        {
                            "tool_call_id": call.id,
                            "name": call.function.name,
                            "arguments": call.function.arguments,
                        },
                    )
                    result, ok = self.registry.execute(
                        call.function.name, call.function.arguments
                    )
                    messages.append(tool_result_message(call.id, result))
                    yield RunnerEvent(
                        EVENT_TOOL_CALL_FINISHED,
                        {
                            "tool_call_id": call.id,
                            "name": call.function.name,
                            "result": result,
                            "ok": ok,
                        },
                    )
                continue

            yield RunnerEvent(
                EVENT_FINAL_ANSWER,
                {
                    "text": response.message.content or "",
                    "iterations": iteration,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "messages": messages,
                },
            )
            return

        yield RunnerEvent(
            EVENT_ERROR,
            {
                "message": f"no final answer after {self.config.max_iterations} iterations",
                "error_type": "LoopLimitExceeded",
            },
        )
        raise LoopLimitExceeded(
            f"no final answer after {self.config.max_iterations} iterations"
        )
