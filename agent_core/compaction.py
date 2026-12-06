"""Context window + compaction (ticket C5).

Token accounting over SessionStore entries; when the transcript exceeds a
token budget, the older part is summarized by the gateway (through the same
LLMGateway contract - all calls stay behind the gateway, PRD §6) and the
store is rewritten atomically via ``replace_messages``: one summary entry +
the ``keep_recent`` most recent entries.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional

from contracts.llm import ChatResponse, system_message, user_message

SUMMARY_MARKER = "[Сводка более ранней части диалога]"

SUMMARIZER_SYSTEM_PROMPT = (
    "Ты сжимаешь историю диалога ИИ-ассистента. Верни краткое самодостаточное "
    "резюме: ключевые факты, решения, договорённости, открытые вопросы, имена и "
    "числа. Без приветствий и комментариев."
)


def estimate_tokens(text: str) -> int:
    """~4 chars per token heuristic; good enough for a budget threshold."""
    return max(1, (len(text) + 3) // 4)


def entry_tokens(entry: Dict[str, Any]) -> int:
    tokens = estimate_tokens(str(entry.get("content", "")))
    meta = entry.get("meta") or {}
    if meta:
        try:
            tokens += estimate_tokens(json.dumps(meta, ensure_ascii=False, default=str))
        except (TypeError, ValueError):
            pass
    return tokens


def total_tokens(entries: List[Dict[str, Any]]) -> int:
    return sum(entry_tokens(entry) for entry in entries)


def compact_session(
    store,
    session_id: str,
    gateway,
    *,
    max_tokens: int = 8000,
    keep_recent: int = 6,
    skill: Optional[str] = "compaction",
    force: bool = False,
) -> Optional[Dict[str, Any]]:
    """Compact a session if it exceeds ``max_tokens``. Returns stats or None.

    Keeps the ``keep_recent`` most recent entries verbatim; everything older
    becomes a single summary entry. ``force=True`` ignores the token
    threshold (manual /compact) but still requires entries to drop.
    """
    entries = store.get_messages(session_id)
    before = total_tokens(entries)
    if len(entries) <= keep_recent or (not force and before <= max_tokens):
        return None

    older, recent = entries[:-keep_recent], entries[-keep_recent:]
    block = "\n".join(f"{e.get('role', 'user')}: {e.get('content', '')}" for e in older)
    response: ChatResponse = gateway.chat(
        [system_message(SUMMARIZER_SYSTEM_PROMPT), user_message(block)],
        tools=None,
    )
    summary_text = (response.message.content or "").strip()

    summary_entry = {
        "ts": older[0].get("ts") or time.time(),
        "role": "user",
        "content": f"{SUMMARY_MARKER}\n{summary_text}",
        "meta": {"summary": True, "summarized_entries": len(older)},
    }
    store.replace_messages(session_id, [summary_entry] + recent)
    return {
        "before_tokens": before,
        "after_tokens": total_tokens([summary_entry] + recent),
        "summarized_entries": len(older),
        "kept_entries": len(recent),
    }


def context_report(
    entries: List[Dict[str, Any]],
    *,
    max_tokens: int = 8000,
    keep_recent: int = 6,
) -> Dict[str, Any]:
    """Заполненность контекстного окна сессии (для /context и тестов).

    Оценка токенов — эвристика ~4 символа/токен (см. estimate_tokens).
    """
    by_role: Dict[str, int] = {}
    total = 0
    for entry in entries:
        tokens = entry_tokens(entry)
        total += tokens
        role = entry.get("role", "?")
        by_role[role] = by_role.get(role, 0) + tokens
    return {
        "total_tokens": total,
        "max_tokens": max_tokens,
        "percent": round(total / max_tokens * 100, 1) if max_tokens else 0.0,
        "entries": len(entries),
        "by_role": by_role,
        "has_summary": any((e.get("meta") or {}).get("summary") for e in entries),
        "would_compact": total > max_tokens and len(entries) > keep_recent,
        "keep_recent": keep_recent,
    }


def make_compactor(gateway, **kwargs) -> Callable[[Any, str], Optional[Dict[str, Any]]]:
    """Factory for the runner: ``compactor(store, session_id) -> stats | None``."""

    def compactor(store, session_id: str) -> Optional[Dict[str, Any]]:
        return compact_session(store, session_id, gateway, **kwargs)

    return compactor
