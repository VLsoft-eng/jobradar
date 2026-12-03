"""In-memory SessionStore (dev/test implementation, R1).

Canonical v1.2 dict API (contracts/session_store.py): entries are
``{"ts", "role", "content", "meta"}`` dicts, same shape as the production
SQLiteSessionStore (R2, H2) - swapping is a config change, not a code change.
Volatile: data is lost on restart, dev/test only.
"""
from __future__ import annotations

import threading
import time
import uuid
from typing import Any, Dict, List, Optional


class InMemorySessionStore:
    """Thread-safe volatile store implementing contracts/session_store.py."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # sid -> {"meta": dict, "created_ts": float, "entries": list[dict]}
        self._sessions: Dict[str, Dict[str, Any]] = {}

    def create_session(self, meta: Optional[Dict[str, Any]] = None) -> str:
        with self._lock:
            session_id = uuid.uuid4().hex
            self._sessions[session_id] = {
                "meta": dict(meta or {}),
                "created_ts": time.time(),
                "entries": [],
            }
            return session_id

    def append(
        self,
        session_id: str,
        role: str,
        content: str,
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        with self._lock:
            session = self._require(session_id)
            session["entries"].append(
                {
                    "ts": time.time(),
                    "role": role,
                    "content": str(content or ""),
                    "meta": dict(meta or {}),
                }
            )

    def get_messages(self, session_id: str, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        with self._lock:
            entries = self._require(session_id)["entries"]
            selected = entries if limit is None else entries[-int(limit):]
            return [dict(entry) for entry in selected]

    def replace_messages(self, session_id: str, entries: List[Dict[str, Any]]) -> None:
        with self._lock:
            session = self._require(session_id)
            session["entries"] = [
                {
                    "ts": float(entry.get("ts") or time.time()),
                    "role": str(entry.get("role", "")),
                    "content": str(entry.get("content", "")),
                    "meta": dict(entry.get("meta") or {}),
                }
                for entry in entries
            ]

    def list_sessions(self) -> List[Dict[str, Any]]:
        with self._lock:
            sessions = [
                {
                    "session_id": sid,
                    "created_ts": session["created_ts"],
                    "meta": dict(session["meta"]),
                }
                for sid, session in self._sessions.items()
            ]
        sessions.sort(key=lambda item: item["created_ts"], reverse=True)
        return sessions

    def close(self) -> None:
        """Nothing to release for an in-memory store."""
        with self._lock:
            self._sessions.clear()

    def _require(self, session_id: str) -> Dict[str, Any]:
        session = self._sessions.get(session_id)
        if session is None:
            raise KeyError(f"unknown session '{session_id}'")
        return session
