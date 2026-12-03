"""VectorStore — долговременная память: хранение векторов + cosine-поиск.

Самописный (ТЗ: без готовых решений в ядре). Хранилище — SQLite, сходство —
косинусное, вычисляется в чистом Python. Масштаб MVP (сотни–тысячи записей) это
покрывает; при росте — вынести индекс вFAISS-подобную структуру (точка расширения,
интерфейс менять не придётся).
"""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS vectors (
    ns TEXT NOT NULL,
    key TEXT NOT NULL,
    text TEXT NOT NULL,
    vector TEXT NOT NULL,          -- JSON-массив float
    meta TEXT NOT NULL DEFAULT '{}',
    updated_ts REAL NOT NULL,
    PRIMARY KEY (ns, key)
);
"""


@dataclass(frozen=True)
class Hit:
    key: str
    text: str
    score: float
    namespace: str
    meta: dict[str, Any]


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        raise ValueError(f"размерности векторов не совпадают: {len(a)} != {len(b)}")
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class VectorStore:
    """upsert / search / delete; namespace изолирует домены (sessions, факты…)."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def upsert(self, namespace: str, key: str, text: str, vector: list[float],
               meta: dict[str, Any] | None = None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO vectors (ns, key, text, vector, meta, updated_ts)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(ns, key) DO UPDATE SET text=excluded.text,"
                " vector=excluded.vector, meta=excluded.meta, updated_ts=excluded.updated_ts",
                (namespace, key, text, json.dumps(vector), json.dumps(meta or {}, ensure_ascii=False), time.time()),
            )

    def get(self, namespace: str, key: str) -> Hit | None:
        row = self._conn.execute(
            "SELECT ns, key, text, vector, meta FROM vectors WHERE ns = ? AND key = ?",
            (namespace, key),
        ).fetchone()
        if row is None:
            return None
        return Hit(key=row["key"], text=row["text"], score=1.0, namespace=row["ns"],
                   meta=json.loads(row["meta"]))

    def delete(self, namespace: str, key: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM vectors WHERE ns = ? AND key = ?",
                                     (namespace, key))
        return cur.rowcount > 0

    def search(self, query_vector: list[float], *, k: int = 5,
               namespace: str | None = None) -> list[Hit]:
        sql = "SELECT ns, key, text, vector, meta FROM vectors"
        params: list = []
        if namespace is not None:
            sql += " WHERE ns = ?"
            params.append(namespace)
        rows = self._conn.execute(sql, params).fetchall()
        hits = []
        for row in rows:
            stored = json.loads(row["vector"])
            score = cosine(query_vector, stored)
            hits.append(Hit(key=row["key"], text=row["text"], score=score,
                            namespace=row["ns"], meta=json.loads(row["meta"])))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:k]

    def count(self, namespace: str | None = None) -> int:
        if namespace is None:
            row = self._conn.execute("SELECT COUNT(*) FROM vectors").fetchone()
        else:
            row = self._conn.execute("SELECT COUNT(*) FROM vectors WHERE ns = ?",
                                     (namespace,)).fetchone()
        return int(row[0])

    def close(self) -> None:
        self._conn.close()
