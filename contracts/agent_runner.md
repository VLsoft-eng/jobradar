# Контракт: AgentRunner (C1 × H3) — v1.1

Канон — исполняемый [agent_runner.py](agent_runner.py); эта спека описывает семантику.
Запуск одного прогона агента. Потребители — интерфейсы H3 (CLI/TG); реализация — C1 (Р1).
До слияния H3 строится на заглушке `EchoRunner` (Р2).

## Интерфейс (канон, Python)

```python
@dataclass
class RunnerEvent:
    type: str
    payload: dict

class AgentRunner(Protocol):
    def run(self, session_id: str, user_message: str) -> Iterator[RunnerEvent]: ...
```

## События прогона (поток `RunnerEvent`, порядок гарантирован)

| type | payload | Смысл |
|---|---|---|
| `start` | `session_id, user_message` | прогон начался |
| `assistant_message` | `message: ChatMessage, iteration: int` | ответ модели (текст и/или tool_calls) |
| `tool_call_started` | `tool_call_id, name, arguments: str` | агент вызвал тул |
| `tool_call_finished` | `tool_call_id, name, result: str, ok: bool` | результат тула (ошибка тула — текстом в `result`, `ok=False`) |
| `final_answer` | `text, iterations, prompt_tokens, completion_tokens` | финальный ответ, прогон завершён |
| `error` | `message: str, error_type: str` | фатальная ошибка; после неё поток завершается |
| `text_delta` | `text: str` | **зарезервировано** под стриминг (появится после W2; интерфейсы обязаны терпеть неизвестные типы) |

Соответствие v1.0 → v1.1: `run_finished` → `final_answer`, `call_id` → `tool_call_id`,
`result_preview` → `result`; добавлены `start` и `assistant_message`.

## Семантика

- Один вызов `run()` = один ход пользователя (возможно много итераций цикла внутри).
- Реализация Runner'а сама пишет транскрипт в `SessionStore` (user/assistant/tool записи
  по мере появления) — интерфейсы ничего не хранят сами, только читают: «начатое в TG
  продолжается в CLI».
- `final_answer` несёт суммарные токены всех LLM-вызовов прогона; расход по вызовам
  уже записан леджером шлюза (H1).
- Потокобезопасность: один прогон = один поток/таск; параллельные прогоны разных сессий допустимы.
- Прерывание пользователем (Ctrl+C в CLI) — исключение из `run()`; реализация чистит за собой.

## Реализации

| Класс | Владелец | Тикет |
|---|---|---|
| `agent_core.runner.CoreAgentRunner` | Р1 | C1, готово |
| `EchoRunner`-заглушка | Р2 | H3 (до слияния) |
