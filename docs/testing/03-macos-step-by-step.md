# Пошаговое ручное тестирование на macOS — JobRadar, месяц 1

Единый маршрут «от нуля до полного прогона» для Mac: шаг → команда → **ожидание**.
Пункты идут по порядку и зависят друг от друга. Нумерация секций и пунктов (A–L)
совпадает с [чеклистом тестирования](02-manual-testing-checklist.md) — PASS/FAIL
фиксируй в его протоколе. Подготовка соответствует [чеклисту подготовки](01-preparation-checklist.md)
(§1a — отличия macOS, §0 — матрица режимов).

Проверено на: macOS (Apple Silicon), Python 3.12.16 (Homebrew), venv в репо.
pwsh на mac **не нужен**, winget **не нужен** — на этих пунктах подготовительного
чеклиста для Windows просто ставь пропуск.

---

## Шаг 0. Системный аудит (~2 мин)

```bash
python3.12 --version       # 3.11+ (проверено: 3.12.16, brew python@3.12)
git --version
docker --version           # опционально: только для сценариев песочницы E1–E3/E6
```

- [ ] Всё на месте. Системный `python3` (Xcode CLT, 3.9.6) проектом **не используется**:
      brew-формула версионная и ставит только `python3.12`. Хочешь `python3` = 3.12 —
      добавь alias в `~/.zshrc`. `/bin/bash` системный (3.2) — тулам агента достаточно.

## Шаг 1. Код (~1 мин)

```bash
cd <путь>/jobradar
git pull --rebase          # Already up to date / fast-forward
git status --short         # пусто (кроме data/)
```

- [ ] Дерево чистое, `git log --oneline -1` показывает свежий коммит main.

## Шаг 2. Окружение (~2 мин; если `.venv` уже собран — только проверка)

```bash
python3.12 -m venv .venv                   # пропусти, если .venv есть (там уже 3.12.16)
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -c "import agent_core.loop, platform_core.agent_setup; print('imports ok')"
```

- [ ] `Successfully installed … jobradar-0.1.0 …` (при обновлении кода — repeat install).
- [ ] `imports ok`.

## Шаг 3. Автотесты (~1 мин полный)

```bash
.venv/bin/python -m pytest -q              # полный, включая e2e через реальный LiteLLM
.venv/bin/python -m unittest discover -s tests/agent_core -t .   # ядро на stdlib
python3 examples/demo_month1.py            # сквозное демо, прокси не нужен
```

- [ ] **Ожидание на macOS:** `193 passed, 9 skipped` — в отличие от Windows здесь
      выполняются 6 «bash-specific» shell-тестов Р1; skip = 3 docker-интеграционных
      (демон не поднят) + Windows-специфичные pwsh-тесты. `failed` быть не должно.
- [ ] Демо печатает два хода агента и строку «Компоненты месяца 1 … — OK».
- [ ] (опционально, один раз) Глобальная команда из любого каталога:
      `./run.sh --install` → дальше просто `jobradar` (обёртка в PATH указывает на
      репозиторий; удалить — `rm /opt/homebrew/bin/jobradar` или из ~/.local/bin).

## Шаг 4. Мок-шлюз (терминал 1, оставь работать)

```bash
export JOBRAWARD_GATEWAY_KEY=sk-jobradar-local    # фиксируем ключ сессии
.venv/bin/python -m platform_core.gateway.run_gateway --mock
```

- [ ] Вывод: `[gateway] fake OpenAI: http://127.0.0.1:9101 …`, затем
      `[gateway] готов: http://127.0.0.1:4000` (ключ из env, а не сгенерированный —
      так его знают оба терминала; ⚠️ на mac это чинилось в `871bd0d`, нужен свежий pull).

```bash
curl -s http://127.0.0.1:4000/health/liveliness   # I'm alive!
```

- [ ] **A1** выполнен. Сценарии A2–A4 (маршруты, 401 без ключа, семантика мока) — по чеклисту.

## Шаг 5. CLI, режим заглушки (терминал 2, ~3 мин)

```bash
.venv/bin/python -m platform_core.interfaces.cli
```

- [ ] **B1–B5**: баннер `режим: echo…`; ввод `проверка связи` → `эхо: проверка связи`;
      `/history`; `/tasks` (`очередь пуста`); `/exit` — без трейсбеков.

## Шаг 6. CLI, агентный режим (терминал 2, ключ шлюза в env!)

```bash
export JOBRAWARD_GATEWAY_KEY=sk-jobradar-local
.venv/bin/python -m platform_core.interfaces.cli --runner agent --mcp extcal --no-web
```

- [ ] **C1–C2.** Баннер шлюза `МОК-режим…`; сборка: `агент: цикл C1, модель tier=smart,
      исполнитель shell: local`; строка `тулы (N)`; `скиллы: external-calendar, github,
      personal-calendar, reminders, web-search`; `MCP: extcal (3 тулов): ok`
      (gh-строки не будет — `--mcp extcal`; убери флаг, чтобы подключить и gh).
- [ ] **C3.** Ввод `прочитай note.txt и скажи, что там` → `[тул] echo(…)` →
      `[тул] echo → ok: …` → финал `mock-ok: результат тула получен`
      (мок проверяет механику tool calling, не смыслы — gateway v1.3).
- [ ] **C4–C6.** `/tools`, `/history` (полный транскрипт хода), `/tasks`.
- [ ] **L1.** В третьем терминале запусти CLI `--runner agent` **без** ключа шлюза →
      баннер `шлюз: НЕДОСТУПЕН (…) — вызовы модели упадут` + подсказка `run_gateway --mock`.

## Шаг 7. Jail и MCP-пробники (терминал 3, без модели)

```bash
# D4: выход за jail перехвачен
.venv/bin/python -c "from agent_core.tools.fs import FileSystemTools; fs=FileSystemTools('data/workspace'); print(fs.read('/etc/hosts'))"
# → Error: … escapes workspace root

# G1: внешний календарь (фикстура career.ics)
.venv/bin/python -m platform_core.mcp_probe --server extcal --tool extcal_get_deadlines --args '{"days": 400}'

# I1: GitHub (без токена — лимит 60/ч)
.venv/bin/python -m platform_core.mcp_probe --server gh --tool gh_get_profile --args '{"username": "octocat"}'
```

- [ ] D4 → Error-текст; G1 → JSON, дедлайны первыми с `days_left`; I1 → JSON профиля.

## Шаг 8. Личный календарь: Radicale-стенд (терминал 3)

```bash
.venv/bin/python -m platform_core.caldav.radicale_stand
# печатает CALDAV_URL=http://127.0.0.1:5377/jobradar/personal/
```

В терминале агента (перезапусти CLI с полным MCP):

```bash
export CALDAV_URL=http://127.0.0.1:5377/jobradar/personal/
export CALDAV_USER=jobradar
export CALDAV_PASSWORD=secret
.venv/bin/python -m platform_core.interfaces.cli --runner agent
```

- [ ] **H1.** Probe: `.venv/bin/python -m platform_core.mcp_probe --server cal --tool cal_list_events`
      → `{"count": 0, …}`. Баннер агента теперь включает `MCP: cal (N тулов): ok`.

## Шаг 9. Напоминания (механика, без модели)

- [ ] **F1–F4** по чеклисту: snippet с `TaskQueue('data/jobradar.sqlite3')` →
      подтверждение с временем; открытый CLI в момент срабатывания печатает
      `[НАПОМИНАНИЕ] …`; `/tasks` показывает `[done] reminder → local`; cron-вариант
      возвращает ближайшее 09:00.

## Шаг 10. Наблюдаемость

```bash
.venv/bin/python -m platform_core.observability.dashboard
```

- [ ] **K1–K3.** `вызовы: N` > 0 после секции C+; трасса `trace.start:agent.run` →
      `tool:…` → `trace.end` с токенами; `data/trace.jsonl` — построчно валидный JSON,
      `data/ledger.sqlite3` существует.

## Шаг 11. Живой GLM (опционально — содержательные диалоги)

```bash
export OPENAI_API_KEY=<ключ Z.AI>
export OPENAI_API_BASE=https://api.z.ai/api/paas/v4
.venv/bin/python -m platform_core.gateway.run_gateway      # терминал 1, без --mock
```

- [ ] Тир-модели: `jobradar-cheap = glm-5.3-flash`, `jobradar-smart = glm-5.3` (litellm.config.yaml).
- [ ] Перезапусти CLI `--runner agent` и прогони содержательные сценарии чеклиста:
      **D1–D3** (создать/прочитать/править `todo.txt`), **E4–E5** (gating `rm -rf` +
      подтверждение `[y/N]`), **G2** (дедлайны через агента), **H2–H4** (событие с
      подтверждением + чтение недели), **I2** (профиль octocat), **F5** (напоминание
      через агента). Расход — в леджере, бюджет шлюза $10/мес.

## Шаг 12. Docker-песочница (опционально)

```bash
open -a Docker            # дождись «Engine running»
docker run --rm hello-world
docker pull python:3.12-slim
```

- [ ] **E1–E3, E6**: `uname -s` в контейнере → `Linux`; jail cwd `/workspace/...`;
      таймаут убивает контейнер (`-1 True`); сеть изолирована; перезапуск CLI с
      `--executor docker` — баннер `исполнитель shell: docker`.

## Шаг 13. Telegram (опционально)

```bash
export JOBRAWARD_TG_BOT_TOKEN=<токен BotFather>
export JOBRAWARD_TG_OWNER_ID=<твой chat_id>
.venv/bin/python -m platform_core.interfaces.tg_bot --runner agent --mcp none --no-web
```

- [ ] **J1–J7** по чеклисту: ответ бота, доставка напоминания в TG по `chat_id`,
      изоляция каналов, общий контекст с CLI (`/history` видит сообщения из TG),
      ошибка шлюза не «молчит», чанкинг длинных ответов, переживание перезапуска.

## Шаг 14. Границы и гигиена

- [ ] **L3.** `git status` не показывает `.env`/`data/`; ключи — только в env.
- [ ] **Ложный health Docker:** надёжная проверка движка — `docker run --rm hello-world`,
      не `docker info` (L2).
- [ ] Результаты — в [протокол прогона](02-manual-testing-checklist.md) (таблица PASS/FAIL
      в конце чеклиста тестирования).

---

## Шпаргалка: что где живёт

| Сущность | Где |
|---|---|
| venv | `.venv/` (python 3.12), команды — `.venv/bin/python` |
| БД сессий/очереди | `data/jobradar.sqlite3` (CLI `--db` переопределяет) |
| Workspace агента (jail ФС/shell) | `data/workspace/` |
| Леджер расхода / трасса | `data/ledger.sqlite3` / `data/trace.jsonl` |
| Креды | только env; `.env` в git не попадает |
| Известный mac-питфолл | запуск шлюза требует свежий pull (фикс `871bd0d` — venv-симлинк litellm) |
