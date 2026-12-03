"""Agent runner contract (frozen day 0, canonical v1.2).

Bridges interfaces (R2, H3: CLI / Telegram) and the agent core (R1, C1).
The interface layer drives the agent exclusively through ``AgentRunner``
and receives a stream of dict events to render. The runner itself persists
the transcript to the SessionStore - interfaces never write storage.

Event types and payload keys (plain dicts, JSON-friendly):

- ``tool_call_started``   {call_id, name, arguments: str}
- ``tool_call_finished``  {call_id, name, result_preview: str, ok: bool}
- ``text_delta``          {text: str}                     (concatenation = full text)
- ``run_finished``        {usage: {prompt_tokens, completion_tokens, total_tokens},
                           cost_usd: float | None}
- ``error``               {message: str, error_type: str}  (ends the stream)
- ``start``               {session_id, user_message}       (optional)

Interfaces must tolerate unknown event types.
Reference implementation: ``agent_core.runner.CoreAgentRunner`` (R1);
stub: ``platform_core.interfaces.echo_runner.EchoRunner`` (R2, until C1 merge).

v1.2: canonical event names/shapes restored to day-0 v1.0 (dict events with
``call_id``/``run_finished``, implemented by H3 and EchoRunner); RunnerEvent
dataclass dropped - plain dicts are the contract.

Any change: separate ``[contract]`` commit + entry in ``contracts/CHANGELOG.md``.
"""
from __future__ import annotations

from typing import Any, Dict, Iterator, Protocol, runtime_checkable

EVENT_START = "start"
EVENT_TEXT_DELTA = "text_delta"
EVENT_TOOL_CALL_STARTED = "tool_call_started"
EVENT_TOOL_CALL_FINISHED = "tool_call_finished"
EVENT_RUN_FINISHED = "run_finished"
EVENT_ERROR = "error"


@runtime_checkable
class AgentRunner(Protocol):
    def run(self, session_id: str, user_message: str) -> Iterator[Dict[str, Any]]:
        """Run one user turn (possibly many loop iterations inside).

        Implementations must persist every transcript entry to the
        SessionStore as it appears ("начатое в TG продолжается в CLI").
        One run = one thread/task; parallel runs of different sessions
        are allowed. User interrupt (Ctrl+C) propagates as an exception.
        """
        ...
