"""H2: MemoryService — remember/recall/index_session (DoD: «что обсуждали про X»).

Эмбеддер — детерминированный хеш-стаб (не LLM): проверяем plumbing и семантику
косинусного поиска, а не качество эмбеддингов.
"""

from __future__ import annotations

from platform_core.memory.memory_service import FACTS_NS, SESSIONS_NS, MemoryService
from platform_core.memory.session_store import SQLiteSessionStore
from platform_core.memory.vector_store import VectorStore


def hashing_embedder(texts: list[str]) -> list[list[float]]:
    """Стаб: текст -> 4-мерный вектор по словам (детерминированный, различимый)."""
    dims = [0.0] * 4
    topics = {"вакансия": 0, "резюме": 1, "собеседование": 2, "зарплата": 3}
    for text in texts:
        for word, idx in topics.items():
            if word in text.lower():
                dims[idx] += 1.0
    return [dims[:] for _ in texts]


def make_service(tmp_path) -> MemoryService:
    return MemoryService(VectorStore(tmp_path / "v.sqlite3"), hashing_embedder)


def test_remember_and_recall(tmp_path):
    service = make_service(tmp_path)
    service.remember("Ищу вакансию python-разработчика")
    service.remember("Собеседование в четверг")
    service.remember("Зарплата в Jungles: 150к")

    hits = service.recall("какая вакансия?", k=1)
    assert len(hits) == 1
    assert "вакансию" in hits[0].text
    assert hits[0].namespace == FACTS_NS


def test_recall_respects_k_and_namespace(tmp_path):
    service = make_service(tmp_path)
    service.remember_many(["вакансия A", "вакансия B", "вакансия C"])
    service.remember("заметка про собеседование", namespace="other")
    hits = service.recall("вакансия", k=2)
    assert len(hits) == 2 and all(h.namespace == FACTS_NS for h in hits)


def test_dod_recall_through_sessions(tmp_path):
    """DoD H2: «что мы обсуждали про X» — ответ найден через индекс сессии."""
    sessions = SQLiteSessionStore(tmp_path / "s.sqlite3")
    service = make_service(tmp_path)

    sid = sessions.create_session({"interface": "telegram"})
    sessions.append(sid, "user", "Обсудили вакансию в Яндексе — junior python")
    sessions.append(sid, "assistant", "Хорошо, слежу за вакансией")
    other_sid = sessions.create_session()
    sessions.append(other_sid, "user", "Погода хорошая")

    indexed = service.index_session(sessions, sid)
    assert indexed == 2

    hits = service.recall("что мы обсуждали про вакансию?", k=3, namespace=SESSIONS_NS)
    assert hits, "recall по сессии пуст"
    assert "вакансию" in hits[0].text
    assert hits[0].meta["session_id"] == sid
    assert hits[0].meta["role"] == "user"


def test_index_session_idempotent(tmp_path):
    sessions = SQLiteSessionStore(tmp_path / "s.sqlite3")
    service = make_service(tmp_path)
    sid = sessions.create_session()
    sessions.append(sid, "user", "обсудили резюме")
    assert service.index_session(sessions, sid) == 1
    assert service.index_session(sessions, sid) == 1  # upsert, не дубль
    assert service.store.count(SESSIONS_NS) == 1
