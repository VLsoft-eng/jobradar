"""Demo of ticket C1 (DoD): model calls a tool, gets the result, finishes the answer.

Runs the agent loop on the scripted mock gateway (§11.0: the live gateway
connects via config). Event contract v1.2 — совместимо с CLI/TG Р2 (H3):

    python3 examples/demo_c1.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_core.llm.mock import MockGateway  # noqa: E402
from agent_core.loop import AgentLoop, LoopConfig  # noqa: E402
from agent_core.memory.in_memory import InMemorySessionStore  # noqa: E402
from agent_core.runner import CoreAgentRunner  # noqa: E402
from agent_core.tools.registry import ToolRegistry  # noqa: E402
from contracts.llm import FunctionCall, ToolCall, assistant_json_reply, assistant_tool_calls_reply  # noqa: E402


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

    session_id = store.create_session(meta={"channel": "demo"})
    print("=== Демо C1: агентный цикл на мок-шлюзе (события v1.2) ===\n")
    for event in runner.run(session_id, "Сколько будет 17 + 25?"):
        kind = event["type"]
        if kind == "tool_call_started":
            print(f"[модель] -> tool call {event['name']}({event['arguments']})")
        elif kind == "tool_call_finished":
            print(f"[цикл]   результат тула: {event['result_preview']!r} (ok={event['ok']})")
        elif kind == "text_delta":
            print(f"[модель] {event['text']}")
        elif kind == "run_finished":
            usage = event["usage"]
            print(
                f"\n[финал]  итераций: {event['iterations']}, "
                f"токены: {usage['prompt_tokens']}+{usage['completion_tokens']}"
            )
        elif kind == "error":
            print(f"[ошибка] {event['message']}")

    print("\n=== Транскрипт сессии (общая память, контракт SessionStore v1.2) ===")
    for entry in store.get_messages(session_id):
        meta = entry["meta"]
        extra = ""
        if meta.get("tool_calls"):
            call = meta["tool_calls"][0]["function"]
            extra = f" -> {call['name']}({call['arguments']})"
        elif meta.get("tool_name"):
            extra = f" ({meta['tool_name']})"
        print(f"  {entry['role']:9} {entry['content'][:60]!r}{extra}")


if __name__ == "__main__":
    main()
