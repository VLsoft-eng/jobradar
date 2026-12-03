# Контракт: SessionStore (C5 × H2) — v1.0, заморожен 2026-12-04

Хранение сессий диалога (краткосрочная память). Два владельца-реализации под одним
интерфейсом; подмена — при слиянии/конфигом, не кодом.

## Интерфейс (Protocol)

```python
class SessionStore(Protocol):
    def create_session(self, meta: dict | None = None) -> str: ...
    def append(self, session_id: str, role: str, content: str,
               meta: dict | None = None) -> None: ...
    def get_messages(self, session_id: str, limit: int | None = None) -> list[dict]: ...
    def list_sessions(self) -> list[dict]: ...
```

## Семантика

- `role` ∈ `system | user | assistant | tool`. `meta` — произвольный JSON-словарь
  (например `{"tool_name": ...}`, `{"tokens": ...}`); контракт его не интерпретирует.
- Записи возвращаются в порядке добавления: `{"ts": float, "role": str, "content": str,
  "meta": dict}`. `limit` — последние N записей.
- `list_sessions()` → `[{"session_id", "created_ts", "meta"}]`, новые первыми.
- Реализации НЕ теряют данные при корректном закрытии процесса (перезапуск агента —
  нормальный сценарий, PRD B2/F9.2).

## Реализации

| Класс | Владелец | Хранилище | Тикет |
|---|---|---|---|
| `InMemorySessionStore` / file-backed | Р1 | память/JSONL | C5 (до слияния) |
| `SQLiteSessionStore` | Р2 | SQLite | H2 |

Ключ `session_id` — непрозрачная строка. Общий Store для CLI и TG (H3) — один и тот же
экземпляр/файл БД: «начатое в TG продолжается в CLI».
