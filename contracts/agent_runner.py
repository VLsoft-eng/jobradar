"""Agent runner contract (frozen, day 0).

Bridges interfaces (R2, H3: CLI / Telegram) and the agent core (R1, C1).
The interface layer drives the agent exclusively through ``AgentRunner``
and receives a stream of ``RunnerEvent`` to render to the user.

Event types and payload keys (payload values may hold domain objects
such as ``ChatMessage``):

- ``start``               {session_id, user_message}
- ``assistant_message``   {message: ChatMessage, iteration: int}
- ``tool_call_started``   {tool_call_id, name}
- ``tool_call_finished``  {tool_call_id, name, result: str, ok: bool}
- ``final_answer``        {text, iterations, prompt_tokens, completion_tokens}
- ``error``               {error_type, detail}

Implementation: ``agent_core.runner.CoreAgentRunner`` (R1).
Any change: separate ``[contract]`` commit + entry in ``contracts/CHANGELOG.md``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, Protocol

EVENT_START = "start"
EVENT_ASSISTANT_MESSAGE = "assistant_message"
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
        """Run one user turn: persist it, drive the loop, yield events.

        Implementations must persist every transcript message to the
        SessionStore as it appears, so other interfaces see the session.
        """
        ...
