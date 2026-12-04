"""S0: end-to-end scenario replays on the scripted mock gateway.

Full month-1 flows: built-in tools + MCP tools + shell in one session,
compaction firing mid-scenario. The scripted gateway replays tool-calls -
this is the refactor safety net for month 2.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from agent_core.executors.local import LocalCommandExecutor
from agent_core.llm.mock import MockGateway
from agent_core.loop import AgentLoop, LoopConfig
from agent_core.memory.in_memory import InMemorySessionStore
from agent_core.mcp_client import MCPStdioClient, attach_mcp_tools
from agent_core.runner import CoreAgentRunner
from agent_core.compaction import SUMMARY_MARKER, make_compactor
from agent_core.tools.fs import FileSystemTools
from agent_core.tools.registry import ToolRegistry
from agent_core.tools.shell import register_shell_tool
from contracts.llm import FunctionCall, ToolCall, assistant_json_reply, assistant_tool_calls_reply

ECHO_SERVER = Path(__file__).resolve().parents[2] / "mcp" / "echo_mcp.py"


def build_fs_registry(root: Path) -> ToolRegistry:
    registry = ToolRegistry()
    fs = FileSystemTools(root)
    registry.register(
        "read_file", "Read a text file",
        lambda a: fs.read(str(a.get("path", "")), offset=int(a.get("offset", 1)), limit=a.get("limit")),
        parameters={"type": "object", "properties": {"path": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["path"]},
    )
    registry.register(
        "write_file", "Write a text file",
        lambda a: fs.write(str(a.get("path", "")), str(a.get("content", ""))),
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
        },
    )
    registry.register(
        "list_dir", "List directory tree",
        lambda a: fs.list_dir(str(a.get("path", ".")), depth=int(a.get("depth", 2))),
        parameters={"type": "object", "properties": {"path": {"type": "string"}, "depth": {"type": "integer"}}},
    )
    register_shell_tool(registry, LocalCommandExecutor(), workspace_root=root)
    return registry


def tool_reply(call_id, name, arguments):
    return assistant_tool_calls_reply([ToolCall(id=call_id, function=FunctionCall(name=name, arguments=arguments))])


class ScenarioTest(unittest.TestCase):
    def test_mixed_builtin_and_mcp_tools_in_one_session(self):
        """FS + shell + внешний MCP-сервер в одном прогоне с общей памятью."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "brief.txt").write_text("цель: подготовить дайджест", encoding="utf-8")
            registry = build_fs_registry(root)
            client = MCPStdioClient([sys.executable, str(ECHO_SERVER)])
            self.addCleanup(client.close)
            client.initialize()
            attach_mcp_tools(registry, client, prefix="mcp_echo_")

            gateway = MockGateway(
                [
                    tool_reply("c1", "read_file", '{"path": "brief.txt"}'),
                    tool_reply("c2", "mcp_echo_echo", '{"text": "дайджест"}'),
                    tool_reply("c3", "shell", '{"command": "echo ready"}'),
                    assistant_json_reply("Бриф прочитан, echo подтвердил, shell готов: ready."),
                ]
            )
            store = InMemorySessionStore()
            session_id = store.create_session()
            runner = CoreAgentRunner(AgentLoop(gateway, registry, LoopConfig(max_iterations=6)), store)

            events = list(runner.run(session_id, "собери дайджест по брифу"))
            self.assertEqual(events[-1]["type"], "run_finished")
            self.assertIn("ready", events[-2]["text"])

            # tool results actually carried real content (guards the arg-mapping)
            finished = [e for e in events if e["type"] == "tool_call_finished"]
            self.assertTrue(all(f["ok"] for f in finished))
            self.assertIn("цель: подготовить дайджест", finished[0]["result_preview"])
            self.assertIn("echo: дайджест", finished[1]["result_preview"])
            self.assertIn("exit=0", finished[2]["result_preview"])

            # transcript: user + (assistant-toolcalls, tool) x3 + assistant final
            roles = [e["role"] for e in store.get_messages(session_id)]
            self.assertEqual(roles.count("tool"), 3)
            self.assertEqual(roles[-1], "assistant")

    def test_compaction_fires_mid_scenario_with_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            registry = build_fs_registry(root)
            long_payload = "x" * 4000

            gateway = MockGateway(
                [
                    # turn 1: write a long file, read it back (long tool result)
                    tool_reply("w1", "write_file", f'{{"path": "big.txt", "content": "{long_payload}"}}'),
                    tool_reply("w2", "read_file", '{"path": "big.txt"}'),
                    assistant_json_reply("записал и проверил"),
                    # compaction summarizer (fires before turn 2)
                    assistant_json_reply("СЖАТО: записали и проверили big.txt, содержание - длинное"),
                    # turn 2: short read of a small file
                    tool_reply("r1", "read_file", '{"path": "AGENTS.md"}'),
                    assistant_json_reply("Файлы на месте, продолжаем."),
                ]
            )
            store = InMemorySessionStore()
            session_id = store.create_session()
            runner = CoreAgentRunner(
                AgentLoop(gateway, registry, LoopConfig(max_iterations=6)),
                store,
                compactor=make_compactor(gateway, max_tokens=300, keep_recent=1),
            )

            list(runner.run(session_id, "создай big.txt"))
            events = list(runner.run(session_id, "проверь workspace"))
            self.assertEqual(events[-1]["type"], "run_finished")
            self.assertIn("продолжаем", events[-2]["text"])

            entries = store.get_messages(session_id)
            self.assertTrue(any(e["meta"].get("summary") for e in entries))
            self.assertTrue(any(SUMMARY_MARKER in e["content"] for e in entries))
            # the long tool result was compacted away entirely
            self.assertFalse(any(len(e["content"]) > 3000 for e in entries))


if __name__ == "__main__":
    unittest.main()
