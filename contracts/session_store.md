# Контракт: SessionStore (C5 × H2) — v1.2

Канон — исполняемый [session_store.py](session_store.py); эта спека описывает семантику.
Хранение сессий диалога (краткосрочная память). Два владельца-реализации под одним
интерфейсом; подмена — при слиянии/конфигом, не кодом.

## Интерфейс (канон, Python)

```python
store.create_session(meta: dict | None = None) -> str
store.append(session_id: str, role: str, content: str, meta: dict | None = None) -> None
store.get_messages(session_id: str, limit: int | None = None) -> list[dict]
store.replace_messages(session_id: str, entries: list[dict]) -> None   # compaction (C5)
store.list_sessions() -> list[dict]
store.close() -> None
```

## Семантика

- `role` ∈ `system | user | assistant | tool`. `meta` — произвольный JSON-словарь
  (например `{"tool_name": ...}`, `{"tool_call_id": ...}`, `{"tool_calls": [...]}` —
  как пишет runner ядра, см. `contracts/llm.py::message_to_entry`); контракт его не интерпретирует.
- Записи возвращаются в порядке добавления: `{"ts": float, "role": str, "content": str,
  "meta": dict}`. `limit` — последние N записей.
- `replace_messages` — атомарная замена транскрипта, точка входа compaction (C5).
- `list_sessions()` → `[{"session_id", "created_ts", "meta"}]`, новые первыми.
- Реализации потокобезопасны: CLI и TG могут бить в одну сессию из разных потоков (H3).
- Реализации НЕ теряют данные при корректном закрытии процесса (перезапуск агента —
  нормальный сценарий, PRD B2/F9.2); in-memory версия Р1 — только dev/test.
- `session_id` — непрозрачная строка. Один и тот же store для CLI и TG (H3):
  «начатое в TG продолжается в CLI».

## Реализации

| Класс | Владелец | Хранилище | Тикет |
|---|---|---|---|
| `platform_core.memory.session_store.SQLiteSessionStore` | Р2 | SQLite | H2, готово |
| `agent_core.memory.in_memory.InMemorySessionStore` | Р1 | память (dev/test) | C1, готово |
