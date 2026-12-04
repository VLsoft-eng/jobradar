"""SQLiteSessionStore — реализация контракта contracts/session_store.md (владелец Р2).

Краткосрочная память диалогов: сессии и записи (user/assistant/tool), переживают
перезапуск. Один файл БД для всех интерфейсов (H3: «начатое в TG продолжается в CLI»).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id TEXT PRIMARY KEY,
    created_ts REAL NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS session_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    ts REAL NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    meta TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_session_messages_sid ON session_messages(session_id, id);
"""


class SQLiteSessionStore:
    """Потокобезопасный SessionStore поверх SQLite (WAL)."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # -- контракт -----------------------------------------------------------

    def create_session(self, meta: dict | None = None) -> str:
        session_id = uuid.uuid4().hex
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO sessions (session_id, created_ts, meta) VALUES (?, ?, ?)",
                (session_id, time.time(), json.dumps(meta or {}, ensure_ascii=False)),
            )
        return session_id

    def append(self, session_id: str, role: str, content: str, meta: dict | None = None) -> None:
        if role not in {"system", "user", "assistant", "tool"}:
            raise ValueError(f"недопустимая роль: {role!r} (контракт session_store.md)")
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO session_messages (session_id, ts, role, content, meta)"
                " VALUES (?, ?, ?, ?, ?)",
                (session_id, time.time(), role, content, json.dumps(meta or {}, ensure_ascii=False)),
            )

    def get_messages(self, session_id: str, limit: int | None = None) -> list[dict]:
        sql = ("SELECT ts, role, content, meta FROM session_messages"
               " WHERE session_id = ? ORDER BY id")
        params: list = [session_id]
        if limit is not None:
            # последние N в хронологическом порядке
            sql = ("SELECT ts, role, content, meta FROM (SELECT id, ts, role, content, meta"
                   " FROM session_messages WHERE session_id = ? ORDER BY id DESC LIMIT ?)"
                   " ORDER BY id")
            params = [session_id, limit]
        rows = self._conn.execute(sql, params).fetchall()
        return [
            {"ts": r["ts"], "role": r["role"], "content": r["content"],
             "meta": json.loads(r["meta"])}
            for r in rows
        ]

    def replace_messages(self, session_id: str, entries: list[dict]) -> None:
        """Атомарно заменяет транскрипт (точка входа compaction, C5; контракт v1.2).

        Один транзакционный блок: либо весь новый транскрипт, либо прежний.
        """
        rows = []
        for entry in entries:
            role = entry.get("role", "user")
            if role not in {"system", "user", "assistant", "tool"}:
                raise ValueError(f"недопустимая роль: {role!r} (контракт session_store.md)")
            rows.append((
                session_id,
                float(entry.get("ts") or time.time()),
                role,
                str(entry.get("content", "")),
                json.dumps(entry.get("meta") or {}, ensure_ascii=False),
            ))
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM session_messages WHERE session_id = ?", (session_id,))
            self._conn.executemany(
                "INSERT INTO session_messages (session_id, ts, role, content, meta)"
                " VALUES (?, ?, ?, ?, ?)",
                rows,
            )

    def list_sessions(self) -> list[dict]:
        rows = self._conn.execute(
            "SELECT session_id, created_ts, meta FROM sessions ORDER BY created_ts DESC"
        ).fetchall()
        return [
            {"session_id": r["session_id"], "created_ts": r["created_ts"],
             "meta": json.loads(r["meta"])}
            for r in rows
        ]

    # -- дополнительно (чтение для H2/H3, контракт не нарушает) -------------

    def session_count(self, session_id: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) FROM session_messages WHERE session_id = ?", (session_id,)
        ).fetchone()
        return int(row[0])

    def close(self) -> None:
        self._conn.close()
