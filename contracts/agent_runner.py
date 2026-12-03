"""Agent runner contract (frozen, day 0).

Bridges interfaces (R2, H3: CLI / Telegram) and the agent core (R1, C1).
The interface layer drives the agent exclusively through ``AgentRunner``
and receives a stream of ``RunnerEvent`` to render to the user.

Event types and payload keys (v1.1; payload values may hold domain objects
such as ``ChatMessage``):

- ``start``               {session_id, user_message}
- ``assistant_message``   {message: ChatMessage, iteration: int}
- ``tool_call_started``   {tool_call_id, name, arguments: str}
- ``tool_call_finished``  {tool_call_id, name, result: str, ok: bool}
- ``final_answer``        {text, iterations, prompt_tokens, completion_tokens}
- ``error``               {message: str, error_type: str}
- ``text_delta``          {text: str}   -- reserved for streaming (not emitted yet)

v1.0 (agent_runner.md, R2) -> v1.1 mapping: ``run_finished`` -> ``final_answer``,
``call_id`` -> ``tool_call_id``, ``result_preview`` -> ``result``.
Interfaces must tolerate unknown event types.

Implementation: ``agent_core.runner.CoreAgentRunner`` (R1).
Any change: separate ``[contract]`` commit + entry in ``contracts/CHANGELOG.md``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, Protocol

EVENT_START = "start"
EVENT_ASSISTANT_MESSAGE = "assistant_message"
EVENT_TEXT_DELTA = "text_delta"  # reserved for streaming
EVENT_TOOL_CALL_STARTED = "tool_call_started"
EVENT_TOOL_CALL_FINISHED = "tool_call_finished"
EVENT_FINAL_ANSWER = "final_answer"
EVENT_ERROR = "error"


@dataclass
class RunnerEvent:
    type: str
    payload: Dict[str, Any] = field(default_factory=dict)


class AgentRunner(Protocol):
    def run(self, session_id: str, user_message: str) -> Iterator[RunnerEvent]:
        """Run one user turn (possibly many loop iterations inside).

        Implementations must persist every transcript message to the
        SessionStore as it appears, so other interfaces see the session
        ("начатое в TG продолжается в CLI"). One run = one thread/task;
        parallel runs of different sessions are allowed. User interrupt
        (e.g. Ctrl+C) propagates as an exception - implementation cleans up.
        """
        ...
