"""Тул set_reminder (нативный инструмент агента, регистрируется в C1) + доставка.

`TOOL_SPEC` — JSON Schema для реестра тулов ядра; `execute()` — исполнитель.
`run_deliverer()` — фоновый цикл: claim → доставить → перепланировать cron → done.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .schedule import next_run, parse_when
from platform_core.interfaces.task_queue import Task, TaskQueue

REMINDER_KIND = "reminder"


def set_reminder(queue: TaskQueue, text: str, *, when: str | None = None,
                 cron: str | None = None, chat_id: int | None = None,
                 now: float | None = None) -> str:
    """Ставит напоминание: ровно одно из `when` (разово) / `cron` (расписание).

    Возвращает человекочитаемое подтверждение (то, что агент скажет пользователю).
    """
    if bool(when) == bool(cron):
        raise ValueError("нужно ровно одно: when (разово) или cron (расписание)")
    moment = now if now is not None else time.time()
    run_at = parse_when(when, now=moment) if when else next_run(cron, moment)  # type: ignore[arg-type]
    payload: dict[str, Any] = {"text": text, "chat_id": chat_id}
    if cron:
        payload["cron"] = cron
    queue.enqueue(REMINDER_KIND, payload, run_at=run_at)
    stamp = time.strftime("%d.%m %H:%M", time.localtime(run_at))
    if cron:
        return f"напоминание «{text}» по расписанию «{cron}», ближайшее: {stamp}"
    return f"напомню «{text}» — {stamp}"


def process_task(task: Task, queue: TaskQueue, *, send: Callable[[str], None] | None = None) -> None:
    """Доставляет одну задачу и перепланирует cron-повторы (идемпотентно по claim)."""
    text = str(task.payload.get("text", ""))
    if send is not None:
        send(f"🔔 {text}")
    else:
        print(f"🔔 напоминание: {text}")
    queue.complete(task.id, result="delivered")
    cron = task.payload.get("cron")
    if cron:
        queue.enqueue(REMINDER_KIND, dict(task.payload), run_at=next_run(cron, time.time()))


def run_deliverer(queue: TaskQueue, *, send: Callable[[str], None] | None = None,
                  poll_s: float = 1.0, stop: threading.Event | None = None,
                  now_fn: Callable[[], float] | None = None) -> None:
    """Цикл доставки: забирает due-задачи, доставляет, перепланирует cron.

    `now_fn` — инъекция времени (тесты/управляемые прогоны); `stop` — Event для
    остановки из интерфейсов.
    """
    while stop is None or not stop.is_set():
        moment = now_fn() if now_fn is not None else None
        for task in queue.claim_due(now=moment):
            try:
                process_task(task, queue, send=send)
            except Exception as exc:  # noqa: BLE001 — доставка не должна ронять цикл
                queue.fail(task.id, str(exc))
        if stop is not None:
            stop.wait(poll_s)
        else:
            time.sleep(poll_s)


#: JSON Schema тула для реестра C1 (нативный tool calling, контракт агента)
TOOL_SPEC: dict[str, Any] = {
    "name": "set_reminder",
    "description": "Ставит напоминание человеку. Ровно одно из: when (разовое, "
                   "например «через 2 минуты», «09:30», ISO) или cron (расписание, "
                   "например «каждое утро в 9:00», «каждые 15 минут»).",
    "parameters": {
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "текст напоминания"},
            "when": {"type": "string", "description": "разовое время срабатывания"},
            "cron": {"type": "string", "description": "расписание повторов"},
            "chat_id": {"type": "integer", "description": "необязательно: chat TG для доставки"},
        },
        "required": ["text"],
    },
}


def execute(queue: TaskQueue, args: dict[str, Any]) -> str:
    """Исполнитель тула для реестра C1: TOOL_SPEC.name → execute(queue, args)."""
    return set_reminder(queue, args["text"], when=args.get("when"),
                        cron=args.get("cron"), chat_id=args.get("chat_id"))
