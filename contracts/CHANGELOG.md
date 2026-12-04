# CHANGELOG контрактов

Все изменения контрактов — отдельным коммитом `[contract]` и строкой здесь.
Канон — исполняемые `contracts/*.py`; `*.md` — проза-спеки (см. README.md).
Обратно-совместимые добавления допустимы; переименования/удаления в месяце 1 запрещены.

| Дата | Версия | Контракт | Изменение | Автор |
|---|---|---|---|---|
| 2026-12-04 | 1.0 | gateway.md | Первичный фриз (день 0) | Р2 |
| 2026-12-04 | 1.0 | session_store.md | Первичный фриз (день 0) | Р2 |
| 2026-12-04 | 1.0 | command_executor.md | Первичный фриз (день 0) | Р2 |
| 2026-12-04 | 1.0 | agent_runner.md | Первичный фриз (день 0) | Р2 |
| 2026-12-04 | 1.1 | gateway.md | Авторизация обязательна: JOBRAWARD_GATEWAY_KEY = мастер-ключ шлюза (litellm без него не стартует) | Р2 |
| 2026-12-04 | 1.2 | gateway.md | Добавлен маршрут jobradar-embed (эмбеддинги для H2) | Р2 |
| 2026-12-04 | 1.3 | gateway.md | Мок-семантика: если последнее сообщение запроса — `role="tool"`, мок отвечает текстом (`finish_reason="stop"`) — цикл агента на моке завершается за 2 вызова; прочее поведение без изменений | Р2 |
| 2026-12-04 | 1.0 | llm.py | Первичный фриз (день 0): wire-типы `ChatMessage`/`ToolCall`/`FunctionCall`/`ToolDef`/`Usage`/`ChatResponse` + мапперы `messages_to_wire`/`parse_chat_completion`/`tool_defs_to_wire`/`tool_result_message` | Р1 |
| 2026-12-04 | 1.0 | tools.py | Первичный фриз (день 0): протокол `ToolHandler` | Р1 |
| 2026-12-04 | 1.0 | session_store.py | Первичный фриз (день 0): типизированный API на `ChatMessage` | Р1 |
| 2026-12-04 | 1.0 | command_executor.py | Первичный фриз (день 0): `CommandResult` + протокол `execute()` | Р1 |
| 2026-12-04 | 1.0 | agent_runner.py | Первичный фриз (день 0): `RunnerEvent` + протокол `AgentRunner` | Р1 |
| 2026-12-04 | 1.1 | session_store.py/.md | Канонизирован типизированный API на `ChatMessage` (dict-формат v1.0 заменён до появления реализаций); `get_messages(+limit)`; `replace_messages` оставлен — точка входа compaction (C5) | Р1 |
| 2026-12-04 | 1.1 | command_executor.py/.md | Метод `execute` (не `run` из спеки v1.0 — реализаций ещё не было); семантика таймаута/капа вывода/`\r` зафиксирована в каноне | Р1 |
| 2026-12-04 | 1.1 | agent_runner.py/.md | События канонизированы: `start`, `assistant_message`, `tool_call_started(+arguments)`, `tool_call_finished(result)`, `final_answer`, `error{message,error_type}`; `text_delta` зарезервирован под стриминг. Маппинг v1.0: run_finished→final_answer, call_id→tool_call_id, result_preview→result | Р1 |
| 2026-12-04 | 1.1 | llm.py | Endpoint уточнён: `/v1/chat/completions` (соответствие gateway.md v1.0); base URL — `JOBRAWARD_GATEWAY_URL` | Р1 |
| 2026-12-04 | 1.2 | session_store.py/.md, agent_runner.py/.md, llm.py | Канон приведён к day-0 v1.0 API Р2, уже реализованному в H2/H3 (dict-записи `append(role, content, meta)`, dict-события `call_id`/`run_finished`/`text_delta`); RunnerEvent-даташас упразднён. Добавлено: `replace_messages` (compaction C5), `close()`, бридж `message_to_entry`/`entry_to_message` (tool_calls переносятся в `meta`). Типизированный слой `ChatMessage` остаётся внутри цикла. C1 (Р1) адаптирован под канон | Р1 |
