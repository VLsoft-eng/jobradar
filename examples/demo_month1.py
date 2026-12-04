"""Сквозное демо модуля 1 (S0): цикл C1 + ФС-тулы C2 + скиллы + shell C3 + compaction C5.

Всё на мок-шлюзе (§11.0), в одноразовом workspace во временном каталоге:

    python3 examples/demo_month1.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_core.compaction import make_compactor  # noqa: E402
from agent_core.executors.local import LocalCommandExecutor  # noqa: E402
from agent_core.llm.mock import MockGateway  # noqa: E402
from agent_core.loop import AgentLoop, LoopConfig  # noqa: E402
from agent_core.memory.in_memory import InMemorySessionStore  # noqa: E402
from agent_core.runner import CoreAgentRunner  # noqa: E402
from agent_core.skills.discovery import register_skill_tools  # noqa: E402
from agent_core.tools.fs import FileSystemTools  # noqa: E402
from agent_core.tools.registry import ToolRegistry  # noqa: E402
from agent_core.tools.shell import register_shell_tool  # noqa: E402
from contracts.llm import FunctionCall, ToolCall, assistant_json_reply, assistant_tool_calls_reply  # noqa: E402

BIG = "x" * 4000


def prepare_workspace(root: Path) -> Path:
    (root / "AGENTS.md").write_text("Правило: отвечай кратко и по делу.", encoding="utf-8")
    (root / "brief.txt").write_text("цель: утренний дайджест вакансий", encoding="utf-8")
    (root / "skills" / "job-radar-lite").mkdir(parents=True)
    (root / "skills" / "job-radar-lite" / "SKILL.md").write_text(
        "---\nname: job-radar-lite\ndescription: краткий дайджест по брифу\n---\n"
        "1. Прочитай brief.txt.\n2. Сформируй 3 пункта дайджеста.\n",
        encoding="utf-8",
    )
    return root


def build_registry(root: Path) -> ToolRegistry:
    registry = ToolRegistry()
    fs = FileSystemTools(root)
    registry.register(
        "list_dir", "Иерархический список каталога",
        lambda a: fs.list_dir(str(a.get("path", ".")), depth=int(a.get("depth", 2))),
        parameters={"type": "object", "properties": {"path": {"type": "string"}, "depth": {"type": "integer"}}},
    )
    registry.register(
        "read_file", "Прочитать текстовый файл",
        lambda a: fs.read(str(a.get("path", "")), offset=int(a.get("offset", 1)), limit=a.get("limit")),
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string"}, "offset": {"type": "integer"}, "limit": {"type": "integer"}},
            "required": ["path"],
        },
    )
    registry.register(
        "write_file", "Записать текстовый файл",
        lambda a: fs.write(str(a.get("path", "")), str(a.get("content", ""))),
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    )
    register_shell_tool(registry, LocalCommandExecutor(), workspace_root=root)
    register_skill_tools(registry, root / "skills")
    return registry


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = prepare_workspace(Path(tmp))
        registry = build_registry(root)

        gateway = MockGateway(
            [
                # ход 1: исследует workspace, читает бриф, грузит скилл
                assistant_tool_calls_reply([ToolCall(id="d1", function=FunctionCall(name="list_dir", arguments='{"path": "."}'))]),
                assistant_tool_calls_reply([ToolCall(id="d2", function=FunctionCall(name="read_file", arguments='{"path": "brief.txt"}'))]),
                assistant_tool_calls_reply([ToolCall(id="d3", function=FunctionCall(name="load_skill", arguments='{"name": "job-radar-lite"}'))]),
                assistant_json_reply(BIG + " Дайджест: 1) бриф понятен, 2) скилл загружен, 3) готов собрать план."),
                # суммаризатор (compaction перед ходом 2)
                assistant_json_reply("СЖАТО: собрал дайджест по brief.txt через скилл job-radar-lite."),
                # ход 2: shell-команда с gating
                assistant_tool_calls_reply([ToolCall(id="d4", function=FunctionCall(name="shell", arguments='{"command": "echo Month-1 core OK"}'))]),
                assistant_json_reply("Month-1 core OK. Дайджест готов."),
            ]
        )
        store = InMemorySessionStore()
        session_id = store.create_session(meta={"channel": "demo"})
        loop = AgentLoop(
            gateway, registry,
            LoopConfig(system_prompt="Ты — JobRadar, персональный ассистент."),
        )
        runner = CoreAgentRunner(loop, store, compactor=make_compactor(gateway, max_tokens=300, keep_recent=1))

        print("=== Сквозное демо модуля 1 (S0) ===\n")

        for turn, question in enumerate(("собери дайджест по брифу", "проверь, что ядро живо"), 1):
            print(f"--- Ход {turn}: {question!r}")
            for event in runner.run(session_id, question):
                kind = event["type"]
                if kind == "tool_call_started":
                    print(f"  [тул] {event['name']}({event['arguments'][:60]})")
                elif kind == "tool_call_finished":
                    preview = event["result_preview"][:50].replace("\n", " ")
                    print(f"  [тул] -> ok={event['ok']}: {preview!r}")
                elif kind == "text_delta":
                    print(f"  [ответ] {event['text'][:80]}{'…' if len(event['text']) > 80 else ''}")
                elif kind == "run_finished":
                    u = event["usage"]
                    print(f"  [итог] итераций: {event['iterations']}, токены: {u['prompt_tokens']}+{u['completion_tokens']}")
                elif kind == "error":
                    print(f"  [ошибка] {event['message']}")

        entries = store.get_messages(session_id)
        print(f"\nТранскрипт сессии: {len(entries)} записей")
        has_summary = any(e["meta"].get("summary") for e in entries)
        print(f"Compaction: {'сработал (сводка в транскрипте)' if has_summary else 'не понадобился'}")
        print(f"Тулы в реестре: {', '.join(registry.names())}")
        print("\n=== Компоненты месяца 1: цикл, ФС, скиллы, shell, память, compaction — OK ===")


if __name__ == "__main__":
    main()
