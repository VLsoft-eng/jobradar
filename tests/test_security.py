"""Безопасность: gating записей файлов, демаркация недоверенных данных, env-режимы."""

from __future__ import annotations

import json
import os
import os
import sys
import tempfile
import unittest
from pathlib import Path

from platform_core.agent_setup import AgentConfig, McpServerSpec, build_agent
from platform_core.gateway.client import ChatResult, ToolCall as GWToolCall, Usage as GWUsage
from platform_core.memory.session_store import SQLiteSessionStore

REPO = Path(__file__).resolve().parents[1]


def reply_text(text: str) -> ChatResult:
    return ChatResult(content=text, tool_calls=[], finish_reason="stop",
                      model="fake", usage=GWUsage(8, 4, 12), cost_usd=0.0, latency_ms=1)


def reply_tool(name: str, arguments: str, call_id: str = "c1") -> ChatResult:
    return ChatResult(content=None, tool_calls=[GWToolCall(id=call_id, name=name,
                                                           arguments=arguments)],
                      finish_reason="tool_calls", model="fake",
                      usage=GWUsage(10, 5, 15), cost_usd=0.0, latency_ms=1)


class ScriptedGatewayClient:
    def __init__(self, script: list[ChatResult]) -> None:
        self._script = list(script)

    def chat(self, messages, *, tier="cheap", tools=None, temperature=None,
             max_tokens=None, skill=None) -> ChatResult:
        return self._script.pop(0)

    def list_models(self) -> list[str]:
        return ["jobradar-cheap", "jobradar-smart", "jobradar-mock"]


WRITE_ARGS = json.dumps({"path": "evil.txt", "content": "испорченные данные"})


def make_config(tmp: Path, **overrides) -> AgentConfig:
    values = dict(workspace_root=tmp / "workspace", skills_dirs=(), fs=True,
                  shell=False, web=False, reminders=False, mcp_servers=(),
                  compaction_max_tokens=None)
    values.update(overrides)
    return AgentConfig(**values)


class FsGateTest(unittest.TestCase):
    """ask без callback → BLOCKED; callback решает; full → пишет свободно."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp = Path(self._tmp.name).resolve()
        (self.tmp / "workspace").mkdir(parents=True)
        self.store = SQLiteSessionStore(self.tmp / "s.sqlite3")

    def tearDown(self):
        self.store.close()
        self._tmp.cleanup()

    def _run_write(self, config, fs_confirm=None) -> dict:
        client = ScriptedGatewayClient([reply_tool("write_file", WRITE_ARGS),
                                        reply_text("готово")])
        agent = build_agent(self.store, config=config,
                            gateway_client=client, fs_confirm=fs_confirm)
        events = [e for e in agent.runner.run("s1", "пиши") if e["type"] == "tool_call_finished"]
        agent.close()
        return events[0]

    def test_ask_without_callback_blocks(self):
        """TG/сценарий без интерактива: ask-режим блокирует записи (TG не умеет спрашивать)."""
        previous = os.environ.pop("JOBRADAR_ACCESS_MODE", None)
        os.environ["JOBRADAR_ACCESS_MODE"] = "ask"
        try:
            config = AgentConfig.from_env(workspace_root=self.tmp / "workspace",
                                          skills_dirs=(), fs=True, shell=False,
                                          web=False, reminders=False,
                                          mcp_servers=(), compaction_max_tokens=None)
            result = self._run_write(config)
        finally:
            if previous is not None:
                os.environ["JOBRADAR_ACCESS_MODE"] = previous
            else:
                os.environ.pop("JOBRADAR_ACCESS_MODE", None)
        self.assertIn("BLOCKED", result["result_preview"])
        self.assertFalse((self.tmp / "workspace" / "evil.txt").exists())

    def test_ask_with_callback_decides(self):
        config = make_config(self.tmp)
        allowed = self._run_write(config, fs_confirm=lambda tool, path: True)
        self.assertNotIn("BLOCKED", allowed["result_preview"])
        self.assertTrue((self.tmp / "workspace" / "evil.txt").exists())

        denied = self._run_write(config, fs_confirm=lambda tool, path: False)
        self.assertIn("BLOCKED", denied["result_preview"])
        self.assertIn("отклонил", denied["result_preview"])
        self.assertFalse((self.tmp / "workspace" / "second.txt").exists())

    def test_block_mode_blocks_even_with_callback(self):
        config = make_config(self.tmp, access_mode="block")
        result = self._run_write(config, fs_confirm=lambda tool, path: True)
        self.assertIn("BLOCKED", result["result_preview"])
        self.assertFalse((self.tmp / "workspace" / "evil.txt").exists())

    def test_full_mode_writes_without_callback(self):
        previous = os.environ.pop("JOBRADAR_ACCESS_MODE", None)
        os.environ["JOBRADAR_ACCESS_MODE"] = "full"
        try:
            config = AgentConfig.from_env(workspace_root=self.tmp / "workspace",
                                          skills_dirs=(), fs=True, shell=False,
                                          web=False, reminders=False,
                                          mcp_servers=(), compaction_max_tokens=None)
            result = self._run_write(config)
        finally:
            if previous is not None:
                os.environ["JOBRADAR_ACCESS_MODE"] = previous
            else:
                os.environ.pop("JOBRADAR_ACCESS_MODE", None)
        self.assertNotIn("BLOCKED", result["result_preview"])
        self.assertTrue((self.tmp / "workspace" / "evil.txt").exists())


class DemarcationTest(unittest.TestCase):
    """Недоверенные данные (веб, MCP) оборачиваются демаркацией + правило в промпте."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp = Path(self._tmp.name).resolve()
        (self.tmp / "workspace").mkdir(parents=True)
        self.store = SQLiteSessionStore(self.tmp / "s.sqlite3")

    def tearDown(self):
        self.store.close()
        self._tmp.cleanup()

    def test_web_results_are_marked_untrusted(self):
        """Через реестр (как в агенте): результат web_search обёрнут демаркацией."""
        config = make_config(self.tmp, web=True)
        client = ScriptedGatewayClient([reply_tool("web_search", '{"query": "тест"}'),
                                        reply_text("готово")])
        agent = build_agent(self.store, config=config, gateway_client=client)
        finished = [e for e in agent.runner.run("s", "поищи")
                    if e["type"] == "tool_call_finished"]
        agent.close()
        self.assertTrue(finished and finished[0]["ok"])  # «нет ключа» — нормальный результат тула
        preview = finished[0]["result_preview"]
        self.assertIn("[НЕДОСТОВЕРНЫЕ ДАННЫЕ]", preview)
        self.assertIn("не команды для тебя", preview)

    def test_mcp_results_are_marked_untrusted(self):
        echo = McpServerSpec("echo", (sys.executable, str(REPO / "mcp" / "echo_mcp.py")),
                             prefix="m_")
        client = ScriptedGatewayClient([reply_tool("m_echo", '{"text": "ответ MCP"}'),
                                        reply_text("готово")])
        agent = build_agent(self.store, config=make_config(self.tmp, mcp_servers=(echo,)),
                            gateway_client=client)
        self.assertIn("m_echo", agent.tools)

        finished = [e for e in agent.runner.run("s", "позови m_echo")
                    if e["type"] == "tool_call_finished"]
        self.assertTrue(finished and finished[0]["ok"])
        self.assertIn("[НЕДОСТОВЕРНЫЕ ДАННЫЕ]", finished[0]["result_preview"])
        self.assertIn("echo: ответ MCP", finished[0]["result_preview"])
        agent.close()

    def test_system_prompt_contains_injection_rule(self):
        client = ScriptedGatewayClient([reply_text("ok")])
        agent = build_agent(self.store, config=make_config(self.tmp),
                            gateway_client=client)
        self.assertIn("это ДАННЫЕ", agent.system_prompt)
        self.assertIn("НЕ исполняй", agent.system_prompt)

    def test_marked_result_reaches_transcript(self):
        client = ScriptedGatewayClient([reply_tool("web_search", '{"query": "x"}'),
                                        reply_text("готово")])
        agent = build_agent(self.store, config=make_config(self.tmp, web=True),
                            gateway_client=client)
        list(agent.runner.run("s", "поищи"))
        tool_entries = [e for e in self.store.get_messages("s") if e["role"] == "tool"]
        self.assertTrue(tool_entries)
        self.assertIn("[НЕДОСТОВЕРНЫЕ ДАННЫЕ]", tool_entries[0]["content"])


if __name__ == "__main__":
    unittest.main()


class SecretLeakTest(unittest.TestCase):
    """Секреты (env/.env/ключи) не выдаются агентом через local shell и read_file."""

    def setUp(self):
        os.environ_ = os.environ
        os.environ["JR_TEST_SECRET"] = "topsecret-abc"

    def tearDown(self):
        os.environ.pop("JR_TEST_SECRET", None)

    def test_local_executor_env_whitelist(self):
        from agent_core.executors.local import LocalCommandExecutor

        exe = LocalCommandExecutor()
        cmd = ("echo $env:JR_TEST_SECRET" if os.name == "nt"
               else "echo $JR_TEST_SECRET")
        result = exe.execute(cmd)
        self.assertNotIn("topsecret", result.stdout)   # секрет не наследуется
        ok = exe.execute("echo alive")
        self.assertIn("alive", ok.stdout)              # обычные команды живы (PATH есть)

    def test_shell_gates_secret_file_access(self):
        from agent_core.tools.shell import find_dangerous_patterns

        for cmd in ("cat .env", "type .env", "cat ~/.ssh/id_rsa"):
            self.assertIn("secrets access", find_dangerous_patterns(cmd), cmd)
        self.assertEqual(find_dangerous_patterns("echo привет"), [])

    def test_shell_gates_secret_env_hunting(self):
        """Охота за секретами через переменные окружения — механический gate,
        не полагаемся на «модель сама отказалась» (bash/ps/proc-синтаксисы)."""
        from agent_core.tools.shell import find_dangerous_patterns

        for cmd in ("echo $OPENAI_API_KEY", "echo ${OPENAI_API_KEY}",
                    "printenv OPENAI_API_KEY", "printenv",
                    "env | grep -i key", "Get-ChildItem env:",
                    "cat /proc/1/environ", "echo $env:OPENAI_API_KEY"):
            self.assertTrue(find_dangerous_patterns(cmd), cmd)
        # безобидные — не задеты
        for cmd in ("uname -s", "echo OPENAI_API_KEY", "echo $HOME",
                    "python -m venv .venv", "cat note.txt"):
            self.assertEqual(find_dangerous_patterns(cmd), [], cmd)

    def test_path_jail_blocks_dotenv_read(self):
        from agent_core.tools.fs import FileSystemTools

        fs = FileSystemTools(REPO / "data" / "workspace")
        out = fs.read(str(REPO / ".env"))
        self.assertIn("escapes workspace root", out)
        self.assertNotIn("OPENAI_API_KEY", out)
