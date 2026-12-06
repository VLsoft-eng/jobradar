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

from agent_core.compaction import compact_session, context_report
from agent_core.llm.gateway_adapter import GatewayLLMGateway
from agent_core.skills.store import SkillStore
from agent_core.tools.fs import FileSystemTools

SPINNER_FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
TRUNC = 160
TIERS = ("cheap", "smart")

#: слэш-команды оболочки: имя -> описание (для /help и автодополнения)
SLASH_COMMANDS = {
    "/help": "список команд",
    "/tools": "какие тулы подключены",
    "/skills": "установленные скиллы",
    "/skill-new": "каркас нового скилла: /skill-new <name>",
    "/context": "заполненность контекстного окна",
    "/history": "транскрипт текущей сессии",
    "/tasks": "очередь задач (напоминания и др.)",
    "/resume": "перейти к сохранённой сессии: /resume <№ | префикс id>",
    "/new": "новая сессия (текущая сохраняется)",
    "/compact": "сжать историю через модель",
    "/model": "тир модели: cheap (5.3-flash) | smart (5.3)",
    "/access": "режим изменений: /access ask | full",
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
    """Подсказки при наборе: '/' -> команды + скиллы, '/e' -> exit, '/resume ' -> id сессий.

    ``skill_names_fn`` — свежий список скиллов (имя, описание): новый скилл
    появляется в автодополнении сразу, без перезапуска. ``resume_ids_fn`` —
    id сохранённых сессий для аргумента /resume.
    """

    def __init__(self, skill_names_fn=None, resume_ids_fn=None) -> None:
        self.skill_names_fn = skill_names_fn
        self.resume_ids_fn = resume_ids_fn

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if not text.startswith("/"):
            return
        if text.startswith("/resume ") and self.resume_ids_fn:
            rest = text[len("/resume "):]
            try:
                ids = self.resume_ids_fn() or []
            except Exception:  # noqa: BLE001 - подсказки не должны ронять ввод
                ids = []
            for sid in ids:
                if sid.startswith(rest):
                    yield Completion(sid, start_position=-len(rest), display=sid[:8])
            return
        entries: list = list(SLASH_COMMANDS.items())
        if self.skill_names_fn:
            try:
                for name, description in self.skill_names_fn():
                    entries.append((f"/{name}", description or "скилл"))
            except Exception:  # noqa: BLE001 - подсказки не должны ронять ввод
                pass
        for command, description in entries:
            if command.startswith(text) and command != text:
                yield Completion(command, start_position=-len(text),
                                 display=command, display_meta=description)


def build_prompt_session(history_path: Path, skill_names_fn=None, resume_ids_fn=None):
    """PromptSession с автодополнением /команд + /скиллов, /resume и историей ввода."""
    return PromptSession(
        message=PT_ANSI("\x1b[36m❯ \x1b[0m"),
        completer=SlashCompleter(skill_names_fn=skill_names_fn, resume_ids_fn=resume_ids_fn),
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
  /skills           — установленные скиллы (имя · описание · файл)
  /skill-new <name> — каркас нового скилла (затем заполни SKILL.md или попроси агента)
  /context          — заполненность контекстного окна текущей сессии
  /history          — транскрипт текущей сессии
  /tasks            — очередь задач (напоминания и др.)
  /new              — новая сессия (текущая сохраняется)
  /resume [№|id]    — список сессий / прыжок к сохранённой (прыгай между CLI, TG и вебом)
  /compact          — сжать историю текущей сессии (суммаризация через модель)
  /model [tier]     — показать/сменить тир модели: cheap (5.3-flash) | smart (5.3)
  /access [режим]   — ask: подтверждать изменения файлов; full: делать всё сам
  /exit             — выход
  всё остальное — просто текст: агент поймёт и позовёт нужные тулы\
"""


def _skill_save_result(path: Path) -> str:
    return (f"OK: скилл сохранён: {path}. Он сразу доступен через load_skill — "
            "скажи пользователю имя скилла и как его вызвать.")


def _gateway_alive(timeout_s: float = 2.0) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen("http://127.0.0.1:4000/health/liveliness", timeout=timeout_s) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001 - любой сетевой сбой = шлюз недоступен
        return False


def _load_env_file(path: Path) -> None:
    """Прочитать .env (KEY=VALUE) как setdefault — экспорты шелла приоритетнее.

    Inline-комментарии (`VALUE   # пояснение`) отрезаются — иначе хвост комментария
    прилипает к значению (реальный кейс: CALDAV_URL из шаблона → 400 от Radicale).
    Значения в кавычках берутся целиком, без отрезания.
    """
    import os

    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        else:
            value = value.split(" #")[0].strip()
        if not value:
            continue  # пусто в .env = «не задано» → действует dev-дефолт, а не пустая строка
        os.environ.setdefault(key, value)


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
            atexit.register(lambda: _terminate_tree(proc) if proc.poll() is None else None)
            print(ansi.dim(f"  шлюз не был поднят — запустил сам ({mode}-режим, лог: data/gateway.log); "
                           "остановится при выходе из CLI"))
            return proc.pid
        if proc.poll() is not None:
            print(ansi.red(f"  не смог поднять шлюз — смотри {log_path}"))
            return None
    # таймаут: прибить ребёнка — иначе он поднимется позже и останется сиротой,
    # заняв порт 4000 (следующий запуск будет молча ходить в него)
    _terminate_tree(proc)
    print(ansi.red("  шлюз не поднялся за 60 с — смотри data/gateway.log"))
    return None


def _terminate_tree(proc: "subprocess.Popen") -> None:
    """Убить дочерний шлюз кроссплатформенно: killpg на POSIX, taskkill /T на Windows
    (litellm-CLI может плодить детей; сирота на порту 4000 перехватывает трафик)."""
    import os as _os
    import subprocess as _subprocess

    if proc.poll() is not None:
        return
    try:
        if _os.name == "nt":
            _subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                            capture_output=True, timeout=10)
        elif hasattr(_os, "killpg"):
            _os.killpg(_os.getpgid(proc.pid), 15)
        else:
            proc.terminate()
        proc.wait(timeout=10)
    except (ProcessLookupError, PermissionError, _subprocess.TimeoutExpired, OSError):
        proc.kill()


def run_pretty_repl(db: str | None = None, *, args: argparse.Namespace,
                    gateway_client: Any = None) -> int:
    ansi = Ansi(sys.stdout.isatty() and not args.no_color)
    console = Console() if RICH_AVAILABLE else None
    if ansi.on:
        sys.stdout.write("\033[2J\033[H")   # чистый экран: прошлое остаётся в скроллбеке
        sys.stdout.flush()
    db = db or default_db_path()
    sessions = SQLiteSessionStore(db)
    queue = TaskQueue(db)

    from platform_core.interfaces.cli import config_from_args
    config = config_from_args(args)
    if getattr(args, "skills_dir", None):  # пользовательский каталог — последним (туда идёт save)
        config.skills_dirs = tuple(config.skills_dirs) + (Path(args.skills_dir),)

    # --- доступ: ask (подтверждать изменения файлов) | full (делать всё сам) ---
    access = {"mode": "full" if (getattr(args, "mode", "ask") == "full" or args.yes) else "ask"}

    def shell_confirm(command: str, matches: list) -> bool:
        return access["mode"] == "full" or ConfirmInteractive(ansi)(command, matches)

    workspace_root = Path(args.workspace) if args.workspace else default_db_path().parent / "workspace"
    fs_tools = FileSystemTools(workspace_root)

    def fs_gate(tool_name: str, fn):
        def handler(arguments: dict) -> str:
            if access["mode"] == "ask":
                path = str(arguments.get("path", ""))
                print(ansi.yellow(f"⚠ {tool_name}: агент изменит «{path}»"))
                try:
                    answer = input(ansi.yellow("  разрешить? [y/N] ")).strip().lower()
                except (EOFError, KeyboardInterrupt):
                    answer = ""
                if answer not in ("y", "yes", "д", "да"):
                    return f"BLOCKED: пользователь отклонил {tool_name} {path}"
            return fn(arguments)
        return handler

    from platform_core.observability.tracing import Tracer
    built = build_agent(
        sessions,
        config=config,
        gateway_client=gateway_client if gateway_client is not None else GatewayClient(),
        queue=queue,
        confirm=shell_confirm,
        tracer=None if args.no_trace else Tracer(),
        channel="cli",
    )
    session_id = shared_session(sessions, "cli")
    current_tier = built.tier
    gateway = _unwrap_gateway(built.runner)
    skill_store = SkillStore(config.skills_dirs)

    if built.registry is not None:
        for fs_tool, fs_fn in (("write_file", fs_tools.write), ("edit_file", fs_tools.edit)):
            built.registry.replace(fs_tool, fs_gate(fs_tool, fs_fn))

    # статус-строка: шкала контекста + сессия/тир; пересчитывается на каждый промпт
    max_tokens = config.compaction_max_tokens or 200_000
    keep_recent = config.compaction_keep_recent

    def context_gauge_short() -> str:
        report = context_report(sessions.get_messages(session_id),
                                max_tokens=max_tokens, keep_recent=keep_recent)
        percent = int(min(report["percent"], 100))
        filled = percent // 10
        bar = "█" * filled + "░" * (10 - filled)
        color = "32" if percent < 60 else ("33" if percent < 85 else "31")
        return ansi._c(color, f"[{bar}] {percent}%")

    # агент умеет создавать скиллы: тул skill_save пишет SKILL.md (hot-reload)
    if built.registry is not None and config.skills_dirs:
        built.registry.register(
            "skill_save",
            "Создать или обновить скилл (SKILL.md). name — kebab-case; description — "
            "когда и зачем применять; body — пошаговая инструкция для агента. "
            "После сохранения скилл сразу доступен через load_skill.",
            lambda a: _skill_save_result(
                skill_store.save(str(a.get("name", "")), str(a.get("description", "")),
                                 str(a.get("body", "")))),
            parameters={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "kebab-case имя"},
                    "description": {"type": "string", "description": "когда применять"},
                    "body": {"type": "string", "description": "пошаговая инструкция"},
                },
                "required": ["name", "description", "body"],
            },
        )

    # ввод: prompt_toolkit (автодополнение /команд, история) в tty; иначе голый input()
    pt = None
    if PT_AVAILABLE and sys.stdin.isatty() and not args.no_color:
        try:
            history_dir = Path(db).parent if db != ":memory:" else Path(".")
            history_dir.mkdir(parents=True, exist_ok=True)
            pt = build_prompt_session(
                history_dir / "cli_history.txt",
                skill_names_fn=lambda: [(s.name, s.description or "")
                                        for s in skill_store.list()],
                resume_ids_fn=lambda: [s["session_id"] for s in sessions.list_sessions()],
            )
        except OSError:
            pt = None

    print()
    print("  " + ansi.bold("JobRadar") + ansi.dim(
        f" · сессия {session_id[:8]} · tier={built.tier} · shell: {built.backend}"))
    print("  " + ansi.dim(f"тулов: {len(built.tools)} · скиллы: {', '.join(built.skills) or '—'}"
                          f" · доступ: {access['mode']}"))
    if not _gateway_alive():
        print("  " + ansi.dim("шлюз не поднят — поднимется сам при первом сообщении "
                              "(или запусти ./run.sh — он держит шлюз отдельным процессом)"))
    print("  " + ansi.dim("/help — команды · текстом — просто говори агенту\n"))

    while True:
        try:
            if pt is not None:
                line = pt.prompt().strip()
            else:
                line = input(ansi.cyan("❯ ") + ansi.dim(context_gauge_short()) + " ").strip()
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
        if low == "/skills" or low.startswith("/skills "):
            skills = skill_store.list()
            if not skills:
                print("  " + ansi.dim("скиллов нет. Создай: попроси агента "
                                      "или /skill-new <name>"))
                continue
            print("  " + ansi.dim(f"скиллы ({len(skills)}): invoke через тул load_skill"))
            for skill in skills:
                desc = (skill.description or "(без описания)")[:90]
                print("  " + ansi.yellow(skill.name) + ansi.dim(f" — {desc}"))
                print("  " + ansi.dim(f"    {skill.path}"))
            continue
        if low.startswith("/skill-new"):
            parts = line.split(maxsplit=1)
            name = parts[1].strip() if len(parts) > 1 else ""
            if not name:
                print("  " + ansi.dim("использование: /skill-new <name> (kebab-case)"))
                continue
            try:
                path = skill_store.save(
                    name,
                    "TODO: опиши, когда и зачем применять скилл",
                    "1. Шаг первый.\n2. Шаг второй.\n(заполни меня: отредактируй файл "
                    "или попроси агента «допиши скилл <name>»)",
                )
            except ValueError as exc:
                print("  " + ansi.red(f"Error: {exc}"))
                continue
            print("  " + ansi.green(f"каркас создан: {path}"))
            print("  " + ansi.dim("заполни description и шаги — скилл сразу появится "
                                  "в /skills и в каталоге агента"))
            continue
        if low == "/context":
            entries = sessions.get_messages(session_id)
            report = context_report(entries, max_tokens=config.compaction_max_tokens or 200_000,
                                    keep_recent=config.compaction_keep_recent)
            percent = int(min(report["percent"], 100))
            filled = percent // 10
            bar = "█" * filled + "░" * (10 - filled)
            style = "green" if percent < 60 else ("yellow" if percent < 85 else "red")
            state = ("превышен порог — авто-компакция при следующем ходе"
                     if report["would_compact"] else
                     ("близко к порогу" if percent >= 85 else "норма"))
            roles = ", ".join(f"{role}: {tokens}"
                              for role, tokens in sorted(report["by_role"].items()))
            if console:
                console.print(f"контекст: [bold]{report['total_tokens']}[/bold] / "
                              f"{report['max_tokens']} токенов ({report['percent']}%)  "
                              f"[{bar}] {state}", style=style)
                console.print(f"  записей: {report['entries']} ({roles})", style="dim")
                summary = "да" if report["has_summary"] else "нет"
                console.print(f"  сводка в транскрипте: {summary} · оценка ~4 символа/токен · "
                              "ручное сжатие: /compact · окно модели (GLM-5.3): ~1M токенов — "
                              "порог выше = реже сжатие", style="dim")
            else:
                print(f"  контекст: {report['total_tokens']} / {report['max_tokens']} токенов "
                      f"({report['percent']}%) [{bar}] {state}")
                print("  " + ansi.dim(f"записей: {report['entries']} ({roles}) · "
                                      f"сводка: {'да' if report['has_summary'] else 'нет'}"))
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
        if low == "/resume" or low.startswith("/resume "):
            parts = line.split(None, 1)
            arg = parts[1].strip() if len(parts) > 1 else ""
            all_sessions = sessions.list_sessions()      # новые сверху
            if not all_sessions:
                print("  " + ansi.dim("сохранённых сессий нет"))
                continue
            if not arg:
                print("  " + ansi.bold("сессии (новые сверху) — /resume <№ или префикс id>:"))
                for index, item in enumerate(all_sessions, 1):
                    sid = item["session_id"]
                    entries = sessions.get_messages(sid)
                    preview = next((str(e["content"])[:60] for e in entries
                                    if e["role"] == "user"), "(пустая)")
                    source = (item.get("meta") or {}).get("source", "?")
                    mark = ansi.green(" ← текущая") if sid == session_id else ""
                    print("  " + ansi.yellow(f"{index}.") + f" {sid[:8]} · "
                          + ansi.dim(f"{len(entries)} зап. · {source} · «{preview}»") + mark)
                continue
            chosen = None
            if arg.isdigit():
                index = int(arg)
                if 1 <= index <= len(all_sessions):
                    chosen = all_sessions[index - 1]["session_id"]
            else:
                matches = [s["session_id"] for s in all_sessions
                           if s["session_id"].startswith(arg)]
                if len(matches) == 1:
                    chosen = matches[0]
                elif len(matches) > 1:
                    print(ansi.red(f"  префикс '{arg}' неоднозначен: {len(matches)} сессий"))
                    continue
            if chosen is None:
                print(ansi.red(f"  сессия '{arg}' не найдена (/resume — список)"))
                continue
            if chosen == session_id:
                print("  " + ansi.dim("это и есть текущая сессия"))
                continue
            session_id = chosen
            print("  " + ansi.green(f"переключился на сессию {session_id[:8]} "
                                    f"({len(sessions.get_messages(session_id))} записей)"))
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
        if low == "/access" or low.startswith("/access "):
            parts = line.split()
            if len(parts) == 1:
                detail = ("изменения файлов — с подтверждением, опасный shell — [y/N]"
                          if access["mode"] == "ask" else "полный доступ — без вопросов")
                print("  " + ansi.dim(f"текущий режим: {access['mode']} ({detail}); "
                                      "сменить: /access ask | /access full"))
                continue
            new_mode = parts[1].lower()
            if new_mode not in ("ask", "full"):
                print("  " + ansi.red(f"неизвестный режим: {new_mode} (доступны: ask, full)"))
                continue
            access["mode"] = new_mode
            result = ("изменения файлов — с подтверждением" if new_mode == "ask"
                      else "полный доступ — без вопросов")
            print("  " + ansi.green(f"режим доступа: {new_mode} ({result})"))
            continue
        if low.startswith("/"):
            # /<имя-скилла> [аргументы] = явно вызвать скилл (как команды в Claude Code)
            parts = line[1:].split(None, 1)
            token = parts[0].lower() if parts else ""
            skill = skill_store.get(token) if token else None
            if skill is None:
                print(ansi.red(f"  неизвестная команда: {line} (см. /help)"))
                continue
            rest = parts[1] if len(parts) > 1 else ""
            line = f"Примени скилл {skill.name}" + (f": {rest}" if rest else "")
            low = line.lower()

        # вопрос уже виден в терминале у промпта ❯ — повторный echo не печатаем

        if not _gateway_alive():
            if _spawn_gateway(ansi) is None:
                print(ansi.red("  ход прерван: без шлюза модель недоступна"))
                continue

        label = {"text": "думает"}
        spinner_stop = threading.Event()
        # console создан наверху функции (нужен и слэш-командам до первого хода)
        spinner = threading.Thread(target=_spinner, args=(spinner_stop, ansi, label), daemon=True)
        if ansi.on:  # спиннер только в терминале: при пайпе не мусорим \r
            spinner.start()
        console = Console() if RICH_AVAILABLE else None

        def wake() -> None:
            # без защёлки: спиннер может перезапускаться (перезапуск метки),
            # каждый wake обязан глушить АКТУАЛЬНЫЙ поток
            spinner_stop.set()
            if spinner.ident is not None:
                spinner.join()

        def spin(label_text: str) -> None:
            nonlocal spinner_stop, spinner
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
                        spin("думает")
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
                        report = context_report(sessions.get_messages(session_id),
                                                max_tokens=max_tokens, keep_recent=keep_recent)
                        console.print(tail + f" · контекст {report['percent']}%", style="dim")
                    else:
                        print(ansi.dim(tail + " · " + context_gauge_short()))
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
    parser.add_argument("--skills-dir", default=None,
                        help="доп. каталог скиллов (поверх встроенного skills/)")
    parser.add_argument("--executor", default=None, choices=("local", "docker"))
    parser.add_argument("--no-shell", action="store_true")
    parser.add_argument("--no-web", action="store_true")
    parser.add_argument("--no-fs", action="store_true")
    parser.add_argument("--no-reminders", action="store_true")
    parser.add_argument("--yes", action="store_true", help="авто-подтверждение опасных команд")
    parser.add_argument("--mode", default="ask", choices=("ask", "full"),
                        help="full: агент делает всё сам (файлы и команды без вопросов)")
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
