# JobRadar — «Радар вакансий»

Личный AI-агент соискателя: сам следит за рынком, готовит материалы под вакансию,
планирует и ведёт воронку откликов. Одновременно — курсовой проект (месяц 1: ядро +
harness + базовые скиллы, месяц 2: доработка по требованиям).

**PRD:** [docs/job-radar-prd.md](docs/job-radar-prd.md) (v0.7 — источник истины)
**Правила агентов:** [AGENTS.md](AGENTS.md) · **Контракты:** [contracts/](contracts/README.md)

## Структура

```
agent_core/       # Р1: агентный цикл, тулы ядра, MCP-клиент, compaction   (C1–C5)
platform_core/    # Р2: шлюз, память, интерфейсы, песочница, наблюдаемость (H1–H5)
contracts/        # замороженные интерфейсы между потоками (§11.0)
skills/ mcp/ fixtures/  # скиллы, MCP-серверы, фикстуры
docs/             # PRD
tests/            # тесты всех компонентов (tests/agent_core/ — Р1)
```

`platform/` из PRD называется `platform_core/` — коллизия со stdlib (см. contracts/README.md).

## Быстрый старт

```bash
python -m venv .venv
.venv/bin/pip install -e ".[dev]"            # Windows: .venv\Scripts\pip ...
python -m pytest -q                          # юнит + guard
python3 -m unittest discover -s tests -t .   # ядро без зависимостей (stdlib unittest)
python3 examples/demo_c1.py                  # демо агентного цикла на мок-шлюзе

# шлюз без ключей (мок, детерминированный):
python -m platform_core.gateway.run_gateway --mock
# реальный режим (env OPENAI_API_KEY, опц. OPENAI_API_BASE):
python -m platform_core.gateway.run_gateway
```

Тесты шлюза сквозь реальный LiteLLM-прокси: `python -m pytest -q -m e2e`
(поднимает fake OpenAI + прокси на эфемерных портах, ~1–2 мин).

## Секундомер расхода (H1)

Каждый вызов LLM пишется в SQLite-леджер (`data/ledger.sqlite3`):

```python
from platform_core.gateway.client import GatewayClient
client = GatewayClient()
result = client.chat(messages, tier="cheap", skill="my-skill")
client.ledger.summary(days=30)   # токены/стоимость: всего, by_tier, by_skill
```

## Интерфейсы (H3)

`python -m platform_core.interfaces.cli` · `python -m platform_core.interfaces.tg_bot`
(токен TG — env `JOBRAWARD_TG_BOT_TOKEN`). Общий контекст сессий: `data/jobradar.sqlite3` —
начатое в TG продолжается в CLI.

## Статус (месяц 1)

| Тикет | Что | Владелец | Статус |
|---|---|---|---|
| день 0 | контракт-фриз: gateway, SessionStore, CommandExecutor, AgentRunner, llm wire | оба | **готово** (слито; канон — `contracts/*.py`) |
| C1 | Агентный цикл + нативный tool calling (реестр, мок-шлюз, HTTP-клиент, runner, in-memory store) | Р1 | **готово** (мок-шлюз; интеграция с GatewayClient — конец W2) |
| H1 | LLM-шлюз: LiteLLM, маршруты, бюджет, клиент, леджер, guard, e2e 6/6 | Р2 | **готово** |
| H2 | Память: SQLite-сессии + векторный поиск (VectorStore, MemoryService) | Р2 | **готово** |
| H3 | Интерфейсы ×2: CLI + TG-бот, общая память и очередь задач (TaskQueue), EchoRunner | Р2 | **готово** (на EchoRunner до слияния с C1) |
| C2 | ФС-инструменты + AGENTS/SKILL.md | Р1 | план W2 |
| B3/B2 | cal-mcp, напоминания поверх TaskQueue | Р2 | план W2–4 |
| B1/B5 | веб-поиск, gh-mcp | Р1 | план W2–3 |
| C3, C4, C5, H4, H5, B4, S0 | остальное месяца 1 | Р1/Р2 | план W3–4 |
