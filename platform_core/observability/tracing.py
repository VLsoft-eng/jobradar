"""JSONL-трейсер прогонов: trace = прогон агента, span = этап (LLM-вызов, тул).

Формат строки: {"ts", "level", "trace_id", "span_id", "parent_span_id", "name",
"status", "duration_ms", "attrs"} — читается grep/jq, совместим по смыслу с OTel.
LLM-usage в attrs приходит из леджера (client пишет usage в attrs спана).

``TracedRunner`` — декоратор любого AgentRunner (контракт agent_runner): пишет
трассу на каждый прогон — события тулов с длительностью и суммарный usage. Именно
он даёт DoD H5 «прогон ядра виден end-to-end с расходом токенов».
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


def default_log_path() -> Path:
    env = os.environ.get("JOBRAWARD_TRACE_PATH")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "data" / "trace.jsonl"


def default_tracer() -> "Tracer":
    return Tracer(default_log_path())


class Tracer:
    """Аппенд-онли JSONL; потокобезопасен. end-to-end видимость = file tail + jq."""

    def __init__(self, log_path: str | Path | None = None) -> None:
        self.log_path = Path(log_path) if log_path else default_log_path()
        self._lock = threading.Lock()
        self._memory: list[str] = []
        if str(self.log_path) != ":memory:":
            self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, record: dict[str, Any]) -> None:
        record.setdefault("ts", time.time())
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            if str(self.log_path) == ":memory:":
                self._memory.append(line)
                return
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    # -- удобные события ----------------------------------------------------

    def event(self, trace_id: str, name: str, *, level: str = "info",
              status: str = "ok", attrs: dict[str, Any] | None = None) -> None:
        self.write({"level": level, "trace_id": trace_id, "span_id": None,
                    "name": name, "status": status, "duration_ms": None,
                    "attrs": attrs or {}})

    def point(self, trace_id: str, name: str, *, level: str = "info", status: str = "ok",
              duration_ms: int | None = None, attrs: dict[str, Any] | None = None) -> None:
        """Завершённый этап: имя + статус + длительность (вычисляет вызывающий)."""
        self.write({"level": level, "trace_id": trace_id, "span_id": uuid.uuid4().hex[:12],
                    "name": name, "status": status, "duration_ms": duration_ms,
                    "attrs": attrs or {}})


def new_trace_id() -> str:
    return uuid.uuid4().hex[:16]


@contextmanager
def trace_run(tracer: Tracer, name: str, *, attrs: dict[str, Any] | None = None
              ) -> Iterator[dict[str, Any]]:
    """Полный прогон: start/end события с одним trace_id; ctx — накопитель итога.

    В ctx можно положить ``usage`` / ``error`` / ``iterations`` — они попадут
    в итоговое событие.
    """
    trace_id = new_trace_id()
    ctx: dict[str, Any] = {"trace_id": trace_id, "name": name}
    started = time.monotonic()
    tracer.event(trace_id, f"trace.start:{name}", attrs=attrs)
    try:
        yield ctx
    except Exception as exc:
        tracer.point(trace_id, f"trace.error:{name}", level="error", status="error",
                     duration_ms=int((time.monotonic() - started) * 1000),
                     attrs={**(attrs or {}), "error": str(exc)[:300]})
        raise
    outcome = {key: ctx[key] for key in ("usage", "error", "iterations") if key in ctx}
    tracer.point(trace_id, f"trace.end:{name}",
                 duration_ms=int((time.monotonic() - started) * 1000),
                 attrs={**(attrs or {}), **outcome})


def _elapsed_ms(started: float | None) -> int | None:
    return None if started is None else int((time.monotonic() - started) * 1000)


#: максимальная длина аргументов/результата тула в трассе (чтобы не раздувать лог)
TRACE_TEXT_CAP = 300


class TracedRunner:
    """AgentRunner-декоратор (контракт contracts/agent_runner): трасса на каждый прогон."""

    def __init__(self, inner: Any, tracer: Tracer, *, channel: str = "local") -> None:
        self._inner = inner
        self._tracer = tracer
        self._channel = channel

    def run(self, session_id: str, user_input: str) -> Iterator[dict[str, Any]]:
        base = {"session_id": session_id, "channel": self._channel}
        with trace_run(self._tracer, "agent.run", attrs=base) as run:
            trace_id = run["trace_id"]
            tool_started: dict[str, float] = {}
            try:
                for event in self._inner.run(session_id, user_input):
                    kind = event.get("type")
                    if kind == "tool_call_started":
                        call_id = event.get("call_id", "")
                        tool_started[call_id] = time.monotonic()
                        self._tracer.event(
                            trace_id, f"tool:{event['name']}", status="running",
                            attrs={"call_id": call_id,
                                   "arguments": str(event.get("arguments", ""))[:TRACE_TEXT_CAP]},
                        )
                    elif kind == "tool_call_finished":
                        call_id = event.get("call_id", "")
                        self._tracer.point(
                            trace_id, f"tool:{event['name']}",
                            status="ok" if event.get("ok") else "error",
                            duration_ms=_elapsed_ms(tool_started.pop(call_id, None)),
                            attrs={"call_id": call_id,
                                   "result": str(event.get("result_preview", ""))[:TRACE_TEXT_CAP]},
                        )
                    elif kind == "run_finished":
                        run["usage"] = event.get("usage")
                        if event.get("iterations") is not None:
                            run["iterations"] = event.get("iterations")
                    elif kind == "error":
                        run["error"] = event.get("message")
                    yield event
            except Exception as exc:  # ошибка прогона — в трассу и дальше интерфейсу
                run["error"] = f"{type(exc).__name__}: {exc}"[:300]
                raise


def read_events(trace_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Все события трейса (JSONL), в порядке записи; отсутствующий файл — пусто."""
    path = Path(trace_path) if trace_path else default_log_path()
    if not path.is_file():
        return []
    events: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # оборванная строка (писали в момент чтения)
    return events


def last_trace(trace_path: str | Path | None = None) -> list[dict[str, Any]]:
    """События последнего начатого прогона (по trace_id) — сквозной вид end-to-end."""
    events = read_events(trace_path)
    trace_id = None
    for event in reversed(events):
        if str(event.get("name", "")).startswith("trace.start:"):
            trace_id = event.get("trace_id")
            break
    if trace_id is None:
        return []
    return [event for event in events if event.get("trace_id") == trace_id]
