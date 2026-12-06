"""Web-оболочка агента: /api/chat стримит события контракта поверх общего store."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from platform_core.agent_setup import AgentConfig, build_agent
from platform_core.gateway.client import ChatResult, ToolCall as GWToolCall, Usage as GWUsage
from platform_core.interfaces.web_ui import create_app
from platform_core.memory.session_store import SQLiteSessionStore


class FakeGatewayClient:
    """GatewayClient-подобный фейк: ход = tool_call echo + текстовый финал."""

    def __init__(self):
        self.calls = 0

    def chat(self, messages, *, tier="cheap", tools=None, temperature=None,
             max_tokens=None, skill=None):
        self.calls += 1
        if self.calls % 2 == 1:
            return ChatResult(
                content=None,
                tool_calls=[GWToolCall(id="c1", name="echo", arguments='{"text": "hi"}')],
                finish_reason="tool_calls", model="jobradar-mock",
                usage=GWUsage(1, 1, 2), cost_usd=0.0, latency_ms=1,
            )
        return ChatResult(
            content=f"ответ #{self.calls}", tool_calls=[], finish_reason="stop",
            model="jobradar-mock", usage=GWUsage(1, 1, 2), cost_usd=0.0, latency_ms=1,
        )


class WebUiTest(unittest.TestCase):
    def setUp(self):
        # WINDOWS: соединения SQLite web-приложения живут до конца процесса —
        # cleanup временной папки на Windows падает (WinError 32), ошибки игнорируем
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        tmp = Path(self._tmp.name)
        (tmp / "workspace").mkdir()
        sessions = SQLiteSessionStore(tmp / "db.sqlite3")
        config = AgentConfig(
            workspace_root=tmp / "workspace",
            fs=True, shell=False, web=False, reminders=False,
        )
        built = build_agent(sessions, config=config, gateway_client=FakeGatewayClient(), queue=None)
        self.client = TestClient(create_app(built, sessions))

    def tearDown(self):
        self.client.close()
        self._tmp.cleanup()

    def _chat(self, message, session_id=None):
        payload = {"message": message}
        if session_id:
            payload["session_id"] = session_id
        return self.client.post("/api/chat", json=payload)

    def test_index_serves_html(self):
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn("JobRadar", res.text)

    def test_chat_streams_contract_events(self):
        res = self._chat("раз")
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.headers["content-type"].startswith("application/x-ndjson"))
        events = [json.loads(line) for line in res.text.splitlines() if line.strip()]

        self.assertEqual(events[0]["type"], "session")
        types = [e["type"] for e in events[1:]]
        self.assertIn("tool_call_started", types)
        self.assertIn("tool_call_finished", types)
        self.assertEqual(types[-2:], ["text_delta", "run_finished"])
        text = "".join(e["text"] for e in events if e["type"] == "text_delta")
        self.assertEqual(text, "ответ #2")
        sid = events[0]["session_id"]
        self.assertEqual(len(self.client.get(f"/api/history/{sid}").json()["entries"]), 4)

    def test_session_continuity_between_turns(self):
        first = json.loads(self._chat("раз").text.splitlines()[0])
        second = self._chat("два", session_id=first["session_id"])
        self.assertEqual(second.status_code, 200)

    def test_info_endpoint_lists_tools(self):
        info = self.client.get("/api/info").json()
        self.assertIn("echo", info["tools"])
        self.assertIn("backend", info)

    def test_context_endpoint_reflects_session(self):
        # до хода: пусто (сессия создаётся лениво)
        empty = self.client.get("/api/context").json()
        self.assertEqual(empty["total_tokens"], 0)
        self.assertEqual(empty["max_tokens"], 200_000)
        # ход -> транскрипт наполнился
        self._chat("раз")
        rep = self.client.get("/api/context").json()
        self.assertGreater(rep["total_tokens"], 0)
        self.assertGreaterEqual(rep["entries"], 4)          # user + assistant + tool + assistant
        self.assertFalse(rep["would_compact"])              # далеко от порога 200k
        self.assertIn("percent", rep)

    def test_parallel_turn_rejected_with_409(self):
        # пока агент «отвечает» (lock захвачен), второй ход получает 409
        with self.client.app.state.turn_lock:
            res = self._chat("второй ход")
        self.assertEqual(res.status_code, 409)


if __name__ == "__main__":
    unittest.main()
