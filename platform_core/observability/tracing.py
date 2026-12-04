"""JSONL-трейсер прогонов: trace = прогон агента, span = этап (LLM-вызов, тул).

Формат строки: {"ts", "level", "trace_id", "span_id", "parent_span_id", "name",
"status", "duration_ms", "attrs"} — читается grep/jq, совместим по смыслу с OTel.
LLM-usage в attrs приходит из леджера (client пишет usage в attrs спана).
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


class Tracer:
    """Аппенд-онли JSONL; потокобезопасен. end-to-end видимость = file tail + jq."""

    def __init__(self, log_path: str | Path | None = None) -> None:
        self.log_path = Path(log_path) if log_path else default_log_path()
        if str(self.log_path) != ":memory:":
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def write(self, record: dict[str, Any]) -> None:
        record.setdefault("ts", time.time())
        line = json.dumps(record, ensure_ascii=False)
        with self._lock:
            if str(self.log_path) == ":memory:":
                self._memory.append(line)  # type: ignore[attr-defined]
                return
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")

    # -- удобные события ----------------------------------------------------

    def event(self, trace_id: str, name: str, *, level: str = "info",
              status: str = "ok", attrs: dict[str, Any] | None = None) -> None:
        self.write({"level": level, "trace_id": trace_id, "span_id": None,
                    "name": name, "status": status, "duration_ms": None,
                    "attrs": attrs or {}})

    @contextmanager
    def span(self, trace_id: str, name: str, *, parent_span_id: str | None = None,
             attrs: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
        """span'ы вкладываются: for trace agents — LLM call, tool call, этап скилла."""
        span_id = uuid.uuid4().hex[:12]
        started = time.monotonic()
        record: dict[str, Any] = {"level": "info", "trace_id": trace_id,
                                  "span_id": span_id, "parent_span_id": parent_span_id,
                                  "name": name, "status": "running",
                                  "duration_ms": None, "attrs": dict(attrs or {})}
        self.write(record)
        try:
            yield record
        except Exception as exc:
            record["status"] = "error"
            record["duration_ms"] = int((time.monotonic() - started) * 1000)
            record["attrs"]["error"] = str(exc)[:300]
            self.write(record)
            raise
        record["status"] = "ok"
        record["duration_ms"] = int((time.monotonic() - started) * 1000)
        self.write(record)


def new_trace_id() -> str:
    return uuid.uuid4().hex[:16]


@contextmanager
def trace_run(tracer: Tracer, name: str, *, attrs: dict[str, Any] | None = None
              ) -> Iterator[dict[str, Any]]:
    """Полный прогон: root-span + trace_id, видно в дашборде/файле end-to-end."""
    trace_id = new_trace_id()
    ctx = {"trace_id": trace_id, "name": name, "spans": []}
    tracer.event(trace_id, f"trace.start:{name}", attrs=attrs)
    try:
        yield ctx
    except Exception:
        tracer.event(trace_id, f"trace.error:{name}", level="error", status="error",
                     attrs=attrs)
        raise
    tracer.event(trace_id, f"trace.end:{name}", attrs=attrs)


def current_trace_id(ctx: dict[str, Any]) -> str:
    return ctx["trace_id"]
