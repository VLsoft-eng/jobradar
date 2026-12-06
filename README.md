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

Одна команда — шлюз в фоне + агент в pretty-CLI в духе Claude Code (при выходе шлюз глохнет):

```bash
cp .env.example .env    # заполни OPENAI_API_KEY -> живой GLM; пусто = мок без ключей
./run.sh --install      # один раз: глобальная команда `jobradar` из любого каталога
jobradar                # pretty-CLI: / — автодополнение команд, Ctrl+C — прервать ход
jobradar --plain        # простой CLI без оформления
```

⚠️ На Windows `python3` — заглушка Microsoft Store; везде используй `python`.

```bash
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"        # Windows; на Linux/macOS: .venv/bin/pip
python -m pytest -q                          # все тесты (юнит + guard + e2e)
python -m unittest discover -s tests/agent_core -t .   # ядро без зависимостей (stdlib)
python examples/demo_c1.py                   # демо агентного цикла на мок-шлюзе

# шлюз без ключей (мок, детерминированный):
python -m platform_core.gateway.run_gateway --mock   # ключ из вывода — в env JOBRAWARD_GATEWAY_KEY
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

## Интерфейсы (H3) и сборка агента (W4)

```bash
# CLI: заглушка echo (default) или настоящий агент C1–C5
python -m platform_core.interfaces.cli
python -m platform_core.interfaces.cli --runner agent --mcp extcal --no-web

# Web-оболочка: чат в браузере поверх того же агента (порт 8080)
python -m platform_core.interfaces.web_ui --runner agent

# Telegram-бот (токен — env JOBRAWARD_TG_BOT_TOKEN)
python -m platform_core.interfaces.tg_bot --runner agent

# пробник MCP-сервера без агента; стенд личного календаря
python -m platform_core.mcp_probe --server extcal --tool extcal_get_deadlines --args '{"days": 400}'
python -m platform_core.caldav.radicale_stand
```

Общий контекст CLI и TG — одна SQLite (`data/jobradar.sqlite3`): сессии и очередь задач;
напоминания доставляются в канал-источник (`local` → терминал, `telegram` → чат).
Составка агента — `platform_core/agent_setup.py` (`build_agent`): реестр тулов
(файлы C2, shell C3×H4, веб B1, напоминания B2, MCP B3–B5 через C4, скиллы),
промпт с AGENTS.md, compaction (C5), трассировка (H5).

## Ручное тестирование

- [Чеклист подготовки](docs/testing/01-preparation-checklist.md) — окружение, стенды, дымовые автотесты
- [Чеклист ручного тестирования](docs/testing/02-manual-testing-checklist.md) — сценарии A–L с ожидаемыми результатами и протоколом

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
| H3 | Интерфейсы ×2: CLI + TG-бот, TaskQueue, общий контекст | Р2 | **готово** (`--runner echo\|agent`) |
| B2 | Напоминания: set_reminder (тул для C1), мини-cron + parse_when, доставка в CLI/TG | Р2 | **готово** (DoD «через 2 минуты» / «каждое утро в 9:00») |
| B3 | cal-mcp: CalDAV-клиент на httpx (MKCALENDAR/PUT/REPORT), gating cal_create_event, Radicale-стенд | Р2 | **готово** (Яндекс = env CALDAV_URL/USER/PASSWORD) |
| B4 | extcal-mcp: YAML-реестр ICS, парсер (unfold/UTC/all-day), кэш, extcal_get_deadlines | Р2 | **готово** |
| H4 | Песочница: DockerCommandExecutor (network=none, caps, hard-timeout kill) | Р2 | **готово** (интеграция с живым демоном) |
| H5 | Наблюдаемость: JSONL-трейсер (trace/span+usage), дашборд `platform_core.observability.dashboard` | Р2 | **готово** |
| C3×H4 | executor-фабрика: local → docker = `JOBRADAR_EXECUTOR_BACKEND` (конфиг, не код) | Р2 | **готово** |

**Итог месяца 1:** весь ТЗ закрыт — ядро (30 б) + harness (20 б) + базовые скиллы (10 б). Опциональный X1 (вишлист-трекер, до 5 доп.) — по остатку времени.

Демо: `python examples/demo_month1.py` (сквозное), `python examples/demo_c1.py` (только цикл) — из venv.
Тесты: `python -m unittest discover -s tests -t .` · `python -m pytest -q -m "not e2e"` · e2e шлюза `-m e2e`.
Наблюдаемость: `python -m platform_core.observability.dashboard [days]`.
