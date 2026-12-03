"""Session store contract (frozen, day 0).

Short-term memory: persisted chat transcripts keyed by session id,
shared by all interfaces (CLI, Telegram) and the agent runner.

Implementations:
- R1 (dev/test): ``agent_core.memory.in_memory.InMemorySessionStore``
- R2 (prod, ticket H2): SQLite in ``platform/``

Consumers: ``AgentRunner`` (R1, C1) and interface layer (R2, H3).
"Начатое в TG продолжается в CLI" = both interfaces talk to one store.

Any change: separate ``[contract]`` commit + entry in ``contracts/CHANGELOG.md``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from contracts.llm import ChatMessage


@dataclass
class SessionInfo:
    session_id: str
    message_count: int
    metadata: Dict[str, str] = field(default_factory=dict)


class SessionStore:
    """Transcript storage. Synchronous API; implementations may add locking.

    Concurrency note: CLI and TG callbacks may hit the same session from
    different threads, implementations are expected to be thread-safe.
    """

    def create_session(
        self, session_id: Optional[str] = None, metadata: Optional[Dict[str, str]] = None
    ) -> str:
        """Create a session, return its id (generate one if not given)."""
        raise NotImplementedError

    def append_message(self, session_id: str, message: ChatMessage) -> None:
        raise NotImplementedError

    def get_messages(self, session_id: str, limit: Optional[int] = None) -> List[ChatMessage]:
        """Transcript in insertion order; ``limit`` = last N messages."""
        raise NotImplementedError

    def replace_messages(self, session_id: str, messages: List[ChatMessage]) -> None:
        """Atomically replace the transcript (used by compaction, C5)."""
        raise NotImplementedError

    def list_sessions(self) -> List[SessionInfo]:
        raise NotImplementedError

    def get_metadata(self, session_id: str) -> Dict[str, str]:
        raise NotImplementedError

    def set_metadata(self, session_id: str, metadata: Dict[str, str]) -> None:
        """Merge ``metadata`` into existing session metadata."""
        raise NotImplementedError
