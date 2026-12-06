"""Web-оболочка агента: чат в браузере поверх контракта AgentRunner (как CLI и TG).

Запуск (шлюз должен работать — проще всего через ``./run.sh --web``):

    python -m platform_core.interfaces.web_ui          # http://127.0.0.1:8080

Тот же агент, что в CLI/TG: общая память (SQLite), тулы, скиллы, compaction,
трассировка. События прогона (contracts/agent_runner.py v1.2) стримятся в браузер
построчно (NDJSON). Опасные shell-команды: --yes подтверждает автоматически,
иначе — BLOCKED (как в CLI без confirm-колбэка).
"""
from __future__ import annotations

import argparse
import json
import threading
from pathlib import Path
from typing import Any, Iterator

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

from platform_core.agent_setup import AgentConfig, build_agent
from platform_core.gateway.client import GatewayClient
from platform_core.interfaces.context import default_db_path, shared_session
from platform_core.interfaces.task_queue import TaskQueue
from platform_core.memory.session_store import SQLiteSessionStore

from agent_core.compaction import context_report

STATIC_HTML = Path(__file__).resolve().parent / "web_static" / "index.html"


class ChatIn(BaseModel):
    """Тело запроса /api/chat (на уровне модуля: FastAPI резолвит аннотации по globals)."""

    message: str
    session_id: str | None = None


def create_app(built: Any, sessions: Any, *, source: str = "web",
               max_tokens: int = 200_000, keep_recent: int = 6) -> FastAPI:
    """Собирает FastAPI-приложение вокруг собранного агента (инъекция для тестов)."""
    app = FastAPI(title="JobRadar Web UI")
    app.state.max_tokens = max_tokens
    app.state.keep_recent = keep_recent
    lock = threading.Lock()          # один ход агента одновременно
    app.state.turn_lock = lock       # наружу для тестов
    last_session = {"id": None}

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return STATIC_HTML.read_text(encoding="utf-8")

    @app.get("/api/info")
    def info() -> dict:
        return {
            "tools": built.tools,
            "skills": built.skills,
            "mcp": built.mcp_attached,
            "backend": built.backend,
            "tier": built.tier,
        }

    @app.get("/api/history/{session_id}")
    def history(session_id: str) -> dict:
        return {"entries": sessions.get_messages(session_id)}

    @app.get("/api/context")
    def context(session_id: str | None = None) -> dict:
        sid = session_id or last_session["id"] or shared_session(sessions, source)
        entries = sessions.get_messages(sid)
        report = context_report(entries, max_tokens=max_tokens, keep_recent=keep_recent)
        return {"session_id": sid, **report}

    @app.post("/api/chat")
    def chat(body: ChatIn) -> StreamingResponse:
        if not lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="агент уже отвечает — дождись завершения хода")

        def stream() -> Iterator[str]:
            try:
                sid = body.session_id or last_session["id"] or shared_session(sessions, source)
                last_session["id"] = sid
                yield json.dumps({"type": "session", "session_id": sid}, ensure_ascii=False) + "\n"
                try:
                    for event in built.runner.run(sid, body.message):
                        yield json.dumps(event, ensure_ascii=False, default=str) + "\n"
                except Exception as exc:  # noqa: BLE001 - ошибка прогона -> событие в UI
                    yield json.dumps(
                        {"type": "error", "message": str(exc), "error_type": type(exc).__name__},
                        ensure_ascii=False,
                    ) + "\n"
            finally:
                lock.release()

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="JobRadar web UI (agent shell)")
    parser.add_argument("--db", default=None, help="общая SQLite (память+очередь)")
    parser.add_argument("--workspace", default=None, help="рабочая папка агента (jail)")
    parser.add_argument("--tier", default=None, choices=("cheap", "smart"))
    parser.add_argument("--mcp", default="extcal,gh", help="MCP-серверы через запятую; none")
    parser.add_argument("--executor", default=None, choices=("local", "docker"))
    parser.add_argument("--no-shell", action="store_true")
    parser.add_argument("--no-web", action="store_true")
    parser.add_argument("--no-fs", action="store_true")
    parser.add_argument("--no-reminders", action="store_true")
    parser.add_argument("--yes", action="store_true", help="авто-подтверждение опасных команд")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--no-trace", action="store_true")
    args = parser.parse_args(argv)

    for stream_name in ("stdout", "stderr"):
        stream = getattr(__import__("sys"), stream_name)
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    db = args.db or default_db_path()
    sessions = SQLiteSessionStore(db)
    queue = TaskQueue(db)

    overrides: dict[str, Any] = {"fs": not args.no_fs, "shell": not args.no_shell,
                                 "web": not args.no_web, "reminders": not args.no_reminders}
    if args.workspace:
        overrides["workspace_root"] = Path(args.workspace)
    if args.tier:
        overrides["tier"] = args.tier
    if args.executor:
        overrides["executor_backend"] = args.executor
    mcp = [s.strip() for s in args.mcp.split(",") if s.strip()] or None
    config = AgentConfig.from_env(mcp=mcp, **overrides)

    from platform_core.observability.tracing import Tracer
    tracer = None if args.no_trace else Tracer()
    confirm = (lambda command, matches: True) if args.yes else None

    built = build_agent(
        sessions,
        config=config,
        gateway_client=GatewayClient(),
        queue=queue,
        confirm=confirm,
        tracer=tracer,
        channel="web",
    )

    import uvicorn
    app = create_app(built, sessions, max_tokens=config.compaction_max_tokens or 200_000,
                     keep_recent=config.compaction_keep_recent)
    print(f"[web] http://{args.host}:{args.port} · тулов: {len(built.tools)} · "
          f"скиллы: {', '.join(built.skills) or '—'} · MCP: {', '.join(built.mcp_attached) or '—'}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
