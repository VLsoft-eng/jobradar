"""Telegram-бот H3: async-мессенджер (ТЗ: интерфейс №2, один из двух обязателен).

Транспорт — длинный поллинг Bot API прямо на httpx (без SDK: минимальный код,
зависимости не растут). Токен — только env `JOBRAWARD_TG_BOT_TOKEN` (PRD §6).
Общий контекст с CLI: одна сессия и одна очередь (context.shared_session).

Запуск: python -m platform_core.interfaces.tg_bot
До слияния C1 отвечает EchoRunner (§11.0). Кнопки/карточки — месяц 2 (P4).
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .cli import default_runner_factory, run_turn
from .context import default_db_path, shared_session
from .task_queue import TaskQueue
from platform_core.memory.session_store import SQLiteSessionStore
from platform_core.reminders.reminders import REMINDER_KIND, process_task

API_BASE = "https://api.telegram.org"
POLL_TIMEOUT_S = 25


@dataclass(frozen=True)
class Incoming:
    chat_id: int
    text: str
    update_id: int


class TelegramTransport:
    """Тонкая обёртка Bot API; подменяется в тестах (httpx.MockTransport)."""

    def __init__(self, token: str, http: httpx.Client | None = None) -> None:
        self.token = token
        self._http = http or httpx.Client(base_url=f"{API_BASE}/bot{token}",
                                          timeout=httpx.Timeout(POLL_TIMEOUT_S + 10, connect=10.0))

    def get_updates(self, offset: int) -> list[dict[str, Any]]:
        resp = self._http.get("/getUpdates",
                              params={"offset": offset, "timeout": POLL_TIMEOUT_S})
        resp.raise_for_status()
        return resp.json().get("result", [])

    def send_message(self, chat_id: int, text: str) -> None:
        resp = self._http.post("/sendMessage", json={"chat_id": chat_id, "text": text})
        resp.raise_for_status()


def extract_incoming(update: dict[str, Any]) -> Incoming | None:
    message = update.get("message") or update.get("edited_message")
    if not message:
        return None
    text = message.get("text", "").strip()
    if not text:
        return None
    return Incoming(chat_id=message["chat"]["id"], text=text, update_id=update["update_id"])


def run_bot(db_path=None, *, token: str | None = None, transport: TelegramTransport | None = None,
            max_cycles: int | None = None, source: str = "telegram") -> None:
    token = token or os.environ.get("JOBRAWARD_TG_BOT_TOKEN")
    if transport is None:
        if not token:
            raise SystemExit("JOBRAWARD_TG_BOT_TOKEN не задан (env) — токен в код не кладём (PRD §6)")
        transport = TelegramTransport(token)
    sessions = SQLiteSessionStore(db_path or default_db_path())
    queue = TaskQueue(db_path or default_db_path())  # общая очередь — база B2 (напоминания)
    session_id = shared_session(sessions, source)
    runner = default_runner_factory(sessions)

    offset = 0
    cycles = 0
    owner_chat_id: int | None = None
    while max_cycles is None or cycles < max_cycles:
        cycles += 1
        for update in transport.get_updates(offset):
            offset = update["update_id"] + 1
            incoming = extract_incoming(update)
            if incoming is None:
                continue
            owner_chat_id = incoming.chat_id  # личный инструмент — владелец один
            reply = run_turn(runner, session_id, incoming.text, out=_Silent())
            if reply:
                transport.send_message(incoming.chat_id, reply)
        _drain_due(queue, transport, owner_chat_id)


def _drain_due(queue: TaskQueue, transport: TelegramTransport,
               owner_chat_id: int | None) -> None:
    """Забирает due-задачи: reminder (B2) → TG; прочие — no-op до B3/B4-исполнителей."""
    for task in queue.claim_due():
        if task.kind == REMINDER_KIND:
            chat_id = task.payload.get("chat_id") or owner_chat_id
            if chat_id is None:
                queue.fail(task.id, "нет chat_id: пользователь ещё не писал боту")
                continue
            try:
                process_task(task, queue, send=lambda text: transport.send_message(int(chat_id), text))
            except Exception as exc:  # noqa: BLE001 — не роняем цикл бота
                queue.fail(task.id, str(exc))
        else:
            queue.complete(task.id, result="no-op (исполнитель появится в B3/B4)")


class _Silent:
    """Sink вместо stdout: run_turn пишет события, боту нужен только итоговый текст."""

    def write(self, *_: Any) -> None:
        pass

    def flush(self) -> None:
        pass


def main(argv: list[str] | None = None) -> int:
    run_bot()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
