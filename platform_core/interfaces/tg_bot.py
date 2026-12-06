"""Telegram-бот H3: async-мессенджер (ТЗ: интерфейс №2, один из двух обязателен).

Транспорт — длинный поллинг Bot API прямо на httpx (без SDK: минимальный код,
зависимости не растут). Токен — только env `JOBRAWARD_TG_BOT_TOKEN` (PRD §6).
Общий контекст с CLI: одна сессия и одна очередь (context.shared_session).

Запуск (из корня репо, в venv):

    python -m platform_core.interfaces.tg_bot                    # заглушка EchoRunner
    python -m platform_core.interfaces.tg_bot --runner agent     # настоящий агент

Напоминания, поставленные из Telegram, доставляются сюда же (канал telegram) —
фоновым циклом, независимо от того, открыт ли CLI.
"""

from __future__ import annotations

import argparse
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from platform_core.agent_setup import AgentConfig, BuiltAgent, build_agent
from platform_core.gateway.client import GatewayClient
from platform_core.memory.session_store import SQLiteSessionStore
from platform_core.observability.tracing import Tracer
from platform_core.reminders.reminders import TELEGRAM_CHANNEL, run_deliverer

from .cli import RUNNERS, default_runner_factory, describe_gateway, run_turn
from .context import default_db_path, shared_session
from .task_queue import TaskQueue

API_BASE = "https://api.telegram.org"
POLL_TIMEOUT_S = 25
TG_MESSAGE_LIMIT = 4096
REMINDER_PREFIX = "\U0001F514 "  # 🔔


@dataclass(frozen=True)
class Incoming:
    chat_id: int
    text: str
    update_id: int


class TelegramTransport:
    """Тонкая обёртка Bot API; подменяется в тестах (подклассом)."""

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
        for chunk in split_message(text):
            self._send_chunk(chat_id, chunk)

    def _send_chunk(self, chat_id: int, text: str) -> None:
        resp = self._http.post("/sendMessage", json={"chat_id": chat_id, "text": text})
        resp.raise_for_status()


def split_message(text: str, limit: int = TG_MESSAGE_LIMIT) -> list[str]:
    """Режет текст по границам строк под лимит Telegram (4096 символов)."""
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:  # сверхдлинная строка — жёсткой нарезкой
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit:
            chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)
    return chunks or [""]


def extract_incoming(update: dict[str, Any]) -> Incoming | None:
    message = update.get("message") or update.get("edited_message")
    if not message:
        return None
    text = message.get("text", "").strip()
    if not text:
        return None
    return Incoming(chat_id=message["chat"]["id"], text=text, update_id=update["update_id"])


class ChannelContext:
    """Откуда пришло последнее сообщение — chat_id для доставки напоминаний."""

    def __init__(self) -> None:
        self.chat_id: int | None = None


def _owner_file(db_path: Any) -> Path:
    return Path(db_path or default_db_path()).parent / "tg_owner.json"


def _load_owner(db_path: Any) -> int | None:
    path = _owner_file(db_path)
    if not path.is_file():
        return None
    try:
        return int(json.loads(path.read_text(encoding="utf-8"))["chat_id"])
    except (ValueError, KeyError, OSError):
        return None


def _save_owner(db_path: Any, chat_id: int) -> None:
    """Zero-config владелец: первый, кто написал боту, становится владельцем.

    Без JOBRAWARD_TG_OWNER_ID в .env ручное узнавание chat_id не нужно вовсе.
    """
    path = _owner_file(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"chat_id": chat_id}, ensure_ascii=False), encoding="utf-8")


def run_bot(db_path: Any = None, *, token: str | None = None,
            transport: TelegramTransport | None = None, max_cycles: int | None = None,
            source: str = "telegram", agent_config: AgentConfig | None = None,
            gateway_client: GatewayClient | None = None, tracer: Tracer | None = None,
            owner_id: int | None = None) -> None:
    """Цикл бота. ``max_cycles`` — ограничение циклов опроса (тесты).

    Владелец (zero-config): env JOBRAWARD_TG_OWNER_ID, иначе сохранённый из прошлых
    сессий, иначе **первый, кто написал боту** — фиксируется и чужие чаты игнорируются.
    Ручное узнавание chat_id не требуется.
    """
    token = token or os.environ.get("JOBRAWARD_TG_BOT_TOKEN")
    if transport is None:
        if not token:
            raise SystemExit("JOBRAWARD_TG_BOT_TOKEN не задан (env) — токен в код не кладём (PRD §6)")
        transport = TelegramTransport(token)
    if owner_id is None and os.environ.get("JOBRAWARD_TG_OWNER_ID"):
        owner_id = int(os.environ["JOBRAWARD_TG_OWNER_ID"])
    if owner_id is None:
        owner_id = _load_owner(db_path)

    sessions = SQLiteSessionStore(db_path or default_db_path())
    queue = TaskQueue(db_path or default_db_path())  # общая очередь — база B2
    session_id = shared_session(sessions, source)
    context = ChannelContext()

    agent: BuiltAgent | None = None
    if agent_config is not None:
        agent = build_agent(
            sessions, config=agent_config, gateway_client=gateway_client, queue=queue,
            chat_id_provider=lambda: context.chat_id, tracer=tracer, channel=TELEGRAM_CHANNEL,
        )
        runner = agent.runner  # confirm не передаём: опасные команды в TG блокируются
    else:
        runner = default_runner_factory(sessions)

    stop = threading.Event()
    worker = threading.Thread(
        target=run_deliverer,
        args=(queue,),
        kwargs={"sink": lambda task, text: _deliver(transport, queue, task, text),
                "channel": TELEGRAM_CHANNEL, "poll_s": 1.0, "stop": stop},
        daemon=True,
    )
    worker.start()
    try:
        offset = 0
        cycles = 0
        while max_cycles is None or cycles < max_cycles:
            cycles += 1
            try:
                updates = transport.get_updates(offset)
            except (httpx.HTTPError, ValueError):  # сети нет — не роняем бота
                time.sleep(3)
                continue
            for update in updates:
                offset = update["update_id"] + 1
                incoming = extract_incoming(update)
                if incoming is None:
                    continue
                if owner_id is None:
                    # zero-config: первый, кто написал боту, — владелец (persist)
                    owner_id = incoming.chat_id
                    _save_owner(db_path or default_db_path(), owner_id)
                    transport.send_message(incoming.chat_id,
                                           "📍 закрепил этот чат как чат владельца "
                                           "(личный инструмент). Дальше — просто говори.")
                elif incoming.chat_id != owner_id:
                    continue  # чужой чат: инструмент личный
                context.chat_id = incoming.chat_id
                _handle(runner, transport, session_id, incoming)
    finally:
        stop.set()
        worker.join(timeout=5)
        if agent is not None:
            agent.close()


def _handle(runner: Any, transport: TelegramTransport, session_id: str,
            incoming: Incoming) -> None:
    """Один ход: ответ агенту в чат; ошибка прогона — сообщением, а не молчанием."""
    info: dict[str, Any] = {}
    try:
        reply = run_turn(runner, session_id, incoming.text, out=_Silent(), info=info)
    except Exception as exc:  # noqa: BLE001 — один сбойный ход не роняет бота
        reply = f"\u26A0 не удалось обработать сообщение: {type(exc).__name__}: {exc}"
    if not reply and info.get("error"):
        reply = f"\u26A0 ошибка: {info['error']}"
    if reply:
        transport.send_message(incoming.chat_id, reply)


def _deliver(transport: TelegramTransport, queue: TaskQueue, task: Any, text: str) -> None:
    chat_id = task.payload.get("chat_id")
    if chat_id is None:
        raise ValueError("напоминание канала telegram без chat_id")
    transport.send_message(int(chat_id), f"{REMINDER_PREFIX}{text}")


class _Silent:
    """Sink вместо stdout: run_turn пишет события, боту нужен только итоговый текст."""

    def write(self, *_: Any) -> None:
        pass

    def flush(self) -> None:
        pass


def main(argv: list[str] | None = None) -> int:
    from .cli_pretty import _load_env_file  # как у pretty-CLI: ключи из .env репо

    _load_env_file(Path(__file__).resolve().parents[2] / ".env")
    parser = argparse.ArgumentParser(description="JobRadar Telegram-бот (H3)")
    parser.add_argument("--db", default=None, help="путь к общей SQLite (память+очередь)")
    parser.add_argument("--runner", choices=RUNNERS,
                        default=os.environ.get("JOBRADAR_RUNNER", "echo"))
    parser.add_argument("--workspace", default=None, help="рабочая папка агента")
    parser.add_argument("--tier", default=None, choices=("cheap", "smart"))
    parser.add_argument("--mcp", default=None, help="MCP-серверы через запятую или «none»")
    args = parser.parse_args(argv)
    if args.runner == "agent":
        client = GatewayClient()
        print(describe_gateway(client))
        overrides: dict[str, Any] = {}
        if args.workspace:
            overrides["workspace_root"] = args.workspace
        if args.tier:
            overrides["tier"] = args.tier
        mcp = None if args.mcp is None else ([] if args.mcp.strip().lower() == "none"
                                             else args.mcp.split(","))
        run_bot(args.db, agent_config=AgentConfig.from_env(mcp=mcp, **overrides),
                gateway_client=client, tracer=Tracer())
    else:
        run_bot(args.db)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
