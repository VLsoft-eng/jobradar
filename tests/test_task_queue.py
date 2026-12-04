"""H3: TaskQueue — claim атомарен, run_at откладывает, персистентность."""

from __future__ import annotations

import threading

from platform_core.interfaces.task_queue import TaskQueue


def test_enqueue_claim_complete(tmp_path):
    queue = TaskQueue(tmp_path / "q.sqlite3")
    task_id = queue.enqueue("reminder", {"text": "позвонить"}, run_at=1000.0)
    assert queue.claim_due(now=999.0) == []          # ещё не время
    claimed = queue.claim_due(now=1001.0)
    assert [t.id for t in claimed] == [task_id]
    assert claimed[0].status == "running"
    assert claimed[0].payload == {"text": "позвонить"}
    assert queue.claim_due(now=1001.0) == []          # повторно не отдаётся

    queue.complete(task_id, result="готово")
    assert queue.list(status="done")[0].result == "готово"


def test_fail_records_error(tmp_path):
    queue = TaskQueue(tmp_path / "q.sqlite3")
    task_id = queue.enqueue("scan")
    queue.claim_due(now=None)
    queue.fail(task_id, "hh api 429")
    failed = queue.list(status="failed")
    assert failed[0].error == "hh api 429"


def test_persistence(tmp_path):
    path = tmp_path / "q.sqlite3"
    TaskQueue(path).enqueue("scan", {"q": "python"}, run_at=500.0)
    reopened = TaskQueue(path)
    claimed = reopened.claim_due(now=999.0)
    assert claimed[0].kind == "scan" and claimed[0].payload == {"q": "python"}


def test_parallel_claim_disjoint(tmp_path):
    queue = TaskQueue(tmp_path / "q.sqlite3")
    ids = {queue.enqueue("job") for _ in range(20)}
    got: list[str] = []
    lock = threading.Lock()

    def worker() -> None:
        local = [t.id for t in queue.claim_due(limit=10)]  # now = текущее время
        with lock:
            got.extend(local)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(got) == len(ids) and set(got) == ids  # каждая задача ровно один раз


def test_channel_isolation(tmp_path):
    """Канал доставки: интерфейс забирает только свои задачи (CLI ≠ TG)."""
    queue = TaskQueue(tmp_path / "q.sqlite3")
    tg_id = queue.enqueue("reminder", {"text": "tg"}, channel="telegram")
    local_id = queue.enqueue("reminder", {"text": "cli"})  # default local

    assert queue.claim_due(channel="telegram")[0].id == tg_id
    assert queue.claim_due(channel="local")[0].id == local_id


def test_migration_adds_channel_and_keeps_old_tasks(tmp_path):
    """БД до появления колонки channel: миграция добавляет её, старые задачи = local."""
    import sqlite3
    import time as time_mod

    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE tasks (id TEXT PRIMARY KEY, kind TEXT NOT NULL,"
        " payload TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'queued',"
        " run_at REAL NOT NULL, created_ts REAL NOT NULL, finished_ts REAL,"
        " result TEXT, error TEXT)"
    )
    conn.execute(
        "INSERT INTO tasks (id, kind, run_at, created_ts) VALUES ('old1', 'reminder', 1, 0)"
    )
    conn.commit()
    conn.close()

    queue = TaskQueue(path)
    claimed = queue.claim_due(now=time_mod.time())
    assert [t.id for t in claimed] == ["old1"]
    assert claimed[0].channel == "local"
    assert queue.claim_due(now=time_mod.time(), channel="telegram") == []
