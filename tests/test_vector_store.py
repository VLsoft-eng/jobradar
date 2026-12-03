"""H2: unit-тесты VectorStore (cosine-поиск, namespace, upsert/delete)."""

from __future__ import annotations

from platform_core.memory.vector_store import VectorStore, cosine


def test_cosine_basics():
    assert abs(cosine([1, 0], [1, 0]) - 1.0) < 1e-9
    assert abs(cosine([1, 0], [0, 1])) < 1e-9
    assert abs(cosine([1, 0], [-1, 0]) + 1.0) < 1e-9
    assert cosine([0, 0], [1, 1]) == 0.0  # нулевые векторы — не падаем
    assert abs(cosine([2, 0], [8, 0]) - 1.0) < 1e-9  # масштаб не важен


def test_search_orders_by_similarity(tmp_path):
    store = VectorStore(tmp_path / "v.sqlite3")
    store.upsert("facts", "east", "восток", [1.0, 0.0])
    store.upsert("facts", "north", "север", [0.0, 1.0])
    store.upsert("facts", "northeast", "северо-восток", [0.707, 0.707])

    hits = store.search([0.9, 0.4], k=3)
    # cos([0.9,0.4], northeast=[.707,.707]) ≈ 0.933 > cos(q, east=[1,0]) ≈ 0.914
    assert [h.key for h in hits] == ["northeast", "east", "north"]
    assert hits[0].score > hits[1].score > hits[2].score


def test_namespace_filter(tmp_path):
    store = VectorStore(tmp_path / "v.sqlite3")
    store.upsert("facts", "a", "факт", [1.0, 0.0])
    store.upsert("sessions", "b", "диалог", [1.0, 0.0])

    assert store.search([1.0, 0.0], namespace="sessions")[0].key == "b"
    assert {h.key for h in store.search([1.0, 0.0])} == {"a", "b"}


def test_upsert_overwrites_and_count(tmp_path):
    store = VectorStore(tmp_path / "v.sqlite3")
    store.upsert("facts", "a", "старый текст", [1.0, 0.0])
    store.upsert("facts", "a", "новый текст", [0.0, 1.0], meta={"v": 2})
    assert store.count() == 1

    hit = store.get("facts", "a")
    assert hit.text == "новый текст" and hit.meta == {"v": 2}


def test_delete(tmp_path):
    store = VectorStore(tmp_path / "v.sqlite3")
    store.upsert("facts", "a", "текст", [1.0])
    assert store.delete("facts", "a") is True
    assert store.delete("facts", "a") is False
    assert store.count("facts") == 0


def test_dimension_mismatch_raises(tmp_path):
    store = VectorStore(tmp_path / "v.sqlite3")
    store.upsert("facts", "a", "текст", [1.0, 0.0])
    import pytest
    with pytest.raises(ValueError):
        store.search([1.0])
