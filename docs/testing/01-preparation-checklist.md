# Чеклист подготовки к ручному тестированию — JobRadar, месяц 1

Прогони **до** ручных сценариев ([чеклист тестирования](02-manual-testing-checklist.md)).
Каждый пункт: команда → ожидаемый результат. Ничего не пропуская идти сверху вниз —
пункты зависят от предыдущих.

Среда-эталон: Windows 11, Python 3.13, Git Bash (или PowerShell), репо `C:\Users\Lenovo\jobradar`.
На других машинах команды те же, пути — свои; **отличия для macOS — §1a ниже**,
сквозной mac-маршрут «от нуля до прогона» — [03-macos-step-by-step.md](03-macos-step-by-step.md).

---

## 0. Матрица режимов — реши, что тестируешь

| Переключатель | Варианты | Как задаётся |
|---|---|---|
| LLM-шлюз | мок (без ключей) / живой провайдер | `run_gateway --mock` / `run_gateway` + `OPENAI_API_KEY` |
| Агент в интерфейсах | заглушка echo / настоящий цикл C1–C5 | `--runner echo` (default) / `--runner agent` |
| Shell-исполнитель | host (pwsh/bash) / контейнер Docker | `--executor local` (default) / `--executor docker` или env `JOBRADAR_EXECUTOR_BACKEND` |
| Личный календарь | нет / Radicale-стенд / Яндекс | env `CALDAV_URL/CALDAV_USER/CALDAV_PASSWORD` |
| MCP-серверы | все доступные / выбор / none | `--mcp extcal,cal,gh` / `--mcp none` |

Минимальный проход (рекомендую первый раз): мок-шлюз + agent + local + Radicale-стенд + MCP без cal.
Каждый пункт чеклиста помечен, какой режим требует.

---

## 1. Системные требования и аудит окружения

- [ ] Windows 10/11 x64, ~3 ГБ свободного места (venv + Docker-образы)
- [ ] Python ≥ 3.11 (проверено на 3.13):
      ```bash
      python --version
      ```
- [ ] ⚠️ На Windows **не используй `python3`** — это заглушка Microsoft Store
      (команда «выполняется», ничего не делает). Везде `python` / `.venv\Scripts\python`.
- [ ] Git: `git --version`
- [ ] PowerShell 7+ (нужен shell-тулу на хосте; 5.1 не подходит):
      ```bash
      pwsh --version        # ожидание: PowerShell 7.x
      ```
      Нет — `winget install Microsoft.PowerShell`.
- [ ] Docker Desktop + WSL2 (нужен только для песочницы H4; без него остальные
      сценарии работают, 3 автотеста будут skip):
      ```bash
      docker --version      # 27.x
      wsl -l -v             # docker-desktop в списке
      ```

### 1a. Отличия для macOS

Код кроссплатформенный по дизайну: shell-тул на не-Windows хосте использует
`/bin/bash` (pwsh на mac **не нужен вовсе** — это требование рубрики для Windows).
Отличия только в командах подготовки:

| Что | Windows (эталон) | macOS |
|---|---|---|
| pip/python в venv | `.venv\Scripts\pip`, `.venv\Scripts\python` | `.venv/bin/pip`, `.venv/bin/python` |
| интерпретатор | `python` (`python3` — Store-заглушка!) | `python3` системный настоящий; внутри venv — просто `python` |
| pwsh 7+ | обязателен (shell-тул хоста) | не нужен |
| winget | да | нет (Homebrew), и не нужен |
| Docker Desktop | WSL2-бэкенд | обычный бэкенд; первый запуск может спросить разрешения Gatekeeper |

- [ ] mac: brew-формула версионная — «голого» `python3` она не даёт: проверяй
      `python3.12 --version` → 3.11+; `python3.12 -m venv .venv`; дальше везде
      `.venv/bin/python` (или активируй venv: `source .venv/bin/activate`).
      Системный `python3` (Xcode CLT, 3.9) проектом не используется.
- [ ] mac: экспорт переменных — `export KEY=value` (как в Git Bash-примерах).
- [ ] mac: `/bin/bash` — древний 3.2: для тулов агента достаточно; свои сложные
      скрипты пиши совместимо или ставь `brew install bash`.
- [ ] mac: ожидания автотестов §7 — 6 «bash-specific» skip-ов **исчезнут** (тесты
      выполнятся), останутся только 3 docker-интеграционных при незапущенном демоне.

## 2. Код

- [ ] Клонировать/обновить репо:
      ```bash
      git clone https://github.com/VLsoft-eng/jobradar.git   # или cd в существующий
      cd jobradar && git pull --rebase
      git log --oneline -1    # свежий коммит на main
      ```
- [ ] Рабочее дерево чистое: `git status --short` → пусто (кроме `data/`).

## 3. Python-окружение

- [ ] Создать venv и установить проект ( editable + dev-зависимости, включая
      `pyyaml` для extcal и `radicale` для стенда календаря):
      ```bash
      python -m venv .venv
      .venv/Scripts/pip install -e ".[dev]"
      ```
      Ожидание: «Successfully installed … jobradar-0.1.0 …». Если setuptools ругается
      на «Multiple top-level packages» — у тебя старый код до фикса pyproject, сделай pull.
- [ ] Проверка импортов обоих слоёв:
      ```bash
      .venv/Scripts/python -c "import agent_core.loop, platform_core.agent_setup; print('imports ok')"
      ```

## 4. Docker (только для сценариев песочницы)

- [ ] Запустить Docker Desktop (GUI или `"C:\Program Files\Docker\Docker\Docker Desktop.exe"`),
      дождаться статуса «Engine running» (~30–60 с).
- [ ] Движок жив (надёжная проверка — именно `run`, а не `info`:
      `info` может вернуть 0 даже при мёртвом движке):
      ```bash
      docker run --rm hello-world     # «Hello from Docker!»
      ```
- [ ] Если API-ошибки вида «no route to host 192.168.65.7» — перезапустить Docker
      Desktop (taskkill процессов Docker Desktop/backend, запустить заново); движок
      поднимается за ~10–20 с.
- [ ] Образ песочницы:
      ```bash
      docker pull python:3.12-slim
      ```

## 5. Мок-шлюз (основной режим ручного теста)

- [ ] Отдельный терминал:
      ```bash
      .venv/Scripts/python -m platform_core.gateway.run_gateway --mock
      ```
      В выводе — сгенерированный мастер-ключ (`sk-jobradar-…`). **Скопируй его**.
- [ ] Health:
      ```bash
      curl http://127.0.0.1:4000/health/liveliness    # «I'm alive!»
      ```
- [ ] В **каждом** терминале, где будешь запускать CLI/TG/пробники:
      ```bash
      export JOBRAWARD_GATEWAY_KEY=<ключ из вывода шлюза>        # Git Bash
      set JOBRAWARD_GATEWAY_KEY=<ключ>                            # cmd
      $env:JOBRAWARD_GATEWAY_KEY="<ключ>"                         # PowerShell
      ```
      Без ключа шлюз отвечает 401 — это ожидаемо (контракт v1.1).

<details><summary>Живой провайдер (опционально, для содержательных диалогов)</summary>

```bash
export OPENAI_API_KEY=sk-...            # любой OpenAI-совместимый; OPENAI_API_BASE — свой base URL
.venv/Scripts/python -m platform_core.gateway.run_gateway   # порт 4000, тот же ключ шлюза
```
Расход пишется в леджер; бюджет шлюза $10/мес (litellm.config.yaml).

</details>

## 6. Стенды и внешние сервисы (по потребности сценариев)

- [ ] **CalDAV-стенд** (сценарии личного календаря):
      ```bash
      .venv/Scripts/python -m platform_core.caldav.radicale_stand
      # URL: http://127.0.0.1:5377/jobradar/personal/  логин jobradar / пароль secret
      ```
      И в терминале агента: `export CALDAV_URL=http://127.0.0.1:5377/jobradar/personal/`
      `export CALDAV_USER=jobradar`, `export CALDAV_PASSWORD=secret`.
- [ ] **Пробники MCP** (каждый — без агента, быстрый индикатор):
      ```bash
      .venv/Scripts/python -m platform_core.mcp_probe --server extcal --tool extcal_get_deadlines --args '{"days": 400}'
      .venv/Scripts/python -m platform_core.mcp_probe --server cal --tool cal_list_events
      .venv/Scripts/python -m platform_core.mcp_probe --server gh --tool gh_get_profile --args '{"username": "octocat"}'
      ```
      Ожидание: JSON с событиями/делами/профилем; `cal` — только при поднятом стенде
      и заданных CALDAV_*; `gh` без `GITHUB_TOKEN` — лимит 60 запросов/час.
      В PowerShell аргумент-JSON бери в одинарные кавычки.
- [ ] (Опционально) `export TAVILY_API_KEY=...` — для веб-поиска, `export GITHUB_TOKEN=...`
      — для gh-mcp без лимита, `export JOBRAWARD_TG_BOT_TOKEN=...` (+ `JOBRAWARD_TG_OWNER_ID`)
      — для Telegram-сценариев.
- [ ] Workspace агента по умолчанию: `data/workspace/` (создастся сам); туда же смотри
      файлы, которые создаст агент.

## 7. Дымовые автотесты перед ручной сессией

- [ ] Быстрый набор (юнит + guard, ~10 с):
      ```bash
      .venv/Scripts/python -m pytest -q -m "not e2e"
      ```
- [ ] Полный (включая e2e сквозь реальный LiteLLM-прокси и docker-интеграцию, ~60 с):
      ```bash
      .venv/Scripts/python -m pytest -q
      ```
      Ожидание: все passed; **допустимые skip** — 6 «bash-specific» (shell-тесты Р1
      на Windows) и 3 docker-интеграционных, если Docker не поднят. Любой другой
      skip/failed — разберись до ручной сессии.
- [ ] Ядро на stdlib (проверка Р1, не требует зависимостей):
      ```bash
      python -m unittest discover -s tests/agent_core -t . -v 2>&1 | tail -3
      ```
- [ ] Демо ядра на мок-шлюзе уровня тестов Р1 (без запущенного прокси):
      ```bash
      python examples/demo_month1.py
      ```

## 8. Чек-пойнт готовности

| # | Компонент | Проверка | ✓ |
|---|---|---|---|
| 1 | venv | `pip install -e ".[dev]"` без ошибок | ☐ |
| 2 | импорты | `imports ok` | ☐ |
| 3 | pwsh 7+ | `pwsh --version` | ☐ |
| 4 | Docker | `docker run --rm hello-world` (если нужен H4) | ☐ |
| 5 | образ песочницы | `docker pull python:3.12-slim` | ☐ |
| 6 | мок-шлюз | health + ключ сохранён | ☐ |
| 7 | env в терминале агента | `JOBRAWARD_GATEWAY_KEY` задан | ☐ |
| 8 | MCP extcal | probe вернул JSON | ☐ |
| 9 | MCP cal | probe вернул JSON (стенд поднят) | ☐ |
| 10 | автотесты | полный прогон зелёный | ☐ |

Всё отмечено → переходи к [чеклисту ручного тестирования](02-manual-testing-checklist.md).
