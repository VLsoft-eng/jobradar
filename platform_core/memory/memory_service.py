"""MemoryService — фасад долговременной памяти: remember/recall + индексация сессий.

Эмбеддинги — только через шлюз (GatewayClient.embed, маршрут jobradar-embed,
контракт gateway v1.2). Для тестов эмбеддер инъецируется (любая callable
list[str] -> list[list[float]]).

DoD H2: «что мы обсуждали про X» отвечает через сессии — index_session()
индексирует сообщения сессии в namespace `sessions`, recall() находит их.
"""

from __future__ import annotations

import hashlib
from typing import Any, Callable

from .session_store import SQLiteSessionStore
from .vector_store import Hit, VectorStore

Embedder = Callable[[list[str]], list[list[float]]]

#: namespace для проиндексированных сообщений сессий
SESSIONS_NS = "sessions"
#: namespace для фактов/предпочтений пользователя
FACTS_NS = "facts"


def _key_for(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


class MemoryService:
    def __init__(self, store: VectorStore, embedder: Embedder,
                 default_namespace: str = FACTS_NS) -> None:
        self.store = store
        self._embed = embedder
        self.default_namespace = default_namespace

    # -- запись -------------------------------------------------------------

    def remember(self, text: str, *, key: str | None = None,
                 namespace: str | None = None, meta: dict[str, Any] | None = None) -> str:
        ns = namespace or self.default_namespace
        vector = self._embed([text])[0]
        stored_key = key or _key_for(text)
        self.store.upsert(ns, stored_key, text, vector, meta)
        return stored_key

    def remember_many(self, texts: list[str], *, namespace: str | None = None,
                      meta: dict[str, Any] | None = None) -> list[str]:
        if not texts:
            return []
        ns = namespace or self.default_namespace
        vectors = self._embed(texts)
        keys = []
        for text, vector in zip(texts, vectors):
            stored_key = _key_for(text)
            self.store.upsert(ns, stored_key, text, vector, meta)
            keys.append(stored_key)
        return keys

    # -- чтение -------------------------------------------------------------

    def recall(self, query: str, *, k: int = 5,
               namespace: str | None = None) -> list[Hit]:
        vector = self._embed([query])[0]
        return self.store.search(vector, k=k, namespace=namespace)

    # -- сессии (DoD H2) ----------------------------------------------------

    def index_session(self, sessions: SQLiteSessionStore, session_id: str,
                      namespace: str = SESSIONS_NS) -> int:
        """Индексирует все сообщения сессии; повторный вызов — обновление (upsert)."""
        messages = sessions.get_messages(session_id)
        texts = [m["content"] for m in messages if m["role"] in {"user", "assistant"}]
        if not texts:
            return 0
        vectors = self._embed(texts)
        for m, vector in zip(messages, vectors):
            if m["role"] not in {"user", "assistant"}:
                continue
            self.store.upsert(
                namespace, _key_for(m["content"]), m["content"], vector,
                meta={"session_id": session_id, "role": m["role"], "ts": m["ts"],
                      **({"source_meta": m["meta"]} if m["meta"] else {})},
            )
        return len(texts)
