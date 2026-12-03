# Контракт: SessionStore (C5 × H2) — v1.1

Канон — исполняемый [session_store.py](session_store.py); эта спека описывает семантику.
Хранение сессий диалога (краткосрочная память). Два владельца-реализации под одним
интерфейсом; подмена — при слиянии/конфигом, не кодом.

## Интерфейс (канон, Python)

```python
store.create_session(session_id=None, metadata=None) -> str
store.append_message(session_id, message: ChatMessage) -> None
store.get_messages(session_id, limit=None) -> list[ChatMessage]   # limit = последние N
store.replace_messages(session_id, messages) -> None              # атомарно, для compaction (C5)
store.list_sessions() -> list[SessionInfo]                        # {session_id, message_count, metadata}
store.get_metadata(session_id) -> dict · store.set_metadata(session_id, metadata)  # merge
```

Сообщения — типизированные `contracts.llm.ChatMessage` (v1.1: dict-формат v1.0 заменён
до появления реализаций; `ts` записи при необходимости кладутся в metadata реализацией).
Роли — стандартные `system | user | assistant | tool`.

## Семантика

- Записи возвращаются в порядке добавления; `limit` — последние N записей.
- `replace_messages` — атомарная замена транскрипта: точка входа compaction (C5).
- `set_metadata` сливает словарь с существующим, не затирая чужие ключи.
- Реализации потокобезопасны: CLI и TG могут бить в одну сессию из разных потоков (H3).
- Реализации НЕ теряют данные при корректном закрытии процесса (перезапуск агента —
  нормальный сценарий, PRD B2/F9.2); in-memory версия Р1 — только dev/test.
- `session_id` — непрозрачная строка. Один и тот же store для CLI и TG (H3):
  «начатое в TG продолжается в CLI».

## Реализации

| Класс | Владелец | Хранилище | Тикет |
|---|---|---|---|
| `agent_core.memory.in_memory.InMemorySessionStore` | Р1 | память (dev/test) | день 0, готово |
| file-backed / JSONL (опционально) | Р1 | файл | по мере needs C5 |
| `SQLiteSessionStore` | Р2 | SQLite (`platform_core`) | H2 |
