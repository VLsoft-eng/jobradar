"""Общий контекст интерфейсов H3: одна сессия, общая память и очередь (F9.2/ТЗ).

«Начатое в Telegram продолжается в CLI» = оба интерфейса работают с одной и той же
сессией в общем SQLiteSessionStore.
"""

from __future__ import annotations

from pathlib import Path

from platform_core.memory.session_store import SQLiteSessionStore

DATA_DIR = Path(__file__).resolve().parents[2] / "data"

#: имя meta-поля, помечающего источник сессии
SOURCE_KEY = "source"


def default_db_path() -> Path:
    return DATA_DIR / "jobradar.sqlite3"


def shared_session(store: SQLiteSessionStore, source: str) -> str:
    """Общая сессия диалога: последняя существующая, иначе новая.

    Все интерфейсы попадают в один и тот же session_id — контекст общий.
    `source` фиксируется в meta при создании (для аналитики, не для изоляции).
    """
    existing = store.list_sessions()
    if existing:
        return existing[0]["session_id"]
    return store.create_session({SOURCE_KEY: source})
