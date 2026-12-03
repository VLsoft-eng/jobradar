"""In-memory SessionStore (dev/test implementation, R1).

Per §11.0: R1 ships an in-memory/file implementation against the frozen
contract; R2 provides the production SQLite store (ticket H2). Swapping
is a config change, not a code change.
"""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from contracts.llm import ChatMessage
from contracts.session_store import SessionInfo, SessionStore


@dataclass
class _Session:
    messages: List[ChatMessage] = field(default_factory=list)
    metadata: Dict[str, str] = field(default_factory=dict)


class InMemorySessionStore(SessionStore):
    """Thread-safe volatile store (lost on restart - dev only)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sessions: Dict[str, _Session] = {}

    def create_session(
        self, session_id: Optional[str] = None, metadata: Optional[Dict[str, str]] = None
    ) -> str:
        with self._lock:
            sid = session_id or uuid.uuid4().hex
            if sid in self._sessions:
                raise ValueError(f"session '{sid}' already exists")
            self._sessions[sid] = _Session(metadata=dict(metadata or {}))
            return sid

    def append_message(self, session_id: str, message: ChatMessage) -> None:
        with self._lock:
            self._require(session_id).messages.append(message)

    def get_messages(self, session_id: str, limit: Optional[int] = None) -> List[ChatMessage]:
        with self._lock:
            messages = self._require(session_id).messages
            if limit is None:
                return list(messages)
            return list(messages[-int(limit):]) if limit > 0 else []

    def replace_messages(self, session_id: str, messages: List[ChatMessage]) -> None:
        with self._lock:
            self._require(session_id).messages = list(messages)

    def list_sessions(self) -> List[SessionInfo]:
        with self._lock:
            return [
                SessionInfo(
                    session_id=sid,
                    message_count=len(session.messages),
                    metadata=dict(session.metadata),
                )
                for sid, session in self._sessions.items()
            ]

    def get_metadata(self, session_id: str) -> Dict[str, str]:
        with self._lock:
            return dict(self._require(session_id).metadata)

    def set_metadata(self, session_id: str, metadata: Dict[str, str]) -> None:
        with self._lock:
            self._require(session_id).metadata.update(metadata)

    def _require(self, session_id: str) -> _Session:
        session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"unknown session '{session_id}'")
        return session
