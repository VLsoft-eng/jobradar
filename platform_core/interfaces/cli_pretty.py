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
import time
from pathlib import Path
from typing import Any

from platform_core.agent_setup import build_agent
from platform_core.gateway.client import GatewayClient
from platform_core.interfaces.context import default_db_path, shared_session
from platform_core.interfaces.task_queue import TaskQueue
from platform_core.memory.session_store import SQLiteSessionStore

from agent_core.compaction import compact_session
from agent_core.llm.gateway_adapter import GatewayLLMGateway

SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
TRUNC = 160
TIERS = ("cheap", "smart")

#: слэш-команды оболочки: имя -> описание (для /help и автодополнения)
SLASH_COMMANDS = {
    "/help": "список команд",
    "/tools": "какие тулы подключены",
    "/history": "транскрипт текущей сессии",
    "/tasks": "очередь задач (напоминания и др.)",
    "/new": "новая сессия (текущая сохраняется)",
    "/compact": "сжать историю через модель",
    "/model": "тир модели: cheap (5.3-flash) | smart (5.3)",
    "/exit": "выход",
}

try:  # опциональная зависимость: автодополнение и история ввода в tty
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import Completion, Completer
    from prompt_toolkit.formatted_text import ANSI as PT_ANSI
    from prompt_toolkit.history import FileHistory

    PT_AVAILABLE = True
except ImportError:  # pragma: no cover - fallback на голый input()
    PT_AVAILABLE = False

try:  # опциональная зависимость: markdown-рендер ответов
    from rich.console import Console
    from rich.markdown import Markdown
    from rich.text import Text

    RICH_AVAILABLE = True
except ImportError:  # pragma: no cover
    RICH_AVAILABLE = False


class SlashCompleter(Completer):
    """Подсказки слэш-команд при наборе: '/' -> все, '/e' -> exit."""

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if not text.startswith("/"):
            return
        for command, description in SLASH_COMMANDS.items():
            if command.startswith(text) and command != text:
                yield Completion(command, start_position=-len(text),
                                 display=command, display_meta=description)


def build_prompt_session(history_path: Path):
    """PromptSession с автодополнением /команд и персистентной историей ввода."""
    return PromptSession(
        message=PT_ANSI("\x1b[36m❯ \x1b[0m"),
        completer=SlashCompleter(),
        complete_while_typing=True,
        history=FileHistory(str(history_path)),
    )


def _unwrap_gateway(runner: Any) -> Any:
    """Найти LLMGateway внутри раннера (учитывая декораторы вида TracedRunner)."""
    current, seen = runner, 0
    while current is not None and seen < 6:
        if hasattr(current, "gateway"):
            return current.gateway
        current = getattr(current, "runner", None) or getattr(current, "_inner", None)
        seen += 1
    return None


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


def _spinner(stop: threading.Event, ansi: Ansi, label: dict | str = "думает") -> None:
    frames = itertools.cycle(SPINNER_FRAMES)
    while not stop.is_set():
        text = label["text"] if isinstance(label, dict) else str(label)
        sys.stdout.write("\r" + ansi.dim(f"{next(frames)} {text}…"))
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
  /tools            — какие тулы подключены
  /history          — транскрипт текущей сессии
  /tasks            — очередь задач (напоминания и др.)
  /new              — новая сессия (текущая сохраняется)
  /compact          — сжать историю текущей сессии (суммаризация через модель)
  /model [tier]     — показать/сменить тир модели: cheap (5.3-flash) | smart (5.3)
  /exit             — выход
  всё остальное — просто текст: агент поймёт и позовёт нужные тулы\
"""


def _gateway_alive(timeout_s: float = 2.0) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen("http://127.0.0.1:4000/health/liveliness", timeout=timeout_s) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001 - любой сетевой сбой = шлюз недоступен
        return False


def _load_env_file(path: Path) -> None:
    """Прочитать .env (KEY=VALUE) как setdefault — экспорты шелла приоритетнее."""
    import os

    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _spawn_gateway(ansi: Ansi) -> int | None:
    """Поднять шлюз, если он не запущен. Возвращает PID (для atexit-уборки) или None."""
    import atexit
    import os
    import subprocess

    mode = "real" if os.environ.get("OPENAI_API_KEY") else "mock"
    os.environ.setdefault("JOBRAWARD_GATEWAY_KEY", "sk-jobradar-local")
    if mode == "real":
        os.environ.setdefault("OPENAI_API_BASE", "https://api.z.ai/api/paas/v4")

    repo_root = Path(__file__).resolve().parents[2]
    cmd = [sys.executable, "-m", "platform_core.gateway.run_gateway"]
    if mode == "mock":
        cmd.append("--mock")
    log_path = repo_root / "data" / "gateway.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log = open(log_path, "ab")
    proc = subprocess.Popen(cmd, cwd=str(repo_root), stdout=log, stderr=log, start_new_session=True)

    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if _gateway_alive(timeout_s=1.0):
            atexit.register(lambda: os.killpg(os.getpgid(proc.pid), 15) if proc.poll() is None else None)
            print(ansi.dim(f"  шлюз не был поднят — запустил сам ({mode}-режим, лог: data/gateway.log); "
                           "остановится при выходе из CLI"))
            return proc.pid
        if proc.poll() is not None:
            print(ansi.red(f"  не смог поднять шлюз — смотри {log_path}"))
            return None
    print(ansi.red("  шлюз не поднялся за 60 с — смотри data/gateway.log"))
    return None


def run_pretty_repl(db: str | None = None, *, args: argparse.Namespace,
                    gateway_client: Any = None) -> int:
    ansi = Ansi(sys.stdout.isatty() and not args.no_color)
    if ansi.on:
        sys.stdout.write("\033[2J\033[H")   # чистый экран: прошлое остаётся в скроллбеке
        sys.stdout.flush()
    db = db or default_db_path()
    sessions = SQLiteSessionStore(db)
    queue = TaskQueue(db)

    from platform_core.interfaces.cli import config_from_args
    config = config_from_args(args)

    from platform_core.observability.tracing import Tracer
    built = build_agent(
        sessions,
        config=config,
        gateway_client=gateway_client if gateway_client is not None else GatewayClient(),
        queue=queue,
        confirm=(lambda command, matches: True) if args.yes else ConfirmInteractive(ansi),
        tracer=None if args.no_trace else Tracer(),
        channel="cli",
    )
    session_id = shared_session(sessions, "cli")
    current_tier = built.tier
    gateway = _unwrap_gateway(built.runner)

    # ввод: prompt_toolkit (автодополнение /команд, история) в tty; иначе голый input()
    pt = None
    if PT_AVAILABLE and sys.stdin.isatty() and not args.no_color:
        try:
            history_dir = Path(db).parent if db != ":memory:" else Path(".")
            history_dir.mkdir(parents=True, exist_ok=True)
            pt = build_prompt_session(history_dir / "cli_history.txt")
        except OSError:
            pt = None

    print()
    print("  " + ansi.bold("JobRadar") + ansi.dim(
        f" · сессия {session_id[:8]} · tier={built.tier} · shell: {built.backend}"))
    print("  " + ansi.dim(f"тулов: {len(built.tools)} · скиллы: {', '.join(built.skills) or '—'}"))
    if not _gateway_alive():
        print("  " + ansi.dim("шлюз не поднят — поднимется сам при первом сообщении "
                              "(или запусти ./run.sh — он держит шлюз отдельным процессом)"))
    print("  " + ansi.dim("/help — команды · текстом — просто говори агенту\n"))

    while True:
        try:
            if pt is not None:
                line = pt.prompt().strip()
            else:
                line = input(ansi.cyan("❯ ") if ansi.on else "> ").strip()
        except EOFError:
            print(ansi.dim("\nдо встречи!"))
            return 0
        except KeyboardInterrupt:
            print(ansi.dim("  (Ctrl+C — выход по /exit)"))
            continue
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
        if low == "/new":
            session_id = sessions.create_session({"source": "cli"})
            print("  " + ansi.green(f"новая сессия: {session_id[:8]} (предыдущая сохранена)"))
            continue
        if low == "/compact":
            if gateway is None:
                print("  " + ansi.red("Error: у раннера нет gateway — компакция недоступна"))
                continue
            print("  " + ansi.dim("сжимаю историю через модель…"))
            stats = compact_session(sessions, session_id, gateway, force=True, keep_recent=6)
            if stats is None:
                print("  " + ansi.dim("сжимать нечего (мало записей)"))
            else:
                print("  " + ansi.green(
                    f"готово: было {stats['summarized_entries']} записей -> сводка + "
                    f"{stats['kept_entries']} последних; "
                    f"токены: {stats['before_tokens']} -> {stats['after_tokens']}"))
            continue
        if low == "/model" or low.startswith("/model "):
            parts = line.split()
            if len(parts) == 1:
                print("  " + ansi.dim(f"текущий тир: {current_tier} "
                                      f"(сменить: /model cheap | /model smart)"))
                continue
            tier = parts[1].lower()
            if tier not in TIERS:
                print("  " + ansi.red(f"неизвестный тир: {tier} (доступны: cheap, smart)"))
                continue
            if gateway is not None and hasattr(gateway, "set_tier"):
                gateway.set_tier(tier)
                current_tier = tier
                print("  " + ansi.green(f"тир переключён: {current_tier} "
                                        f"({'glm-5.3-flash' if tier == 'cheap' else 'glm-5.3'})"))
            else:
                print("  " + ansi.red("у текущего gateway нет переключения тира"))
            continue
        if low.startswith("/"):
            print(ansi.red(f"  неизвестная команда: {line} (см. /help)"))
            continue

        # вопрос уже виден в терминале у промпта ❯ — повторный echo не печатаем

        if not _gateway_alive():
            if _spawn_gateway(ansi) is None:
                print(ansi.red("  ход прерван: без шлюза модель недоступна"))
                continue

        got_output = threading.Event()
        label = {"text": "думает"}
        spinner_stop = threading.Event()
        spinner = threading.Thread(target=_spinner, args=(spinner_stop, ansi, label), daemon=True)
        if ansi.on:  # спиннер только в терминале: при пайпе не мусорим \r
            spinner.start()
        console = Console() if RICH_AVAILABLE else None

        def wake() -> None:
            if not got_output.is_set():
                spinner_stop.set()
                if spinner.ident is not None:
                    spinner.join()
                got_output.set()

        def spin(label_text: str) -> None:
            nonlocal spinner_stop, spinner
            wake()
            label["text"] = label_text
            spinner_stop = threading.Event()
            spinner = threading.Thread(target=_spinner, args=(spinner_stop, ansi, label), daemon=True)
            if ansi.on:
                spinner.start()

        header_shown = False
        answer_chunks: list[str] = []

        def print_tool_started(event: dict) -> None:
            args_shown = str(event.get("arguments", ""))
            if len(args_shown) > 90:
                args_shown = args_shown[:90] + "…"
            if console:
                line = Text()
                line.append(f"⏺ {event.get('name', '')}", style="yellow")
                line.append(f"({args_shown})", style="dim")
                console.print(line)
            else:
                print(render_event(event, ansi))

        def print_tool_finished(event: dict) -> None:
            preview = str(event.get("result_preview", "")).replace("\n", " ")
            if len(preview) > TRUNC:
                preview = preview[:TRUNC] + "…"
            ok = bool(event.get("ok"))
            if console:
                line = Text()
                line.append("  ⎿ ", style="dim")
                line.append(("✔ " if ok else "✖ ") + preview,
                            style="green" if ok else "red")
                console.print(line)
            else:
                paint = ansi.green if ok else ansi.red
                print("  " + ansi.dim("⎿  ") + paint(("✔ " if ok else "✖ ") + preview))

        try:
            for event in built.runner.run(session_id, line):
                kind = event.get("type", "")
                if kind == "tool_call_started":
                    wake()
                    if header_shown:
                        print()
                        header_shown = False
                    print_tool_started(event)
                    spin("думает")
                elif kind == "tool_call_finished":
                    wake()
                    print_tool_finished(event)
                    spin("думает")
                elif kind == "text_delta":
                    if not header_shown:
                        wake()
                        if console:
                            console.print("⏺ JobRadar", style="bold blue")
                        else:
                            print(ansi.accent("● ") + ansi.dim("JobRadar"))
                        header_shown = True
                        spin("пишет")
                    answer_chunks.append(event.get("text", ""))
                elif kind == "error":
                    wake()
                    message = str(event.get("message", ""))
                    if console:
                        console.print(f"  ✗ ошибка: {message}", style="red")
                    else:
                        print("  " + ansi.red(f"✗ ошибка: {message}"))
                elif kind == "run_finished":
                    wake()
                    answer = "".join(answer_chunks).strip()
                    if answer:
                        if console:
                            console.print(Markdown(answer))
                        else:
                            print(answer)
                    usage = event.get("usage") or {}
                    tail = (f"  ⎿ итераций: {event.get('iterations', '?')} · "
                            f"токены: {usage.get('prompt_tokens', '?')}+{usage.get('completion_tokens', '?')}")
                    if console:
                        console.print(tail, style="dim")
                    else:
                        print(ansi.dim(tail))
        except KeyboardInterrupt:
            print(ansi.dim("\n  ход прерван"))
        finally:
            wake()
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
    _load_env_file(Path(__file__).resolve().parents[2] / ".env")  # как run.sh: ключи из .env
    return run_pretty_repl(args.db, args=args)


if __name__ == "__main__":
    raise SystemExit(main())
