"""Session store contract (frozen day 0, canonical v1.2).

Short-term memory: persisted chat transcripts keyed by session id,
shared by all interfaces (CLI, Telegram) and the agent runner.
Entries are plain dicts (JSON-friendly), see ``contracts/session_store.md``.

Implementations:
- R2 (prod, ticket H2): ``platform_core.memory.session_store.SQLiteSessionStore``
- R1 (dev/test): ``agent_core.memory.in_memory.InMemorySessionStore``

Consumers: ``AgentRunner`` (persists the transcript) and interface layer (H3).

Any change: separate ``[contract]`` commit + entry in ``contracts/CHANGELOG.md``.
v1.2: canonical API restored to the day-0 v1.0 dict interface implemented by
H2/H3 (typed ChatMessage layer moved inside agent_core loop, see ``llm.py``
helpers ``message_to_entry``/``entry_to_message``); added ``replace_messages``
(compaction entry point, C5) and ``close()``.
"""
from __future__ import annotations

from typing import Any, Dict, Iterator, List, Optional, Protocol, runtime_checkable

#: shape of one transcript entry: {"ts": float, "role": str, "content": str, "meta": dict}
Entry = Dict[str, Any]


@runtime_checkable
class SessionStore(Protocol):
    """Transcript storage. Synchronous; implementations are thread-safe."""

    def create_session(self, meta: Optional[Dict[str, Any]] = None) -> str:
        """Create a session, return a new opaque session id."""
        ...

    def append(
        self,
        session_id: str,
        role: str,
        content: str,
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Add one entry; role is system|user|assistant|tool; meta is free-form."""
        ...

    def get_messages(self, session_id: str, limit: Optional[int] = None) -> List[Entry]:
        """Entries in insertion order; ``limit`` = last N entries."""
        ...

    def replace_messages(self, session_id: str, entries: List[Entry]) -> None:
        """Atomically replace the transcript (compaction entry point, C5)."""
        ...

    def list_sessions(self) -> List[Dict[str, Any]]:
        """``[{"session_id", "created_ts", "meta"}]``, newest first."""
        ...

    def close(self) -> None:
        """Release resources (file/db handles); safe to call on in-memory store."""
        ...


def entries_to_wire(entries: Iterator[Entry]) -> Iterator[Entry]:
    """Pass-through helper documenting the entry shape for implementers."""
    for entry in entries:
        yield {
            "ts": float(entry.get("ts", 0.0)),
            "role": str(entry.get("role", "")),
            "content": str(entry.get("content", "")),
            "meta": dict(entry.get("meta") or {}),
        }
