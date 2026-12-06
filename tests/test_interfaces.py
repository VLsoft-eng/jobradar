"""H3: CLI и TG поверх общей памяти — DoD «начатое в TG продолжается в CLI»."""

from __future__ import annotations

import io

from platform_core.interfaces.cli import run_repl
from platform_core.interfaces.context import shared_session
from platform_core.interfaces.tg_bot import (Incoming, TelegramTransport,
                                             _load_owner, _save_owner,
                                             extract_incoming, run_bot)
from platform_core.memory.session_store import SQLiteSessionStore


def _scripted_cli(db_path, lines: list[str], out: io.StringIO) -> None:
    it = iter(lines)
    run_repl(db_path, input_fn=lambda _: next(it), out=out)


def test_cli_turn_and_commands(tmp_path):
    db = tmp_path / "jobradar.sqlite3"
    out = io.StringIO()
    _scripted_cli(db, ["как дела?", "/history", "/tasks", "/exit"], out)
    text = out.getvalue()
    assert "эхо: как дела?" in text
    assert "[user] как дела?" in text        # /history показывает сессию
    assert "очередь пуста" in text


class FakeTransport(TelegramTransport):
    """Транспорт-двойник: апдейты из списка, отправки копятся."""

    def __init__(self):
        self.sent: list[tuple[int, str]] = []
        self.updates: list[dict] = []

    def get_updates(self, offset: int) -> list[dict]:
        return self.updates if offset == 0 else []

    def send_message(self, chat_id: int, text: str) -> None:
        self.sent.append((chat_id, text))


def test_dod_tg_to_cli_shared_session(tmp_path):
    db = tmp_path / "jobradar.sqlite3"

    # 1) пользователь пишет боту в Telegram (zero-config: первый — владелец)
    fake = FakeTransport()
    fake.updates = [{"update_id": 11, "message": {"chat": {"id": 42},
                                                  "text": "напомни про вакансию"}}]
    run_bot(db, transport=fake, max_cycles=2)
    assert fake.sent == [(42, "📍 закрепил этот чат как чат владельца (личный инструмент). "
                              "Дальше — просто говори."),
                         (42, "эхо: напомни про вакансию")]  # закрепление + эхо

    # 2) тот же диалог открывается в CLI — контекст общий
    out = io.StringIO()
    _scripted_cli(db, ["/history", "/exit"], out)
    history = out.getvalue()
    assert "[user] напомни про вакансию" in history
    assert "[assistant] эхо: напомни про вакансию" in history

    # и CLI-ход дописывается в ту же сессию — бот увидит его при следующем чтении
    sessions = SQLiteSessionStore(db)
    assert sessions.list_sessions() == [sessions.list_sessions()[0]]  # одна сессия


def test_shared_session_reuses_latest(tmp_path):
    store = SQLiteSessionStore(tmp_path / "s.sqlite3")
    sid = store.create_session({"source": "tg"})
    assert shared_session(store, "cli") == sid       # не создаёт вторую сессию


def test_extract_incoming_filters_non_text():
    assert extract_incoming({"update_id": 1}) is None
    assert extract_incoming({"update_id": 2, "message": {"chat": {"id": 1}, "text": "  "}}) is None
    inc = extract_incoming({"update_id": 3, "message": {"chat": {"id": 5}, "text": " привет "}})
    assert inc == Incoming(chat_id=5, text="привет", update_id=3)


def _incoming(update_id, chat_id, text):
    return {"update_id": update_id, "message": {"chat": {"id": chat_id}, "text": text}}


def test_zero_config_first_chatter_becomes_owner(tmp_path):
    """Zero-config: без .env-настроек первый, кто написал боту, — владелец (persist)."""
    fake = FakeTransport()
    fake.updates = [
        _incoming(1, 777, "я владелец"),
        _incoming(2, 999, "а я чужой"),
    ]
    run_bot(tmp_path / "db.sqlite3", transport=fake, max_cycles=2)

    owners = [chat for chat, _ in fake.sent if "закрепил" in _]
    assert owners == [777]                      # первый закрепился
    replies_to_stranger = [chat for chat, _ in fake.sent if chat == 999]
    assert replies_to_stranger == []            # чужой получил отказ по-тихому
    assert _load_owner(tmp_path / "db.sqlite3") == 777  # persist на будущие запуски


def test_stored_owner_survives_restart(tmp_path):
    """После перезапуска владелец восстановлен: его сообщения обрабатываются без 'закрепил'."""
    _save_owner(tmp_path / "db.sqlite3", 42)
    fake = FakeTransport()
    fake.updates = [_incoming(1, 42, "я вернулся")]

    run_bot(tmp_path / "db.sqlite3", transport=fake, max_cycles=2)

    assert fake.sent == [(42, "эхо: я вернулся")]  # сразу ответ, без повторного закрепления
