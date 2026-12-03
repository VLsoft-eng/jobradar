"""Demo of ticket C1 (DoD): model calls a tool, gets the result, finishes the answer.

Runs the agent loop on the scripted mock gateway (§11.0: the live LiteLLM
gateway from H1 connects via OpenAICompatClient by config):

    python3 examples/demo_c1.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_core.llm.mock import MockGateway  # noqa: E402
from agent_core.loop import AgentLoop, LoopConfig
from agent_core.memory.in_memory import InMemorySessionStore
from agent_core.runner import CoreAgentRunner
from agent_core.tools.registry import ToolRegistry
from contracts.agent_runner import (
    EVENT_ASSISTANT_MESSAGE,
    EVENT_FINAL_ANSWER,
    EVENT_TOOL_CALL_FINISHED,
    EVENT_TOOL_CALL_STARTED,
)
from contracts.llm import FunctionCall, ToolCall, assistant_json_reply, assistant_tool_calls_reply


def build_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(
        "calculator",
        "Arithmetic on two integers: add, subtract, multiply, divide",
        lambda a: str(a["a"] + a["b"]),
        parameters={
            "type": "object",
            "properties": {
                "a": {"type": "integer", "description": "first operand"},
                "b": {"type": "integer", "description": "second operand"},
            },
            "required": ["a", "b"],
        },
    )
    registry.register("echo", "Echo the given text back", lambda a: a.get("text", ""))
    return registry


def main() -> None:
    gateway = MockGateway(
        [
            assistant_tool_calls_reply(
                [ToolCall(id="call_1", function=FunctionCall(name="calculator", arguments='{"a": 17, "b": 25}'))]
            ),
            assistant_json_reply("17 + 25 = 42. Ответ: 42."),
        ]
    )
    loop = AgentLoop(gateway, build_registry(), LoopConfig(system_prompt="Ты — JobRadar, полезный ассистент."))
    store = InMemorySessionStore()
    runner = CoreAgentRunner(loop, store)

    session_id = store.create_session(metadata={"channel": "demo"})
    print("=== Демо C1: агентный цикл на мок-шлюзе ===\n")
    for event in runner.run(session_id, "Сколько будет 17 + 25?"):
        if event.type == EVENT_ASSISTANT_MESSAGE:
            message = event.payload["message"]
            if message.tool_calls:
                for call in message.tool_calls:
                    print(f"[модель] -> tool call {call.function.name}({call.function.arguments})")
            else:
                print(f"[модель] {message.content!r}")
        elif event.type == EVENT_TOOL_CALL_STARTED:
            print(f"[цикл]   исполняю тул {event.payload['name']}")
        elif event.type == EVENT_TOOL_CALL_FINISHED:
            print(f"[цикл]   результат тула: {event.payload['result']!r} (ok={event.payload['ok']})")
        elif event.type == EVENT_FINAL_ANSWER:
            print(f"\n[финал]  {event.payload['text']}")
            print(
                f"         итераций: {event.payload['iterations']}, "
                f"токены: {event.payload['prompt_tokens']}+{event.payload['completion_tokens']}"
            )

    print("\n=== Транскрипт сессии (общая память, контракты SessionStore) ===")
    for message in store.get_messages(session_id):
        print(f"  {message.role:9} {str(message.content)[:60]!r}")


if __name__ == "__main__":
    main()
