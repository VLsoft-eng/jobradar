"""Сборка агента (platform_core.agent_setup): тулы, скиллы, MCP, цикл через шлюз."""

from __future__ import annotations
import contextlib

import sys
import unittest
from pathlib import Path

from platform_core.agent_setup import (
    AgentConfig,
    McpServerSpec,
    build_agent,
    default_mcp_servers,
)
from platform_core.gateway.client import ChatResult
from platform_core.gateway.client import ToolCall as GWToolCall
from platform_core.gateway.client import Usage as GWUsage


def reply_text(text: str) -> ChatResult:
    return ChatResult(content=text, tool_calls=[], finish_reason="stop",
                      model="fake", usage=GWUsage(8, 4, 12), cost_usd=0.0, latency_ms=1)


def reply_tool(name: str, arguments: str, call_id: str = "c1") -> ChatResult:
    return ChatResult(content=None, tool_calls=[GWToolCall(id=call_id, name=name,
                                                           arguments=arguments)],
                      finish_reason="tool_calls", model="fake",
                      usage=GWUsage(10, 5, 15), cost_usd=0.0, latency_ms=1)


class ScriptedGatewayClient:
    """Duck-typed GatewayClient: выдаёт заготовленные ChatResult по очереди."""

    def __init__(self, script: list[ChatResult]) -> None:
        self._script = list(script)
        self.calls: list[dict] = []

    def chat(self, messages, *, tier="cheap", tools=None, temperature=None,
             max_tokens=None, skill=None) -> ChatResult:
        self.calls.append({"messages": messages, "tools": tools, "tier": tier})
        return self._script.pop(0)

    def list_models(self) -> list[str]:
        return ["jobradar-mock"]


def make_config(tmp: Path, **overrides) -> AgentConfig:
    values = dict(workspace_root=tmp / "workspace", skills_dirs=(tmp / "workspace" / "skills",),
                  fs=True, shell=False, web=False, reminders=False, mcp_servers=(),
                  compaction_max_tokens=None)
    values.update(overrides)
    return AgentConfig(**values)


class BuildAgentTest(unittest.TestCase):
    def setUp(self):
        import tempfile

        # SQLite-соединения в тестах могут переживать tearDown — не падаем на Windows
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        workspace = self.tmp / "workspace"
        workspace.mkdir(parents=True)
        (workspace / "note.txt").write_text("заметка", encoding="utf-8")

    def tearDown(self):
        # cleanup errors are ignored: SQLite connections may outlive the test (Windows)
        with contextlib.suppress(OSError):
            self._tmp.cleanup()

    def test_tool_call_round_trip_through_registry_and_fs(self):
        from platform_core.memory.session_store import SQLiteSessionStore

        sessions_store = SQLiteSessionStore(self.tmp / "s.sqlite3")
        client = ScriptedGatewayClient([
            reply_tool("read_file", '{"path": "note.txt"}'),
            reply_text("в файле: заметка"),
        ])
        agent = build_agent(sessions_store, config=make_config(self.tmp),
                            gateway_client=client)

        self.assertIn("read_file", agent.tools)
        self.assertIn("echo", agent.tools)
        events = list(agent.runner.run("sess1", "что в note.txt?"))
        kinds = [e["type"] for e in events]
        self.assertEqual(kinds, ["tool_call_started", "tool_call_finished",
                                 "text_delta", "run_finished"])
        finished = events[1]
        self.assertTrue(finished["ok"])
        self.assertIn("заметка", finished["result_preview"])
        usage = events[3]["usage"]
        self.assertEqual(usage["total_tokens"], 27)  # 15 (tool call) + 12 (final)

        entries = sessions_store.get_messages("sess1")
        self.assertEqual([e["role"] for e in entries],
                         ["user", "assistant", "tool", "assistant"])

    def test_unknown_tool_is_reported_not_raised(self):
        from platform_core.memory.session_store import SQLiteSessionStore

        store = SQLiteSessionStore(self.tmp / "s.sqlite3")
        client = ScriptedGatewayClient([
            reply_tool("no_such_tool", "{}"),
            reply_text("ок, тул не найден"),
        ])
        agent = build_agent(store, config=make_config(self.tmp), gateway_client=client)
        events = list(agent.runner.run("s", "x"))
        self.assertFalse(events[1]["ok"])
        self.assertIn("unknown tool", events[1]["result_preview"])

    def test_reminders_tool_registered_with_queue_and_skills_discovered(self):
        from platform_core.interfaces.task_queue import TaskQueue
        from platform_core.memory.session_store import SQLiteSessionStore

        skills_dir = self.tmp / "workspace" / "skills" / "demo"
        skills_dir.mkdir(parents=True)
        (skills_dir / "SKILL.md").write_text(
            "---\nname: demo\ndescription: демо-скилл\n---\nшаги", encoding="utf-8")

        store = SQLiteSessionStore(self.tmp / "s.sqlite3")
        queue = TaskQueue(self.tmp / "q.sqlite3")
        client = ScriptedGatewayClient([reply_text("ok")])
        agent = build_agent(store, config=make_config(self.tmp, reminders=True),
                            gateway_client=client, queue=queue)

        self.assertIn("set_reminder", agent.tools)
        self.assertIn("load_skill", agent.tools)
        self.assertEqual(agent.skills, ["demo"])

    def test_shell_backend_from_config(self):
        from platform_core.memory.session_store import SQLiteSessionStore

        store = SQLiteSessionStore(self.tmp / "s.sqlite3")
        client = ScriptedGatewayClient([reply_text("ok")])
        agent = build_agent(store, config=make_config(self.tmp, shell=True),
                            gateway_client=client)
        self.assertEqual(agent.backend, "local")

        agent = build_agent(store, config=make_config(self.tmp, shell=True,
                                                      executor_backend="docker"),
                            gateway_client=client)
        self.assertEqual(agent.backend, "docker")
        agent.close()

    def test_mcp_server_failure_does_not_break_build(self):
        from platform_core.memory.session_store import SQLiteSessionStore

        store = SQLiteSessionStore(self.tmp / "s.sqlite3")
        client = ScriptedGatewayClient([reply_text("ok")])
        bad = McpServerSpec("bad", (sys.executable, "-c", "import sys; sys.exit(3)"))
        agent = build_agent(store, config=make_config(self.tmp, mcp_servers=(bad,)),
                            gateway_client=client)
        self.assertIn("bad", agent.mcp_failed)
        self.assertEqual(agent.mcp_attached, [])
        self.assertIn("bad", agent.describe())

    def test_default_mcp_servers_cal_requires_caldav_url(self):
        import os

        previous = os.environ.pop("CALDAV_URL", None)
        try:
            names = [s.name for s in default_mcp_servers()]
            self.assertNotIn("cal", names)
            os.environ["CALDAV_URL"] = "http://x"
            names = [s.name for s in default_mcp_servers()]
            self.assertIn("cal", names)
        finally:
            if previous is not None:
                os.environ["CALDAV_URL"] = previous
            else:
                os.environ.pop("CALDAV_URL", None)


if __name__ == "__main__":
    unittest.main()
