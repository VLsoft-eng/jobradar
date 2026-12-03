# Контракт: AgentRunner (C1 × H3) — v1.2

Канон — исполняемый [agent_runner.py](agent_runner.py); эта спека описывает семантику.
Запуск одного прогона агента. Потребители — интерфейсы H3 (CLI/TG); реализация — C1 (Р1).
Заглушка Р2 (`EchoRunner`) использует тот же контракт и остаётся совместимой.

## Интерфейс (канон, Python)

```python
class AgentRunner(Protocol):
    def run(self, session_id: str, user_message: str) -> Iterator[dict]: ...
```

## События прогона (поток dict'ов, порядок гарантирован)

| type | Поля | Смысл |
|---|---|---|
| `tool_call_started` | `call_id, name, arguments: str` | агент вызвал тул |
| `tool_call_finished` | `call_id, name, result_preview: str, ok: bool` | результат тула |
| `text_delta` | `text: str` | дельта ответа ассистента (конкатенация = полный текст) |
| `run_finished` | `usage: {prompt_tokens, completion_tokens, total_tokens}, cost_usd: float \| None` | прогон завершён |
| `error` | `message: str, error_type: str` | фатальная ошибка прогона; после него поток завершается |
| `start` | `session_id, user_message` | необязательное событие начала прогона |

Интерфейсы обязаны терпеть неизвестные типы событий. Реализации могут добавлять
дополнительные ключи в payload (например `iterations` в `run_finished`).

## Семантика

- Один вызов `run()` = один ход пользователя (возможно много итераций цикла внутри).
- События/записи пишутся в `SessionStore` реализацией Runner'а (user/assistant/tool
  записи; assistant-сообщение с tool_calls — через `meta`, см.
  `contracts/llm.py::message_to_entry`) — интерфейсы ничего не хранят сами, только читают.
- `run_finished.usage` — суммарные токены всех LLM-вызовов прогона; расход по вызовам
  уже записан леджером шлюза (H1); `cost_usd` — от леджера, если известна цена.
- Потокобезопасность: один прогон = один поток/таск; параллельные прогоны разных сессий допустимы.
- Прерывание пользователем (Ctrl+C в CLI) — исключение из `run()`; реализация чистит за собой.

## Реализации

| Класс | Владелец | Тикет |
|---|---|---|
| `agent_core.runner.CoreAgentRunner` | Р1 | C1, готово |
| `platform_core.interfaces.echo_runner.EchoRunner` (заглушка) | Р2 | H3, до слияния с C1 |
