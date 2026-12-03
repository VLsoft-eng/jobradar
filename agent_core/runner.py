"""AgentRunner implementation (ticket C1; consumer - interfaces H3).

Implements the frozen ``contracts.agent_runner`` protocol (v1.2, dict events):
persists every transcript entry to the SessionStore as it appears, so a
session started in Telegram continues in CLI (shared memory). Works with
any SessionStore implementation (R2 SQLite or R1 in-memory).
"""
from __future__ import annotations

from typing import Any, Dict, Iterator

from contracts.llm import entry_to_message

from agent_core.loop import AgentLoop, LoopLimitExceeded


class CoreAgentRunner:
    def __init__(self, loop: AgentLoop, sessions, compactor=None) -> None:
        self.loop = loop
        self.sessions = sessions
        self.compactor = compactor  # callable(store, session_id) -> stats | None (C5)

    def run(self, session_id: str, user_text: str) -> Iterator[Dict[str, Any]]:
        if self.compactor is not None:
            self.compactor(self.sessions, session_id)
        history_entries = self.sessions.get_messages(session_id)
        self.sessions.append(session_id, "user", user_text)

        history = []
        for entry in history_entries:
            message = entry_to_message(entry)
            if message.role == "tool" and message.tool_call_id is None:
                # orphan tool entry (no assistant tool_calls before it, e.g.
                # written by the echo stub) - not replayable to the API
                continue
            history.append(message)

        try:
            for event in self.loop.run_iter(history, user_text):
                kind = event.get("type")
                if kind == "_assistant_entry":
                    entry = event["entry"]
                    self.sessions.append(
                        session_id, entry["role"], entry["content"], entry["meta"]
                    )
                    continue
                if kind == "tool_call_finished":
                    self.sessions.append(
                        session_id,
                        "tool",
                        event["result_preview"],
                        meta={"tool_name": event["name"], "tool_call_id": event["call_id"]},
                    )
                elif kind == "text_delta":
                    self.sessions.append(session_id, "assistant", event["text"])
                yield event
        except LoopLimitExceeded:
            pass  # the loop already yielded an error event before raising
        except Exception as exc:  # noqa: BLE001 - report, never crash the interface
            yield {"type": "error", "message": str(exc), "error_type": type(exc).__name__}
