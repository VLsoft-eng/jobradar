"""EchoRunner — заглушка AgentRunner (контракт contracts/agent_runner.md, §11.0).

Скриптовый прогон: эхо ввода через один фейковый тул — H3 строится на нём до
слияния C1 (настоящий цикл подключается конфигом/флагом, код H3 не меняется).
Записи (user/assistant/tool) пишет сам — интерфейсы хранилище не трогают.
"""

from __future__ import annotations

import json
from typing import Any, Iterator

from platform_core.memory.session_store import SQLiteSessionStore


class EchoRunner:
    def __init__(self, sessions: SQLiteSessionStore) -> None:
        self.sessions = sessions

    def run(self, session_id: str, user_input: str) -> Iterator[dict[str, Any]]:
        self.sessions.append(session_id, "user", user_input)
        arguments = json.dumps({"text": user_input}, ensure_ascii=False)
        yield {"type": "tool_call_started", "call_id": "echo-1", "name": "echo", "arguments": arguments}
        self.sessions.append(session_id, "tool", f"echo ok: {user_input}", meta={"tool_name": "echo"})
        yield {"type": "tool_call_finished", "call_id": "echo-1", "name": "echo",
               "result_preview": "ok", "ok": True}
        answer = f"эхо: {user_input}"
        yield {"type": "text_delta", "text": answer}
        self.sessions.append(session_id, "assistant", answer)
        yield {"type": "run_finished", "usage": {"prompt_tokens": 0, "completion_tokens": 0,
                                                 "total_tokens": 0}, "cost_usd": 0.0}
