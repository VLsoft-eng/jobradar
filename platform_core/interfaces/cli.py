"""CLI-интерфейс H3: REPL поверх общей памяти и очереди (ТЗ: интерфейс №1).

Запуск (из корня репо, в venv):

    python -m platform_core.interfaces.cli                     # заглушка EchoRunner
    python -m platform_core.interfaces.cli --runner agent      # настоящий агент (C1–C5)

Агенту нужны шлюз (H1) и — для содержательных диалогов — живой провайдер; на
мок-шлюзе ход = один tool_call echo + финальная фраза (контракт gateway v1.3).
Общая память и очередь — одна SQLite-БД с Telegram (F9.2).
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from typing import Any, Callable

from platform_core.agent_setup import AgentConfig, BuiltAgent, build_agent
from platform_core.gateway.client import GatewayClient, GatewayError
from platform_core.memory.session_store import SQLiteSessionStore
from platform_core.observability.tracing import Tracer
from platform_core.reminders.reminders import run_deliverer

from .context import default_db_path, shared_session
from .echo_runner import EchoRunner
from .task_queue import TaskQueue

RUNNER_ECHO, RUNNER_AGENT = "echo", "agent"
RUNNERS = (RUNNER_ECHO, RUNNER_AGENT)

RunnerFactory = Callable[[SQLiteSessionStore], Any]
DelivererFactory = Callable[[TaskQueue, Callable[[Any, str], None]], Any]

#: подтверждение опасной shell-команды в CLI: y / yes / да
YES = {"y", "yes", "да", "д"}


def default_runner_factory(sessions: SQLiteSessionStore) -> Any:
    return EchoRunner(sessions)


def run_turn(runner: Any, session_id: str, user_input: str, out: Any,
             info: dict[str, Any] | None = None) -> str:
    """Один ход пользователя: печатает поток событий агента, возвращает полный текст.

    ``info`` (необязательно) — накопитель: ``info["error"]`` = сообщение ошибки прогона.
    """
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
            if info is not None:
                info["error"] = str(event.get("message", ""))
    out.write("\n")
    return "".join(text_parts)


def make_cli_confirm(input_fn: Callable[[str], str], out: Any) -> Callable[[str, list], bool]:
    """Подтверждение опасной команды вопросом в терминале."""

    def confirm(command: str, matches: list) -> bool:
        out.write("\n[подтверждение] агент хочет выполнить потенциально опасную команду:\n"
                  f"  {command}\n"
                  f"  сработали правила: {', '.join(matches)}\n"
                  "Разрешить? [y/N]: ")
        out.flush()
        return input_fn("").strip().lower() in YES

    return confirm


def make_fs_ask(input_fn: Callable[[str], str], out: Any) -> Callable[[str, str], bool]:
    """Подтверждение изменения файла вопросом в терминале (режим ask)."""

    def ask(tool_name: str, path: str) -> bool:
        out.write(f"\n[подтверждение] агент изменит «{path}» (тул {tool_name})\n")
        out.write("  разрешить? [y/N] ")
        out.flush()
        try:
            return input_fn("").strip().lower() in YES
        except (EOFError, KeyboardInterrupt):
            return False

    return ask


def describe_gateway(client: GatewayClient | None) -> str:
    """Строка состояния шлюза для баннера (и подсказка, если он не готов)."""
    if client is None:
        return ""
    try:
        models = client.list_models()
    except GatewayError as exc:
        return (f"шлюз: НЕДОСТУПЕН ({exc}) — вызовы модели упадут.\n"
                "  поднять мок-шлюз: python -m platform_core.gateway.run_gateway --mock")
    if "jobradar-mock" in models:
        return ("шлюз: МОК-режим — ответы детерминированные, без смысла "
                "(ход = tool_call echo + «mock-ok»); живой провайдер — реальный режим")
    return f"шлюз: ok, маршруты: {', '.join(models)}"


def run_repl(db_path: Any = None, *, runner_factory: RunnerFactory | None = None,
             agent_config: AgentConfig | None = None, gateway_client: GatewayClient | None = None,
             source: str = "cli", input_fn: Callable[[str], str] = input, out: Any = None,
             intro: str | None = None, deliverer: DelivererFactory | None = None,
             tracer: Tracer | None = None) -> None:
    out = out if out is not None else sys.stdout
    path = db_path or default_db_path()
    sessions = SQLiteSessionStore(path)
    queue = TaskQueue(path)
    session_id = shared_session(sessions, source)

    agent: BuiltAgent | None = None
    if agent_config is not None:
        agent = build_agent(
            sessions, config=agent_config, gateway_client=gateway_client, queue=queue,
            confirm=make_cli_confirm(input_fn, out),
            fs_confirm=make_fs_ask(input_fn, out),
            tracer=tracer, channel="local",
        )
        runner = agent.runner
        banner = agent.describe()
    else:
        runner = (runner_factory or default_runner_factory)(sessions)
        banner = "режим: echo — заглушка AgentRunner (повторяет ввод); настоящий агент: --runner agent"
    if intro is not None:
        out.write(intro)
    out.write(f"JobRadar CLI · сессия {session_id[:8]} · команды: /tools /history /tasks /exit\n")
    out.write(banner + "\n")

    # B2: доставка напоминаний канала local — фоном, печатью в этот же терминал
    stop = threading.Event()
    deliverer = deliverer or (lambda q, sink: run_deliverer(
        q, sink=sink, channel="local", poll_s=0.5, stop=stop))
    worker = threading.Thread(target=deliverer, args=(queue, lambda task, text: _notify(out, text)),
                              daemon=True)
    worker.start()
    try:
        _repl_loop(sessions, queue, runner, session_id, input_fn, out, agent)
    finally:
        stop.set()
        worker.join(timeout=3)  # сначала дождаться цикла, потом закрывать БД (гонка на Windows)
        if agent is not None:
            agent.close()
        queue.close()
        sessions.close()


def _repl_loop(sessions: SQLiteSessionStore, queue: TaskQueue, runner: Any, session_id: str,
               input_fn: Callable[[str], str], out: Any, agent: BuiltAgent | None) -> None:
    while True:
        try:
            line = input_fn("jobradar> ")
        except EOFError:
            break
        except KeyboardInterrupt:
            out.write("\n(для выхода — /exit)\n")
            continue
        line = line.strip()
        if not line:
            continue
        if line in {"/exit", "/quit", "exit"}:
            break
        if line == "/history":
            for message in sessions.get_messages(session_id):
                out.write(f"  [{message['role']}] {message['content']}\n")
            continue
        if line == "/tasks":
            tasks = queue.list()
            if not tasks:
                out.write("  очередь пуста\n")
            for task in tasks:
                due = _format_ts(task.run_at)
                out.write(f"  [{task.status}] {task.kind} → {task.channel} в {due} "
                          f"{task.payload.get('text', task.payload)} (id {task.id[:8]})\n")
            continue
        if line == "/tools":
            names = agent.tools if agent is not None else []
            out.write("  " + (", ".join(names) if names else "(echo: тулов нет)") + "\n")
            continue
        try:
            run_turn(runner, session_id, line, out)
        except KeyboardInterrupt:  # прерывание хода не закрывает сессию
            out.write("\n[прервано]\n")


def _format_ts(ts: float) -> str:
    return time.strftime("%d.%m %H:%M", time.localtime(ts))


def _notify(out: Any, text: str) -> None:
    out.write(f"\n[НАПОМИНАНИЕ] {text}\njobradar> ")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="JobRadar CLI (H3)")
    parser.add_argument("--db", default=None, help="путь к общей SQLite (память+очередь)")
    parser.add_argument("--runner", choices=RUNNERS, default=os.environ.get("JOBRADAR_RUNNER", RUNNER_ECHO),
                        help="echo (заглушка, по умолчанию) | agent (настоящий цикл C1–C5)")
    parser.add_argument("--workspace", default=None, help="рабочая папка агента (jail для файлов и shell)")
    parser.add_argument("--tier", default=None, choices=("cheap", "smart"), help="уровень модели")
    parser.add_argument("--mcp", default=None,
                        help="MCP-серверы через запятую: extcal,cal,gh; «none» — без них")
    parser.add_argument("--executor", default=None, choices=("local", "docker"),
                        help="бэкенд shell (иначе env JOBRADAR_EXECUTOR_BACKEND, default local)")
    parser.add_argument("--no-shell", action="store_true", help="без shell-тула")
    parser.add_argument("--no-web", action="store_true", help="без веб-тулов")
    parser.add_argument("--no-fs", action="store_true", help="без файловых тулов")
    parser.add_argument("--no-reminders", action="store_true", help="без тула set_reminder")
    parser.add_argument("--no-trace", action="store_true", help="без трассировки прогонов (H5)")
    return parser


def config_from_args(args: argparse.Namespace) -> AgentConfig:
    mcp = None if args.mcp is None else ([] if args.mcp.strip().lower() == "none"
                                         else args.mcp.split(","))
    overrides: dict[str, Any] = {}
    if args.workspace:
        overrides["workspace_root"] = args.workspace
    if args.tier:
        overrides["tier"] = args.tier
    if args.executor:
        overrides["executor_backend"] = args.executor
    for flag, key in (("--no-shell", "shell"), ("--no-web", "web"),
                      ("--no-fs", "fs"), ("--no-reminders", "reminders")):
        if getattr(args, flag.lstrip("-").replace("-", "_")):
            overrides[key] = False
    return AgentConfig.from_env(mcp=mcp, **overrides)


def main(argv: list[str] | None = None) -> int:
    from .cli_pretty import _load_env_file  # лениво: cli_pretty сам импортирует .cli

    _load_env_file(default_db_path().parent.parent / ".env")
    # dev-дефолт как в run.sh/pretty: чтобы plain CLI ходил в шлюз без ручных экспортов
    os.environ.setdefault("JOBRAWARD_GATEWAY_KEY", "sk-jobradar-local")
    args = build_arg_parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # вывод в файл/пайп на Windows — не падать на юникоде
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if args.runner == RUNNER_AGENT:
        client = GatewayClient()
        print(describe_gateway(client))
        tracer = None if args.no_trace else Tracer()
        run_repl(args.db, agent_config=config_from_args(args), gateway_client=client,
                 tracer=tracer)
    else:
        run_repl(args.db)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nвыход")
        raise SystemExit(130)
