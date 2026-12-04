"""CLI-интерфейс H3: REPL поверх общей памяти и очереди (ТЗ: интерфейс №1).

Запуск: python -m platform_core.interfaces.cli [--db PATH] [--scripted]
Без C1 используется EchoRunner (§11.0); флаг --runner echo|agent — точка
подключения настоящего цикла (тот же контракт AgentRunner).
"""

from __future__ import annotations

import argparse
import sys
import threading
from typing import Callable

from .context import default_db_path, shared_session
from .echo_runner import EchoRunner
from .task_queue import TaskQueue
from platform_core.memory.session_store import SQLiteSessionStore
from platform_core.reminders.reminders import run_deliverer

RunnerFactory = Callable[[SQLiteSessionStore], object]


def default_runner_factory(sessions: SQLiteSessionStore) -> object:
    # после слияния C1 здесь включается настоящий AgentRunner (флаг/конфиг, §11.0)
    return EchoRunner(sessions)


def run_turn(runner, session_id: str, user_input: str, out) -> str:
    """Один ход пользователя: печатает поток событий агента, возвращает полный текст."""
    text_parts: list[str] = []
    for event in runner.run(session_id, user_input):
        kind = event["type"]
        if kind == "text_delta":
            text_parts.append(event["text"])
            out.write(event["text"])
            out.flush()
        elif kind == "tool_call_started":
            out.write(f"\n[тул] {event['name']}({event['arguments']})\n")
        elif kind == "tool_call_finished":
            mark = "ok" if event.get("ok") else "FAIL"
            out.write(f"[тул] {event['name']} → {mark}: {event.get('result_preview', '')}\n")
        elif kind == "error":
            out.write(f"\n[ошибка] {event['message']}\n")
    out.write("\n")
    return "".join(text_parts)


def run_repl(db_path=None, *, runner_factory: RunnerFactory = default_runner_factory,
             source: str = "cli", input_fn: Callable[[str], str] = input,
             out=None, intro: str | None = None,
             deliverer: Callable[[TaskQueue, Callable[[str], None]], object] | None = None) -> None:
    out = out if out is not None else sys.stdout
    sessions = SQLiteSessionStore(db_path or default_db_path())
    queue = TaskQueue(db_path or default_db_path())
    session_id = shared_session(sessions, source)
    runner = runner_factory(sessions)

    # B2: доставка напоминаний фоном — печатает в тот же out (CLI-канал)
    stop = threading.Event()
    deliverer = deliverer or (lambda q, send: run_deliverer(
        q, send=send, poll_s=0.5, stop=stop))
    threading.Thread(target=deliverer, args=(queue, lambda text: _notify(out, text)),
                     daemon=True).start()

    if intro is not None:
        out.write(intro)
    out.write(f"JobRadar CLI · сессия {session_id[:8]} · команды: /history /tasks /exit\n")
    while True:
        try:
            line = input_fn("jobradar> ")
        except EOFError:
            break
        line = line.strip()
        if not line:
            continue
        if line in {"/exit", "/quit", "exit"}:
            break
        if line == "/history":
            for m in sessions.get_messages(session_id):
                out.write(f"  [{m['role']}] {m['content']}\n")
            continue
        if line == "/tasks":
            tasks = queue.list()
            if not tasks:
                out.write("  очередь пуста\n")
            for t in tasks:
                out.write(f"  [{t.status}] {t.kind} {t.payload} (id {t.id[:8]})\n")
            continue
        run_turn(runner, session_id, line, out)
    stop.set()


def _notify(out, text: str) -> None:
    out.write(f"\n{text}\njobradar> ")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="JobRadar CLI (H3)")
    parser.add_argument("--db", default=None, help="путь к общей SQLite (память+очередь)")
    args = parser.parse_args(argv)
    run_repl(args.db)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
