"""H3: CLI и TG поверх общей памяти — DoD «начатое в TG продолжается в CLI»."""

from __future__ import annotations

import io

from platform_core.interfaces.cli import run_repl
from platform_core.interfaces.context import shared_session
from platform_core.interfaces.tg_bot import Incoming, TelegramTransport, extract_incoming, run_bot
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


def test_dod_tg_to_cli_shared_session(tmp_path):
    db = tmp_path / "jobradar.sqlite3"

    # 1) пользователь пишет боту в Telegram
    class FakeTransport(TelegramTransport):
        def __init__(self) -> None:
            self.sent: list[tuple[int, str]] = []

        def get_updates(self, offset: int) -> list[dict]:
            if offset == 0:
                return [{"update_id": 11, "message": {"chat": {"id": 42},
                                                      "text": "напомни про вакансию"}}]
            return []

        def send_message(self, chat_id: int, text: str) -> None:
            self.sent.append((chat_id, text))

    fake = FakeTransport()
    run_bot(db, transport=fake, max_cycles=2)
    assert fake.sent == [(42, "эхо: напомни про вакансию")]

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
