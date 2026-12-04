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
| день 0 | контракт-фриз: gateway, SessionStore, CommandExecutor, AgentRunner, llm wire | оба | **готово** (слито; канон — `contracts/*.py`, v1.2) |
| C1 | Агентный цикл + нативный tool calling (реестр, мок-шлюз, HTTP-клиент, runner, in-memory store) | Р1 | **готово** |
| C2 | ФС-инструменты (read/write/edit/list_dir, jail), AGENTS.md loader, SKILL.md discovery + load_skill, prompt builder | Р1 | **готово** |
| C3 | Shell-тул + LocalCommandExecutor (pwsh 7+/bash), таймауты/капы, gating опасных команд, jail cwd | Р1 | **готово** |
| C4 | MCP-клиент (stdio JSON-RPC 2.0) + мини-фреймворк серверов + echo-стенд | Р1 | **готово** |
| C5 | Compaction: учёт токенов, порог, суммаризация через шлюз, replace_messages; runner(+compactor) | Р1 | **готово** |
| B1 | Веб-поиск: web_search (Tavily, TAVILY_API_KEY) + fetch_page | Р1 | **готово** (транспорт инъекцируется) |
| B5 | gh-mcp: 5 тулов GitHub API (PAT из env GITHUB_TOKEN) поверх C4 | Р1 | **готово** |
| C1×H1 | W2-интеграция: GatewayLLMGateway адаптер (мок → живой шлюз = конструкция) | Р1 | **готово** |
| S0 | Scenario-replay тесты + сквозное демо (`examples/demo_month1.py`) | Р1 | **готово** (135 passed) |
| H1 | LLM-шлюз: LiteLLM, маршруты, бюджет, клиент, леджер, guard, e2e 6/6 | Р2 | **готово** |
| H2 | Память: SQLite-сессии + векторный поиск (VectorStore, MemoryService) | Р2 | **готово** |
| H3 | Интерфейсы ×2: CLI + TG-бот, TaskQueue, EchoRunner | Р2 | **готово** (флаг `--runner agent` подключит C1) |
| B2 | Напоминания: set_reminder (тул для C1), мини-cron + parse_when, доставка в CLI/TG | Р2 | **готово** (DoD «через 2 минуты» / «каждое утро в 9:00») |
| B3 | cal-mcp: CalDAV-клиент на httpx (MKCALENDAR/PUT/REPORT), gating cal_create_event, Radicale-стенд | Р2 | **готово** (Яндекс = env CALDAV_URL/USER/PASSWORD) |
| B4 | extcal-mcp: YAML-реестр ICS, парсер (unfold/UTC/all-day), кэш, extcal_get_deadlines | Р2 | **готово** |
| H4 | Песочница: DockerCommandExecutor (network=none, caps, hard-timeout kill) | Р2 | **готово** (интеграция с живым демоном) |
| H5 | Наблюдаемость: JSONL-трейсер (trace/span+usage), дашборд `platform_core.observability.dashboard` | Р2 | **готово** |
| C3×H4 | executor-фабрика: local → docker = `JOBRADAR_EXECUTOR_BACKEND` (конфиг, не код) | Р2 | **готово** |

**Итог месяца 1:** весь ТЗ закрыт — ядро (30 б) + harness (20 б) + базовые скиллы (10 б). Опциональный X1 (вишлист-трекер, до 5 доп.) — по остатку времени.

Демо: `python3 examples/demo_month1.py` (сквозное), `python3 examples/demo_c1.py` (только цикл).
Тесты: `python3 -m unittest discover -s tests -t .` · `python -m pytest -q -m "not e2e"` · e2e шлюза `-m e2e`.
Наблюдаемость: `python -m platform_core.observability.dashboard [days]`.
