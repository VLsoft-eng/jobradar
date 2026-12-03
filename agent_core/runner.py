"""AgentRunner implementation (ticket C1; consumer - interfaces H3).

Implements the frozen ``contracts.agent_runner.AgentRunner`` protocol:
persists every transcript message to the SessionStore as it appears,
so a session started in Telegram continues in CLI (shared memory).
"""
from __future__ import annotations

from typing import Iterator

from contracts.agent_runner import (
    EVENT_ASSISTANT_MESSAGE,
    EVENT_ERROR,
    EVENT_START,
    EVENT_TOOL_CALL_FINISHED,
    RunnerEvent,
)
from contracts.llm import tool_result_message, user_message
from contracts.session_store import SessionStore

from agent_core.loop import AgentLoop, LoopLimitExceeded


class CoreAgentRunner:
    def __init__(self, loop: AgentLoop, store: SessionStore) -> None:
        self.loop = loop
        self.store = store

    def run(self, session_id: str, user_text: str) -> Iterator[RunnerEvent]:
        yield RunnerEvent(EVENT_START, {"session_id": session_id, "user_message": user_text})
        history = self.store.get_messages(session_id)
        self.store.append_message(session_id, user_message(user_text))
        try:
            for event in self.loop.run_iter(history, user_text):
                if event.type == EVENT_ASSISTANT_MESSAGE:
                    self.store.append_message(session_id, event.payload["message"])
                elif event.type == EVENT_TOOL_CALL_FINISHED:
                    self.store.append_message(
                        session_id,
                        tool_result_message(event.payload["tool_call_id"], event.payload["result"]),
                    )
                yield event
        except LoopLimitExceeded:
            pass  # the loop already yielded an error event before raising
        except Exception as exc:  # noqa: BLE001 - report, never crash the interface
            yield RunnerEvent(
                EVENT_ERROR, {"message": str(exc), "error_type": type(exc).__name__}
            )
