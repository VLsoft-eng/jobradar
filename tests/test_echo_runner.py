"""H3: EchoRunner соблюдает контракт AgentRunner и пишет сессию."""

from __future__ import annotations

from platform_core.interfaces.echo_runner import EchoRunner
from platform_core.memory.session_store import SQLiteSessionStore


def test_events_and_session_entries(tmp_path):
    sessions = SQLiteSessionStore(tmp_path / "s.sqlite3")
    sid = sessions.create_session()
    events = list(EchoRunner(sessions).run(sid, "привет"))

    kinds = [e["type"] for e in events]
    assert kinds == ["tool_call_started", "tool_call_finished", "text_delta", "run_finished"]
    assert "".join(e["text"] for e in events if e["type"] == "text_delta") == "эхо: привет"

    entries = sessions.get_messages(sid)
    assert [e["role"] for e in entries] == ["user", "tool", "assistant"]
    assert entries[1]["meta"] == {"tool_name": "echo"}
