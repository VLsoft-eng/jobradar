# contracts/ — замороженные интерфейсы (§11.0)

Единственное место, где потоки Р1 и Р2 соприкасаются. Всё, что нужно чужому агенту,
живёт здесь — не в устных договорённостях и не в чужом коде.

## Канон и спеки

- **Канон — исполняемые Python-контракты `contracts/*.py`**: типы, протоколы и мапперы
  wire-формата (одна реализация парсинга = ноль расхождений между потоками).
- `contracts/*.md` — проза-спеки с семантикой. `gateway.md` — фриз v1.0 Р2, реализован в H1
  (LiteLLM, `/v1/chat/completions`, маршруты `jobradar-cheap|smart|mock`).
  `session_store.md`, `command_executor.md`, `agent_runner.md` приведены к канону `.py` в v1.1.

## Правила заморозки

1. Смена контракта — **отдельный коммит** с префиксом `[contract]` + запись в
   `contracts/CHANGELOG.md`. Чужой агент подхватывает при следующем `git pull --rebase`.
2. При конфликте приоритет разрешения: **`contracts/` > собственный код**. Если чужой код
   расходится с контрактом — минимальная правка чужой стороны коммитом `[fix-contract]`.
3. Обратно-совместимые добавления (новое optional-поле, новый метод) — можно;
   переименование/удаление/смена сигнатуры в месяце 1 — нельзя.
4. Реализация — в пакете владельца, не здесь. Тикет никогда не ждёт чужой тикет:
   пишем против контракта на заглушке/моке/фикстуре.
5. Новый контракт в день 0 и в W1 месяца 2 — сразу в этот каталог, до начала реализации
   зависящих тикетов.

## Состав

| Контракт | Пара тикетов | Реализация | Статус |
|---|---|---|---|
| [llm.py](llm.py) + [gateway.md](gateway.md) | H1 × C1 (живой шлюз — флаг с W2) | `agent_core.llm.client.OpenAICompatClient` (Р1, мок/тесты), `GatewayClient` (Р2, прод) | v1.0 заморожен |
| [tools.py](tools.py) | C1 × реестр тулов | `agent_core.tools.registry.ToolRegistry` (Р1) | v1.0 заморожен |
| [session_store.py](session_store.py) + [session_store.md](session_store.md) | C5 × H2 | in-memory (Р1) → SQLite (Р2) | v1.0, канон `.py` |
| [command_executor.py](command_executor.py) + [command_executor.md](command_executor.md) | C3 × H4 | `local` (Р1) / `docker` (Р2) | v1.0, канон `.py` |
| [agent_runner.py](agent_runner.py) + [agent_runner.md](agent_runner.md) | C1 × H3 | `CoreAgentRunner` (Р1), EchoRunner-заглушка (Р2 для H3) | v1.0, канон `.py` |
| mcp-контракты cal/extcal/gh (B3–B5) | C4 × B3–B5 | — | W1, владелец B3–B5 |

## Отступление от PRD: имена пакетов

PRD §11.0 называет пакеты `agent_core/` и `platform/`. Каталог `platform/` в Python-репо
в корне проекта затеняет stdlib-модуль `platform` (его импортируют uvicorn/litellm и др.)
и ломает окружение. Пакет Р2 называется **`platform_core/`** — семантика владельцев
сохранена, отступление зафиксировано здесь и в корневом `AGENTS.md`. `agent_core/` — без
изменений.
