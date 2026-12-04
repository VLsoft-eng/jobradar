"""B2: напоминания — parse_when/next_run, set_reminder, каналы доставки (DoD)."""

from __future__ import annotations

import threading
import time
from datetime import datetime as _dt

import pytest

from platform_core.interfaces.task_queue import TaskQueue
from platform_core.reminders.reminders import (REMINDER_KIND, execute, run_deliverer,
                                               set_reminder, TOOL_SPEC)
from platform_core.reminders.schedule import next_run, parse_when

T0 = 1764000000.0  # произвольная фиксированная точка (2025-11-24 12:00 UTC)
# местный полдень: якорь для тестов «сегодня/завтра», не зависящий от таймзоны машины
T_LOCAL_NOON = _dt.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()


# -- parse_when --------------------------------------------------------------


def test_parse_when_relative_ru():
    assert parse_when("через 2 минуты", now=T0) == T0 + 120
    assert parse_when("Через 1 час", now=T0) == T0 + 3600
    assert parse_when("через 3 дня", now=T0) == T0 + 3 * 86400


def test_parse_when_hhmm_today_or_tomorrow():
    # местные 12:00: 15:30 — сегодня; 09:30 — уже прошло → завтра
    assert parse_when("15:30", now=T_LOCAL_NOON) == pytest.approx(T_LOCAL_NOON + 3.5 * 3600)
    assert parse_when("09:30", now=T_LOCAL_NOON) == pytest.approx(T_LOCAL_NOON + 21.5 * 3600)


def test_parse_when_iso():
    assert parse_when("2025-12-01T09:00", now=T0) == pytest.approx(
        time.mktime(time.strptime("2025-12-01 09:00", "%Y-%m-%d %H:%M")))


def test_parse_when_rejects_garbage():
    with pytest.raises(ValueError):
        parse_when("когда-нибудь", now=T0)


# -- next_run (мини-cron) ----------------------------------------------------


def test_next_run_daily_morning_alias():
    nxt = next_run("каждое утро в 9:00", T_LOCAL_NOON)
    local = time.localtime(nxt)
    assert (local.tm_hour, local.tm_min) == (9, 0)
    assert nxt > T_LOCAL_NOON


def test_next_run_daily_before_time_today():
    morning = time.mktime(time.strptime(
        time.strftime("%Y-%m-%d") + " 07:00", "%Y-%m-%d %H:%M"))
    nxt = next_run("каждый день в 9:00", morning)
    local = time.localtime(nxt)
    assert (local.tm_mday, local.tm_hour) == (time.localtime(morning).tm_mday, 9)


def test_next_run_every_n_minutes():
    nxt = next_run("каждые 15 минут", T0)
    assert 0 < nxt - T0 <= 900
    nxt2 = next_run("каждые 15 минут", nxt)
    assert nxt2 - nxt == pytest.approx(900)


def test_next_run_cron_5_fields():
    nxt = next_run("30 8 * * *", T0)
    local = time.localtime(nxt)
    assert (local.tm_hour, local.tm_min) == (8, 30)
    assert nxt > T0


# -- set_reminder ------------------------------------------------------------


def test_set_reminder_one_shot(tmp_path):
    queue = TaskQueue(tmp_path / "q.sqlite3")
    confirm = set_reminder(queue, "позвонить рекрутеру", when="через 2 минуты", now=T0)
    assert "позвонить рекрутеру" in confirm
    tasks = queue.list(status="queued")
    assert tasks[0].kind == REMINDER_KIND
    assert tasks[0].run_at == pytest.approx(T0 + 120)


def test_set_reminder_requires_exactly_one_time(tmp_path):
    queue = TaskQueue(tmp_path / "q.sqlite3")
    with pytest.raises(ValueError):
        set_reminder(queue, "текст", now=T0)
    with pytest.raises(ValueError):
        set_reminder(queue, "текст", when="через 1 день", cron="каждые 15 минут", now=T0)


def test_channel_routes_by_chat_id(tmp_path):
    """chat_id задан → канал telegram (доставит бот); нет → local (печать в CLI)."""
    queue = TaskQueue(tmp_path / "q.sqlite3")
    set_reminder(queue, "для телеграма", when="через 1 день", chat_id=42, now=T0)
    set_reminder(queue, "для терминала", when="через 1 день", now=T0)

    local = queue.claim_due(now=T0 + 90000, channel="local")
    tg = queue.claim_due(now=T0 + 90000, channel="telegram")
    assert [t.payload["text"] for t in local] == ["для терминала"]
    assert [t.payload["text"] for t in tg] == ["для телеграма"]
    assert tg[0].payload["chat_id"] == 42


def test_execute_tool_uses_chat_id_channel(tmp_path):
    queue = TaskQueue(tmp_path / "q.sqlite3")
    execute(queue, {"text": "тест", "when": "через 5 минут", "chat_id": 7})
    assert queue.list(status="queued")[0].channel == "telegram"


# -- доставка ----------------------------------------------------------------


def test_dod_two_minutes_delivery(tmp_path):
    """DoD B2 #1: «напомни через 2 минуты» — доставляется без участия человека."""
    queue = TaskQueue(tmp_path / "q.sqlite3")
    delivered: list[str] = []
    clock = {"now": T0}
    set_reminder(queue, "проверить отклик", when="через 2 минуты", now=T0)

    stop = threading.Event()
    thread = threading.Thread(target=run_deliverer, daemon=True,
                              args=(queue,),
                              kwargs={"stop": stop, "poll_s": 0.01, "now_fn": lambda: clock["now"],
                                      "send": delivered.append})
    thread.start()
    time.sleep(0.15)
    assert delivered == []                       # до срока — тишина
    clock["now"] = T0 + 121                      # время пришло
    time.sleep(0.2)
    stop.set()
    thread.join(timeout=2)
    assert delivered == ["проверить отклик"]     # префикс канала добавляет интерфейс
    assert queue.list(status="done")[0].result == "delivered"


def test_dod_daily_cron_repeats_and_keeps_channel(tmp_path):
    """DoD B2 #2: «каждое утро в 9:00» — после доставки перепланируется на завтра,
    канал доставки сохраняется."""
    queue = TaskQueue(tmp_path / "q.sqlite3")
    delivered: list[str] = []
    set_reminder(queue, "утренний дайджест", cron="каждое утро в 9:00", chat_id=42, now=T0)

    first = queue.claim_due(now=time.time() + 10 ** 6, channel="telegram")
    assert len(first) == 1
    from platform_core.reminders.reminders import process_task
    process_task(first[0], queue, send=delivered.append)

    assert delivered == ["утренний дайджест"]
    nxt = queue.list(status="queued")
    assert len(nxt) == 1 and nxt[0].payload["cron"] == "каждое утро в 9:00"
    assert nxt[0].channel == "telegram"          # повтор остаётся в канале TG
    assert nxt[0].run_at > time.time()


def test_channels_do_not_steal_each_others_tasks(tmp_path):
    queue = TaskQueue(tmp_path / "q.sqlite3")
    set_reminder(queue, "только в cli", when="через 1 день", now=T0)
    assert queue.claim_due(now=T0 + 90000, channel="telegram") == []
    assert len(queue.claim_due(now=T0 + 90000, channel="local")) == 1


def test_tool_spec_matches_execute(tmp_path):
    """Тул для реестра C1: схема и исполнитель согласованы."""
    queue = TaskQueue(tmp_path / "q.sqlite3")
    assert TOOL_SPEC["name"] == "set_reminder"
    assert TOOL_SPEC["parameters"]["required"] == ["text"]

    answer = execute(queue, {"text": "тест", "when": "через 5 минут"})
    assert "тест" in answer
    assert len(queue.list(status="queued")) == 1
