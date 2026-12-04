"""TaskQueue — общая очередь задач (SQLite), разделяемая всеми интерфейсами.

Задачи с run_at просыпаются по времени; переживают перезапуск. Claim атомарный
(BEGIN IMMEDIATE) — CLI и TG могут работать параллельно. Каждая задача принадлежит
каналу доставки (local — печать в CLI, telegram — сообщение в чат): интерфейс
забирает только свой канал, поэтому напоминание из TG не уйдёт в терминал.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued',   -- queued|running|done|failed
    run_at REAL NOT NULL,
    created_ts REAL NOT NULL,
    finished_ts REAL,
    result TEXT,
    error TEXT,
    channel TEXT NOT NULL DEFAULT 'local'    -- local | telegram
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, run_at);
"""

#: канал задач, созданных до появления колонки channel (и по умолчанию)
LOCAL_CHANNEL = "local"


@dataclass(frozen=True)
class Task:
    id: str
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)
    status: str = "queued"
    run_at: float = 0.0
    created_ts: float = 0.0
    finished_ts: float | None = None
    result: str | None = None
    error: str | None = None
    channel: str = LOCAL_CHANNEL


class TaskQueue:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        """Старые БД (до колонки channel): добавляем колонку, задачи считаются local."""
        columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(tasks)")}
        if "channel" not in columns:
            self._conn.execute(
                "ALTER TABLE tasks ADD COLUMN channel TEXT NOT NULL DEFAULT 'local'"
            )

    def enqueue(self, kind: str, payload: dict[str, Any] | None = None,
                *, run_at: float | None = None, channel: str = LOCAL_CHANNEL) -> str:
        task_id = uuid.uuid4().hex
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO tasks (id, kind, payload, run_at, created_ts, channel)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (task_id, kind, json.dumps(payload or {}, ensure_ascii=False),
                 run_at if run_at is not None else time.time(), time.time(), channel),
            )
        return task_id

    def claim_due(self, *, limit: int = 10, now: float | None = None,
                  channel: str | None = None) -> list[Task]:
        """Атомарно забирает due-задачи: queued + run_at <= now → running.

        ``channel`` ограничивает выборку каналом доставки (None — любой канал).
        """
        moment = now if now is not None else time.time()
        sql = ("SELECT * FROM tasks WHERE status = 'queued' AND run_at <= ?")
        params: list[Any] = [moment]
        if channel is not None:
            sql += " AND COALESCE(channel, 'local') = ?"
            params.append(channel)
        sql += " ORDER BY run_at LIMIT ?"
        params.append(limit)
        claimed: list[Task] = []
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                rows = self._conn.execute(sql, params).fetchall()
                for row in rows:
                    self._conn.execute(
                        "UPDATE tasks SET status = 'running' WHERE id = ?", (row["id"],)
                    )
                    claimed.append(replace(_task_from_row(row), status="running"))
                self._conn.commit()
            except sqlite3.ProgrammingError:  # соединение закрыто при остановке интерфейса
                pass
            except Exception:
                self._conn.rollback()
                raise
        return claimed

    def complete(self, task_id: str, result: str | None = None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE tasks SET status = 'done', result = ?, finished_ts = ? WHERE id = ?",
                (result, time.time(), task_id),
            )

    def fail(self, task_id: str, error: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE tasks SET status = 'failed', error = ?, finished_ts = ? WHERE id = ?",
                (error[:500], time.time(), task_id),
            )

    def list(self, status: str | None = None) -> list[Task]:
        if status is None:
            rows = self._conn.execute("SELECT * FROM tasks ORDER BY created_ts").fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM tasks WHERE status = ? ORDER BY created_ts",
                                      (status,)).fetchall()
        return [_task_from_row(r) for r in rows]

    def close(self) -> None:
        self._conn.close()


def _task_from_row(row: sqlite3.Row) -> Task:
    keys = row.keys()
    return Task(
        id=row["id"], kind=row["kind"], payload=json.loads(row["payload"]),
        status=row["status"], run_at=row["run_at"], created_ts=row["created_ts"],
        finished_ts=row["finished_ts"], result=row["result"], error=row["error"],
        channel=(row["channel"] if "channel" in keys and row["channel"] else LOCAL_CHANNEL),
    )
