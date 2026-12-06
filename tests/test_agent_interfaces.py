"""CLI/TG в agent-режиме: настоящий цикл через шлюз, подтверждения, каналы доставки.

Живой прогон интерфейсов против мок-шлюза (контракт gateway v1.3: ход =
tool_call echo + финальная фраза) — без сети и ключей.
"""

from __future__ import annotations
import contextlib

import io
import itertools
import unittest
from pathlib import Path

from platform_core.agent_setup import AgentConfig
from platform_core.gateway.client import ChatResult, GatewayError
from platform_core.gateway.client import ToolCall as GWToolCall
from platform_core.gateway.client import Usage as GWUsage
from platform_core.interfaces.cli import describe_gateway, make_cli_confirm, run_repl
from platform_core.interfaces.tg_bot import Incoming, _handle, split_message
from platform_core.observability.tracing import Tracer, last_trace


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


def agent_config(tmp: Path) -> AgentConfig:
    return AgentConfig(workspace_root=tmp / "workspace", skills_dirs=(), fs=True,
                       shell=False, web=False, reminders=False, mcp_servers=(),
                       compaction_max_tokens=None)


class CliAgentModeTest(unittest.TestCase):
    def setUp(self):
        import tempfile

        # SQLite-соединения в тестах могут переживать tearDown — не падаем на Windows
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        workspace = self.tmp / "workspace"
        workspace.mkdir(parents=True)
        (workspace / "note.txt").write_text("заметка", encoding="utf-8")
        self.db = self.tmp / "jobradar.sqlite3"

    def tearDown(self):
        # cleanup errors are ignored: SQLite connections may outlive the test (Windows)
        with contextlib.suppress(OSError):
            self._tmp.cleanup()

    def test_agent_turn_prints_tool_events_and_answer(self):
        out = io.StringIO()
        lines = iter(["что в note.txt?", "/tools", "/exit"])
        run_repl(
            self.db,
            agent_config=agent_config(self.tmp),
            gateway_client=ScriptedGatewayClient([
                reply_tool("read_file", '{"path": "note.txt"}'),
                reply_text("в файле: заметка"),
            ]),
            input_fn=lambda _: next(lines),
            out=out,
            tracer=Tracer(self.tmp / "trace.jsonl"),
        )
        text = out.getvalue()
        self.assertIn("[тул] read_file", text)
        self.assertIn("в файле: заметка", text)
        # вывод /tools: строка со списком тулов реестра (по алфавиту)
        self.assertIn("\n  echo, edit_file, list_dir, read_file, write_file", text)
        # трасса прогона записана (H5 end-to-end)
        trace = last_trace(self.tmp / "trace.jsonl")
        self.assertTrue(any(e["name"] == "tool:read_file" for e in trace))

    def test_session_survives_repl_restart(self):
        common = dict(agent_config=agent_config(self.tmp),
                      gateway_client=ScriptedGatewayClient([reply_text("первый ответ")]))
        out1 = io.StringIO()
        lines1 = iter(["первый вопрос", "/exit"])
        run_repl(self.db, input_fn=lambda _: next(lines1), out=out1, **common)

        out2 = io.StringIO()
        lines2 = iter(["/history", "/exit"])
        run_repl(self.db, input_fn=lambda _: next(lines2), out=out2, **common)
        self.assertIn("[user] первый вопрос", out2.getvalue())
        self.assertIn("[assistant] первый ответ", out2.getvalue())

    def test_confirm_gate_allows_and_denies(self):
        answers = itertools.cycle(["y", "n"])
        confirm = make_cli_confirm(lambda _: next(answers), io.StringIO())
        self.assertTrue(confirm("shutdown now", ["power"]))
        self.assertFalse(confirm("shutdown now", ["power"]))

    def test_gateway_down_banner(self):
        class DownClient:
            def list_models(self):
                raise GatewayError(0, "шлюз недоступен: connection refused")

        text = describe_gateway(DownClient())
        self.assertIn("НЕДОСТУПЕН", text)
        self.assertIn("run_gateway --mock", text)

    def test_mock_gateway_banner(self):
        text = describe_gateway(ScriptedGatewayClient([]))
        self.assertIn("МОК-режим", text)


class _Runner:
    """Скриптовый runner-заглушка для _handle (контракт AgentRunner)."""

    def __init__(self, events=None, exc: Exception | None = None) -> None:
        self._events = events or []
        self._exc = exc

    def run(self, session_id: str, user_input: str):
        yield from self._events
        if self._exc is not None:
            raise self._exc


class _Transport:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []

    def send_message(self, chat_id: int, text: str) -> None:
        self.sent.append((chat_id, text))


class TgAgentTest(unittest.TestCase):
    def test_error_event_becomes_message_not_silence(self):
        transport = _Transport()
        runner = _Runner(events=[{"type": "error", "message": "шлюз недоступен"}])
        _handle(runner, transport, "sess", Incoming(chat_id=1, text="привет", update_id=1))
        self.assertEqual(len(transport.sent), 1)
        self.assertIn("шлюз недоступен", transport.sent[0][1])

    def test_runner_exception_becomes_message(self):
        transport = _Transport()
        _handle(_Runner(exc=RuntimeError("boom")), transport, "sess",
                Incoming(chat_id=2, text="x", update_id=2))
        self.assertIn("не удалось обработать", transport.sent[0][1])

    def test_split_message_respects_limit_and_keeps_content(self):
        text = "\n".join(f"строка {i} с текстом" for i in range(500))
        chunks = split_message(text)
        self.assertTrue(all(len(c) <= 4096 for c in chunks))
        self.assertEqual("".join(chunks), text)
        self.assertEqual(split_message("короткий"), ["короткий"])

    def test_split_message_cuts_long_line(self):
        chunks = split_message("ж" * 9000)
        self.assertTrue(all(len(c) <= 4096 for c in chunks))
        self.assertEqual(sum(len(c) for c in chunks), 9000)


if __name__ == "__main__":
    unittest.main()
