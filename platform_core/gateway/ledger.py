"""SQLite-леджер расхода LLM — «расход виден» (DoD H1) и база учёта по скиллам (P2)."""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    tier TEXT NOT NULL,
    model TEXT NOT NULL,
    skill TEXT,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_llm_calls_ts ON llm_calls(ts);
"""


def default_ledger_path() -> Path:
    env = os.environ.get("JOBRAWARD_LEDGER_PATH")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "data" / "ledger.sqlite3"


class SpendLedger:
    """Аппенд-онли журнал вызовов шлюза + агрегаты summary()/by_tier()/by_skill()."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else default_ledger_path()
        if self.db_path != Path(":memory:"):
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    # -- запись ------------------------------------------------------------

    def record(
        self,
        *,
        tier: str,
        model: str,
        skill: str | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cost_usd: float = 0.0,
        latency_ms: int = 0,
        status: str = "ok",
        error: str | None = None,
        ts: float | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO llm_calls (ts, tier, model, skill, prompt_tokens,"
            " completion_tokens, total_tokens, cost_usd, latency_ms, status, error)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ts if ts is not None else time.time(),
                tier,
                model,
                skill,
                prompt_tokens,
                completion_tokens,
                prompt_tokens + completion_tokens,
                float(cost_usd),
                latency_ms,
                status,
                error,
            ),
        )
        self._conn.commit()

    # -- чтение ------------------------------------------------------------

    def summary(self, days: float | None = None) -> dict[str, Any]:
        """Суммарный расход за последние `days` суток (None — за всё время)."""
        where, params = "", []
        if days is not None:
            where = "WHERE ts >= ?"
            params = [time.time() - days * 86400]
        row = self._conn.execute(
            f"SELECT COUNT(*), COALESCE(SUM(prompt_tokens), 0),"
            f" COALESCE(SUM(completion_tokens), 0), COALESCE(SUM(total_tokens), 0),"
            f" COALESCE(SUM(cost_usd), 0) FROM llm_calls {where}",
            params,
        ).fetchone()
        return {
            "calls": row[0],
            "prompt_tokens": row[1],
            "completion_tokens": row[2],
            "total_tokens": row[3],
            "cost_usd": row[4],
            "by_tier": self._group("tier", where, params),
            "by_skill": self._group("skill", where, params),
        }

    def _group(self, col: str, where: str, params: list[Any]) -> dict[str, dict[str, Any]]:
        rows = self._conn.execute(
            f"SELECT {col}, COUNT(*), SUM(total_tokens), SUM(cost_usd)"
            f" FROM llm_calls {where} GROUP BY {col}",
            params,
        ).fetchall()
        return {
            (r[0] if r[0] is not None else "unlabeled"): {
                "calls": r[1],
                "total_tokens": r[2],
                "cost_usd": r[3] or 0.0,
            }
            for r in rows
        }

    def close(self) -> None:
        self._conn.close()
