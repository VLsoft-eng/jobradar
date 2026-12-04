# Контракт: LLM-шлюз (H1) — v1.3, 2026-12-04 (v1.0 заморожен 2026-12-04)

> **v1.3:** мок-семантика дополнена правилом завершения цикла: если последнее сообщение
> запроса — результат тула (`role = "tool"`), мок отвечает текстом `"mock-ok: результат
> тула получен"` с `finish_reason = "stop"`. Ход агента на моке = ровно один `tool_call`
> `echo` + финальный текст (2 вызова LLM). Прежнее поведение для запросов без
> tool-сообщений не изменилось.
> **v1.2:** добавлен логический маршрут `jobradar-embed` (эмбеддинги) — чат-маршруты не
> обслуживают /v1/embeddings в реальном режиме.
> **v1.1:** авторизация стала обязательной — новый LiteLLM отказывается стартовать без
> мастер-ключа. `JOBRAWARD_GATEWAY_KEY` обязателен на процессе шлюза; клиент шлёт его
> как Bearer. Одно значение на обе стороны (личный инструмент, один пользователь).

Единая точка всех вызовов моделей (PRD §6 «Бюджет», §11.0). **Прямые вызовы API
провайдеров из кода проекта запрещены** — единственный путь в коде:
`platform_core/gateway/client.py` (`GatewayClient`). Нарушение ловит
`tests/test_gateway_guard.py`.

## Запуск

- Реальный режим: `litellm --config platform_core/gateway/litellm.config.yaml --port 4000`
  (нужны env `OPENAI_API_KEY`, опционально `OPENAI_API_BASE` — любой OpenAI-совместимый
  провайдер).
- Мок-режим без ключей: `python -m platform_core.gateway.run_gateway --mock`
  (поднимает fake-сервер на `127.0.0.1:9101` + LiteLLM-прокси на `127.0.0.1:4000`;
  все три маршрута отвечают детерминированно).

## Окружение

| Переменная | Значение по умолчанию | Смысл |
|---|---|---|
| `JOBRAWARD_GATEWAY_URL` | `http://127.0.0.1:4000` | базовый URL шлюза |
| `JOBRAWARD_GATEWAY_KEY` | **обязателен** (v1.1) | мастер-ключ шлюза; клиент передаёт то же значение как `Authorization: Bearer` |
| `JOBRAWARD_LEDGER_PATH` | `data/ledger.sqlite3` | файл SQLite-леджера расхода |
| `OPENAI_API_KEY` / `OPENAI_API_BASE` | — | креды провайдера — только env (PRD §6), в код не класть |

## Маршруты (логические имена моделей, зафиксированы)

| Имя | Назначение | Tier клиента |
|---|---|---|
| `jobradar-cheap` | классификация, скоринг, извлечение | `cheap` |
| `jobradar-smart` | генерация текста, сложные рассуждения | `smart` |
| `jobradar-embed` | эмбеддинги для векторной памяти (H2) — только /v1/embeddings | `embed` (клиент: `embed(texts)` по умолчанию) |
| `jobradar-mock` | детерминированный мок для тестов/разработки | `mock` |

Мок-режим отвечает на **все** логические имена одинаково (см. «Семантика мока»).

## API — OpenAI-совместимый

- `POST /v1/chat/completions` — тело: `{model, messages, tools?, temperature?,
  max_tokens?, stream?}`; `messages` и `tools` — схемы OpenAI Chat Completions
  (`tool_calls` в ответе — стандартный формат).
- `POST /v1/embeddings` — `{model, input: string[]}` → `data[i].embedding: float[]`
  (используется H2).
- `GET /v1/models` — список маршрутов.
- `GET /health/liveliness` — `200 "I'm alive!"` для readiness-поллинга.

### Ответ chat/completions (не-стриминг)

```json
{
  "id": "...", "object": "chat.completion", "model": "jobradar-mock",
  "choices": [{"index": 0,
               "message": {"role": "assistant", "content": "текст",
                           "tool_calls": [{"id": "call_1", "type": "function",
                                           "function": {"name": "echo",
                                                        "arguments": "{\"text\": \"...\"}"}}]},
               "finish_reason": "stop | tool_calls"}],
  "usage": {"prompt_tokens": 12, "completion_tokens": 7, "total_tokens": 19}
}
```

### Стриминг

`stream: true` → SSE: строки `data: {chunk}` (дельты `choices[0].delta.content`),
завершение `data: [DONE]`. С `stream_options: {"include_usage": true}` последний чанк
несёт `usage`.

### Ошибки

HTTP-статус + `{"error": {"message": "...", "type": "..."}}`. Клиент оборачивает в
`GatewayError(status, message)`. Ретраи с backoff — на стороне вызывающего (C1).

## Семантика мока (`jobradar-mock`, детерминированная — основа тестов C1/S0)

1. Без `tools`: `content` = текст последнего сообщения пользователя (или `"mock-ok"`),
   `finish_reason = "stop"`.
2. С `tools` (непустой список) и **без** tool-сообщения в конце: ровно один `tool_call` —
   `{"name": "echo", "arguments": "{\"text\": \"<текст последнего сообщения
   пользователя>\"}"}`, `finish_reason = "tool_calls"`, `content = null`.
3. **(v1.3)** Если последнее сообщение запроса имеет `role = "tool"` (в запросе есть
   `tools`): `content = "mock-ok: результат тула получен"`, `finish_reason = "stop"` —
   цикл агента завершается. Мок моделирует только механику tool calling, не смыслы:
   для содержательных диалогов нужен живой провайдер.
4. `usage`: `prompt_tokens = max(1, ceil(байт_запроса / 4))`, `completion_tokens = 7`.
   Стоимость 0.

## Учёт расхода (видимость — DoD H1)

Клиент записывает каждый вызов в SQLite-леджер: ts, tier, model, skill, токены
(prompt/completion/total), cost_usd, latency_ms, status, error. `skill` — необязательная
метка вызывающего (скилл/тул), база учёта по скиллам для P2.

API леджера: `SpendLedger(path)` · `.record(...)` · `.summary(days=None)` →
`{"calls", "prompt_tokens", "completion_tokens", "total_tokens", "cost_usd",
"by_tier": {...}, "by_skill": {...}}`.

## Бюджет

Шлюз: `litellm_settings.max_budget: 10` USD / `budget_duration: 30d` (цель PRD ≤ $10/мес;
персистентность лимита — с БД шлюза, леджер даёт локальный учёт независимо от неё).

## Границы

- Добавление маршрута/модели — правка `litellm.config.yaml`, контракт меняется только
  при добавлении **логического имени** или изменении формата.
- Ничто в `agent_core/`, `platform_core/` вне `gateway/`, `skills/`, `mcp/` не имеет
  права импортировать `openai`/`anthropic`/`litellm` — только `GatewayClient`.
