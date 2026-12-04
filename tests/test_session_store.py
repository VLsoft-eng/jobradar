"""H2: unit-тесты SQLiteSessionStore (контракт contracts/session_store.md)."""

from __future__ import annotations

import threading

import pytest

from platform_core.memory.session_store import SQLiteSessionStore


def test_lifecycle_and_order(tmp_path):
    store = SQLiteSessionStore(tmp_path / "sessions.sqlite3")
    sid = store.create_session({"source": "cli"})
    store.append(sid, "system", "ты ассистент")
    store.append(sid, "user", "привет")
    store.append(sid, "assistant", "здравствуй")
    store.append(sid, "tool", '{"result": 1}', meta={"tool_name": "echo"})

    msgs = store.get_messages(sid)
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "tool"]
    assert msgs[3]["meta"] == {"tool_name": "echo"}
    assert isinstance(msgs[0]["ts"], float)


def test_get_messages_limit_returns_latest_in_order(tmp_path):
    store = SQLiteSessionStore(tmp_path / "s.sqlite3")
    sid = store.create_session()
    for i in range(5):
        store.append(sid, "user", f"msg-{i}")
    tail = store.get_messages(sid, limit=2)
    assert [m["content"] for m in tail] == ["msg-3", "msg-4"]


def test_list_sessions_new_first(tmp_path):
    import time

    store = SQLiteSessionStore(tmp_path / "s.sqlite3")
    first = store.create_session({"n": 1})
    time.sleep(0.01)
    second = store.create_session({"n": 2})
    sessions = store.list_sessions()
    assert [s["session_id"] for s in sessions] == [second, first]
    assert sessions[0]["meta"] == {"n": 2}


def test_invalid_role_rejected(tmp_path):
    store = SQLiteSessionStore(tmp_path / "s.sqlite3")
    sid = store.create_session()
    with pytest.raises(ValueError):
        store.append(sid, "boss", "обfrog")


def test_persistence_across_instances(tmp_path):
    path = tmp_path / "s.sqlite3"
    store1 = SQLiteSessionStore(path)
    sid = store1.create_session({"origin": "tg"})
    store1.append(sid, "user", "начали в telegram")
    store1.close()

    store2 = SQLiteSessionStore(path)  # «продолжаем в CLI» — та же БД
    msgs = store2.get_messages(sid)
    assert msgs[0]["content"] == "начали в telegram"
    assert store2.list_sessions()[0]["meta"] == {"origin": "tg"}


def test_missing_session_returns_empty(tmp_path):
    store = SQLiteSessionStore(tmp_path / "s.sqlite3")
    assert store.get_messages("no-such") == []


def test_replace_messages_is_contract_entry_point(tmp_path):
    """Контракт v1.2: атомарная замена транскрипта — точка входа compaction (C5)."""
    store = SQLiteSessionStore(tmp_path / "s.sqlite3")
    sid = store.create_session()
    for i in range(5):
        store.append(sid, "user", f"msg-{i}")

    store.replace_messages(sid, [
        {"ts": 1000.0, "role": "user", "content": "[Сводка] …", "meta": {"summary": True}},
        {"ts": 1001.0, "role": "assistant", "content": "ответ"},
    ])
    msgs = store.get_messages(sid)
    assert [m["content"] for m in msgs] == ["[Сводка] …", "ответ"]
    assert msgs[0]["ts"] == 1000.0 and msgs[0]["meta"] == {"summary": True}
    assert msgs[1]["meta"] == {}


def test_replace_messages_rolls_back_on_invalid_entry(tmp_path):
    store = SQLiteSessionStore(tmp_path / "s.sqlite3")
    sid = store.create_session()
    store.append(sid, "user", "исходная запись")

    with pytest.raises(ValueError):
        store.replace_messages(sid, [
            {"role": "user", "content": "новая"},
            {"role": "boss", "content": "невалидная роль"},
        ])
    assert [m["content"] for m in store.get_messages(sid)] == ["исходная запись"]


def test_store_satisfies_frozen_protocol(tmp_path):
    from contracts.session_store import SessionStore

    assert isinstance(SQLiteSessionStore(tmp_path / "s.sqlite3"), SessionStore)


def test_parallel_appends_thread_safe(tmp_path):
    store = SQLiteSessionStore(tmp_path / "s.sqlite3")
    sid = store.create_session()

    def worker(base: int) -> None:
        for i in range(50):
            store.append(sid, "user", f"t{base}-{i}")

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert store.session_count(sid) == 200
