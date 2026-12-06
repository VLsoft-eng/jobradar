"""Pretty-REPL агента — визуальная CLI-оболочка в духе Claude Code, только проще.

Запуск: python -m platform_core.interfaces.cli_pretty [флаги как у cli]
(или просто ``./run.sh`` — он использует эту оболочку по умолчанию).

Визуальные отличия от cli: ANSI-оформление (кто отвечает — видно сразу),
спиннер «думает…», интерактивное подтверждение опасных shell-команд,
слэш-команды (/help /tools /history /tasks /exit).
Рендер события -> строка — чистая функция; при пайпе ANSI отключаются.
Тот же агент: общая память, тулы, скиллы, compaction, трассировка.
"""
from __future__ import annotations

import argparse
import itertools
import sys
import threading
from typing import Any

from platform_core.agent_setup import build_agent
from platform_core.gateway.client import GatewayClient
from platform_core.interfaces.context import default_db_path, shared_session
from platform_core.interfaces.task_queue import TaskQueue
from platform_core.memory.session_store import SQLiteSessionStore

SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
TRUNC = 160


# ---------------------------------------------------------------------------
# ANSI (отключаются, если stdout не tty: пайпы, файл, CI)
# ---------------------------------------------------------------------------

class Ansi:
    def __init__(self, enabled: bool) -> None:
        self.on = enabled

    def _c(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.on else text

    def bold(self, t):   return self._c("1", t)
    def dim(self, t):    return self._c("2", t)
    def red(self, t):    return self._c("31", t)
    def green(self, t):  return self._c("32", t)
    def yellow(self, t): return self._c("33", t)
    def cyan(self, t):   return self._c("36", t)
    def accent(self, t): return self._c("94", t)


def render_event(event: dict, ansi: Ansi) -> str:
    """Событие контракта -> строка(и) для терминала. Чистая функция (для тестов)."""
    kind = event.get("type", "")
    if kind == "tool_call_started":
        args = str(event.get("arguments", ""))
        shown = args if len(args) <= 90 else args[:90] + "…"
        return ansi.accent("● ") + ansi.yellow(f"{event['name']}") + ansi.dim(f"({shown})")
    if kind == "tool_call_finished":
        preview = str(event.get("result_preview", "")).replace("\n", " ")
        if len(preview) > TRUNC:
            preview = preview[:TRUNC] + "…"
        mark, paint = ("✔", ansi.green) if event.get("ok") else ("✖", ansi.red)
        return "  " + ansi.dim("⎿  ") + paint(mark + " " + preview)
    if kind == "error":
        return "  " + ansi.red(f"✗ ошибка: {event.get('message', '')}")
    if kind == "run_finished":
        usage = event.get("usage") or {}
        return ansi.dim(f"  ⎿  итераций: {event.get('iterations', '?')} · "
                        f"токены: {usage.get('prompt_tokens', '?')}+{usage.get('completion_tokens', '?')}")
    return ""  # text_delta стримится отдельно


def _spinner(stop: threading.Event, ansi: Ansi, label: str = "думает") -> None:
    frames = itertools.cycle(SPINNER_FRAMES)
    while not stop.is_set():
        sys.stdout.write("\r" + ansi.dim(f"{next(frames)} {label}…"))
        sys.stdout.flush()
        stop.wait(0.08)
    sys.stdout.write("\r\033[K")  # стереть строку спиннера
    sys.stdout.flush()


class ConfirmInteractive:
    """Интерактивное подтверждение опасных команд: [y/N] прямо в REPL."""

    def __init__(self, ansi: Ansi) -> None:
        self.ansi = ansi

    def __call__(self, command: str, matches: list) -> bool:
        print(self.ansi.yellow(f"⚠ Опасная команда: {command}"))
        print(self.ansi.dim(f"  сработало: {', '.join(matches)}"))
        try:
            answer = input(self.ansi.yellow("  разрешить выполнение? [y/N] ")).strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        return answer in ("y", "yes", "д", "да")


HELP = """\
  /tools    — какие тулы подключены
  /history  — транскрипт текущей сессии
  /tasks    — очередь задач (напоминания и др.)
  /exit     — выход
  всё остальное — просто текст: агент поймёт и позовёт нужные тулы\
"""


def _gateway_alive(timeout_s: float = 2.0) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen("http://127.0.0.1:4000/health/liveliness", timeout=timeout_s) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001 - любой сетевой сбой = шлюз недоступен
        return False


def run_pretty_repl(db: str | None = None, *, args: argparse.Namespace) -> int:
    ansi = Ansi(sys.stdout.isatty() and not args.no_color)
    db = db or default_db_path()
    sessions = SQLiteSessionStore(db)
    queue = TaskQueue(db)

    from platform_core.interfaces.cli import config_from_args
    config = config_from_args(args)

    from platform_core.observability.tracing import Tracer
    built = build_agent(
        sessions,
        config=config,
        gateway_client=GatewayClient(),
        queue=queue,
        confirm=(lambda command, matches: True) if args.yes else ConfirmInteractive(ansi),
        tracer=None if args.no_trace else Tracer(),
        channel="cli",
    )
    session_id = shared_session(sessions, "cli")

    print()
    print("  " + ansi.bold("JobRadar") + ansi.dim(
        f" · сессия {session_id[:8]} · tier={built.tier} · shell: {built.backend}"))
    print("  " + ansi.dim(f"тулов: {len(built.tools)} · скиллы: {', '.join(built.skills) or '—'}"))
    if not _gateway_alive():
        print("  " + ansi.red("⚠ шлюз не поднят — вызовы модели упадут. Выйди (/exit) и запусти ./run.sh"))
    print("  " + ansi.dim("/help — команды · текстом — просто говори агенту\n"))

    while True:
        try:
            line = input(ansi.cyan("❯ ") if ansi.on else "> ").strip()
        except (EOFError, KeyboardInterrupt):
            print(ansi.dim("\nдо встречи!"))
            return 0
        if not line:
            continue
        low = line.lower()
        if low in {"/exit", "/quit", "exit", "q"}:
            print(ansi.dim("до встречи!"))
            return 0
        if low == "/help":
            print(ansi.dim(HELP))
            continue
        if low == "/tools":
            for name in built.tools:
                print("  " + ansi.yellow(name))
            continue
        if low == "/history":
            for entry in sessions.get_messages(session_id):
                print("  " + ansi.dim(f"[{entry['role']}] {str(entry['content'])[:100]}"))
            continue
        if low == "/tasks":
            tasks = queue.list()
            if not tasks:
                print("  " + ansi.dim("очередь пуста"))
            for task in tasks:
                print("  " + ansi.dim(f"[{task.status}] {task.kind} → {task.result or ''}"))
            continue
        if low.startswith("/"):
            print(ansi.red(f"  неизвестная команда: {line} (см. /help)"))
            continue

        print(ansi.bold(ansi.cyan("❯ ")) + ansi.bold(line))

        got_output = threading.Event()
        spinner_stop = threading.Event()
        spinner = threading.Thread(target=_spinner, args=(spinner_stop, ansi), daemon=True)
        if ansi.on:  # спиннер только в терминале: при пайпе не мусорим \r
            spinner.start()

        def wake() -> None:
            if not got_output.is_set():
                spinner_stop.set()
                if spinner.ident is not None:
                    spinner.join()
                got_output.set()

        in_text = False
        try:
            for event in built.runner.run(session_id, line):
                if event.get("type") == "text_delta":
                    wake()
                    if not in_text:
                        print(ansi.accent("● ") + ansi.dim("JobRadar"))
                        in_text = True
                    sys.stdout.write(event.get("text", ""))
                    sys.stdout.flush()
                    continue
                wake()
                rendered = render_event(event, ansi)
                if rendered:
                    if in_text:
                        print()   # закрыть строку текста перед чипом
                        in_text = False
                    print(rendered)
            if in_text:
                print()
        except KeyboardInterrupt:
            print(ansi.dim("\n  ход прерван"))
        finally:
            spinner_stop.set()
            if spinner.ident is not None:
                spinner.join()
            print()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="JobRadar pretty CLI (агент в терминале)")
    parser.add_argument("--db", default=None)
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--tier", default=None, choices=("cheap", "smart"))
    parser.add_argument("--mcp", default="extcal,gh")
    parser.add_argument("--executor", default=None, choices=("local", "docker"))
    parser.add_argument("--no-shell", action="store_true")
    parser.add_argument("--no-web", action="store_true")
    parser.add_argument("--no-fs", action="store_true")
    parser.add_argument("--no-reminders", action="store_true")
    parser.add_argument("--yes", action="store_true", help="авто-подтверждение опасных команд")
    parser.add_argument("--no-trace", action="store_true")
    parser.add_argument("--no-color", action="store_true", help="отключить ANSI-цвета")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name)
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    return run_pretty_repl(args.db, args=args)


if __name__ == "__main__":
    raise SystemExit(main())
