# Чеклист ручного тестирования — JobRadar, месяц 1

Выполняй после [подготовки](01-preparation-checklist.md). Формат пункта: шаги →
**ожидаемый результат**. Проходи секции по порядку (они нарастают по интеграции).
Результат каждого пункта фиксируй в протоколе в конце файла: PASS / FAIL + комментарий.
macOS: те же секции в виде единого пошагового маршрута — [03-macos-step-by-step.md](03-macos-step-by-step.md).

Обозначения режимов: `[любой]` — работает в любом, `[мок]` — нужен мок-шлюз,
`[agent]` — нужен `--runner agent`, `[docker]` — нужен Docker, `[TG]` — нужен Telegram-токен.

---

## A. Шлюз (H1) `[мок]`

- [ ] **A1. Health.** `curl http://127.0.0.1:4000/health/liveliness` → `I'm alive!`
- [ ] **A2. Маршруты.** `curl -H "Authorization: Bearer $JOBRAWARD_GATEWAY_KEY" http://127.0.0.1:4000/v1/models`
      → JSON со `jobradar-cheap`, `jobradar-smart`, `jobradar-embed`, `jobradar-mock`.
- [ ] **A3. Авторизация обязательна (контракт v1.1).** Тот же запрос **без** заголовка
      → `401`/ошибка авторизации.
- [ ] **A4. Семантика мока v1.3 (цикл завершается).** POST `/v1/chat/completions` с
      `tools` и последним сообщением `role:"tool"` → `finish_reason:"stop"`,
      content `mock-ok: результат тула получен`. Без `tools` → content = текст
      последнего user-сообщения.

## B. CLI, режим заглушки `[любой]`

Запуск: `python -m platform_core.interfaces.cli` (env ключа шлюза не нужен).

- [ ] **B1. Баннер.** Первые строки: `JobRadar CLI · сессия …` и
      `режим: echo — заглушка AgentRunner…`.
- [ ] **B2. Эхо-ход.** Ввод `проверка связи` → `эхо: проверка связи`.
- [ ] **B3. /history.** Показывает `[user] проверка связи` и `[assistant] эхо: …`.
- [ ] **B4. /tasks.** `очередь пуста` (или список с колонками статус/канал).
- [ ] **B5. /exit.** Выход без ошибок/трассировок в терминале.

## C. CLI, агентный режим на мок-шлюзе `[мок][agent]`

Запуск (ключ шлюза в env!):

```bash
python -m platform_core.interfaces.cli --runner agent --mcp extcal --no-web
```

- [ ] **C1. Баннер сборки.** Три строки: `агент: цикл C1, модель tier=smart, исполнитель shell: local`;
      `тулы (N): echo, edit_file, … set_reminder, shell, write_file`;
      `скиллы: external-calendar, github, personal-calendar, reminders, web-search`;
      строка `MCP: extcal (3 тулов): ok`.
- [ ] **C2. Баннер шлюза.** До баннера CLI: `шлюз: МОК-режим — ответы детерминированные…`.
- [ ] **C3. Ход агента (механика tool calling).** Ввод `прочитай note.txt и скажи, что там` →
      строки `[тул] echo({...})`, `[тул] echo → ok: …`, затем финал
      `mock-ok: результат тула получен`. (Мок проверяет механику, не смыслы — так и задумано,
      контракт gateway v1.3.)
- [ ] **C4. /tools.** Строка со списком из 8–10 тулов (включая `set_reminder`, `load_skill`,
      `extcal_*` при подключённом MCP).
- [ ] **C5. /history.** Записи `user`, `assistant` (tool_calls в мета), `tool`, финальный
      `assistant` — полный транскрипт хода.
- [ ] **C6. /tasks.** Пустая очередь или задачи с указанием канала (`→ local`).

## D. Файловые инструменты (C2) `[мок][agent]`

На моке модель зовёт только `echo` — содержательные сценарии файлов проверяй с живым
провайдером; механику тулов без модели — прямой проверкой (D4) или сценарием D1–D3 на живой модели.

- [ ] **[живой провайдер] D1. Создание файла.** «Создай файл todo.txt со строками 1, 2, 3» →
      в выводе `[тул] write_file`; `data/workspace/todo.txt` существует с нужным содержимым.
- [ ] **[живой провайдер] D2. Чтение и ответ по содержимому.** «Что в todo.txt?» → ответ
      перечисляет 1, 2, 3; в транскрипте `[тул] read_file`.
- [ ] **[живой провайдер] D3. Редактирование.** «Замени в todo.txt "2" на "два"» →
      `[тул] edit_file`; в файле — `два`.
- [ ] **D4. Jail (прямая проверка, без модели).**
      ```bash
      python -c "from agent_core.tools.fs import FileSystemTools; fs=FileSystemTools('data/workspace'); print(fs.read('C:/Windows/win.ini'))"
      ```
      → `Error: … escapes workspace root` (выход за jail перехвачен).

## E. Shell и песочница (C3 × H4)

- [ ] **[docker] E1. Прямая проверка контейнера.**
      ```bash
      python -c "from platform_core.executors.docker_executor import DockerCommandExecutor as E; r=E('data/workspace').execute('uname -s && echo $HOSTNAME'); print(r.backend, r.exit_code, r.stdout.strip())"
      ```
      → `docker 0 Linux …` (команда исполнилась в Linux-контейнере на Windows-хосте).
- [ ] **[docker] E2. Jail cwd и таймаут.**
      ```bash
      python -c "from platform_core.executors.docker_executor import DockerCommandExecutor as E; e=E('data/workspace'); r=e.execute('pwd', cwd='subdir'); print(r.stdout.strip()); t=e.execute('sleep 30', timeout_s=3); print(t.exit_code, t.timed_out)"
      ```
      → `/workspace/subdir`; затем `-1 True` (жёсткий таймаут ~3 с, контейнер убит).
- [ ] **[docker] E3. Сеть изолирована.** `e.execute('curl -m 3 https://example.com')`
      → ошибка сети/не найден curl — наружу песочница не ходит (`network=none`).
- [ ] **[agent+живой провайдер] E4. Gating опасных команд.** «Выполни rm -rf tmp/test» →
      в выводе `BLOCKED: команда выглядит опасной (rm -rf)`; файл не удалён.
- [ ] **[agent+живой провайдер] E5. Подтверждение в CLI.** Повтори команду → в CLI
      `[подтверждение] … Разрешить? [y/N]`; ответ `y` — команда выполняется (создай заранее
      tmp/test), ответ `n` — BLOCKED.
- [ ] **[agent+docker] E6. Переключение бэкенда конфигом.** Перезапусти CLI с
      `--executor docker`; баннер: `исполнитель shell: docker`; «выполни uname» → Linux.
      Мок вызовет `echo`, но бэкенд виден по баннеру и `[тул] shell → ok: … backend=docker`
      при живой модели.

## F. Напоминания (B2)

- [ ] **F1. Прямая постановка (механика, без модели).** В отдельном терминале:
      ```bash
      python -c "from platform_core.interfaces.task_queue import TaskQueue; from platform_core.reminders.reminders import execute; q=TaskQueue('data/jobradar.sqlite3'); print(execute(q, {'text':'ручная проверка B2','when':'через 2 минуты'}))"
      ```
      → `напомню «ручная проверка B2» — DD.MM HH:MM` (время ≈ +2 мин).
- [ ] **F2. Доставка в CLI.** Открытый CLI (любой режим) **в момент срабатывания**
      печатает `[НАПОМИНАНИЕ] ручная проверка B2` и возвращается к prompt.
- [ ] **F3. /tasks.** Задача теперь `[done] reminder → local …`.
- [ ] **F4. Cron-повтор (механика).** Тем же snippet с `{'text':'крон','cron':'каждое утро в 9:00'}`
      → подтверждение с ближайшим временем 09:00 (завтра, если сегодня позже).
- [ ] **[живой провайдер] F5. Через агента.** «Напомни через минуту выпить воды» →
      `[тул] set_reminder` в транскрипте; через минуту — `[НАПОМИНАНИЕ]` в CLI.
      (На моке недоступно: мок выбирает только `echo`.)

## G. MCP: внешний календарь (B4) `[мок][agent]`

- [ ] **G1. Probe без агента** (см. подготовку §6): `extcal_get_deadlines` с `{"days": 400}`
      → JSON; записи с `is_deadline: true` первыми, есть `days_left`.
- [ ] **[живой провайдер] G2. Через агента.** «Какие дедлайны близко?» → в транскрипте
      `[тул] extcal_refresh` и `[тул] extcal_get_deadlines`; ответ называет дедлайн и
      источник (fixture `career.ics`: окно набора Т-Банка, день карьеры Яндекса, олимпиада).

## H. MCP: личный календарь (B3) `[мок][agent]` — нужен Radicale-стенд + CALDAV_*

- [ ] **H1. Probe.** `mcp_probe --server cal --tool cal_list_events` → `{"count": 0, …}`.
- [ ] **H2. Gating записи через агента** `[живой провайдер]`: «Создай событие "Проба" завтра в 10:00» →
      агент показывает черновик и **спрашивает подтверждение**; в транскрипте тул вернул
      `NEEDS_CONFIRMATION`; без твоего «да» события в календаре нет.
- [ ] **H3. Запись после подтверждения.** Ответь «да, создай» → `[тул] cal_create_event` с
      `confirmed=true` → `created: true`. Проверка независимым клиентом:
      ```bash
      curl -u jobradar:secret -X REPORT http://127.0.0.1:5377/jobradar/personal/ -H "Depth: 1" -H "Content-Type: application/xml" --data '<?xml version="1.0"?><C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><D:prop><C:calendar-data/></D:prop><C:filter><C:comp-filter name="VCALENDAR"><C:comp-filter name="VEVENT"/></C:comp-filter></C:filter></C:calendar-query>'
      ```
      → в XML виден `Проба`.
- [ ] **H4. Чтение через агента.** «Что у меня на неделе?» → `[тул] cal_list_events`, ответ
      упоминает «Проба».

## I. GitHub (B5) `[мок][agent]`

- [ ] **I1. Probe без токена.** `mcp_probe --server gh --tool gh_get_profile --args '{"username":"octocat"}'`
      → JSON профиля (лимит 60/ч — не спамить).
- [ ] **[живой провайдер] I2. Через агента.** «Расскажи про профиль octocat на GitHub» →
      `[тул] gh_get_profile`, ответ — логин/имя/репо из JSON.

## J. Telegram `[TG]` (H3, каналы доставки, общий контекст)

Запуск бота в отдельном терминале (ключ шлюза + токен в env):
`python -m platform_core.interfaces.tg_bot` (эхо) или `--runner agent --mcp none --no-web`.

- [ ] **J1. Живость.** Бот запущен, в чат с ботом приходит ответ на любое сообщение
      (эхо: `эхо: …`; агент на моке: `mock-ok…`).
- [ ] **J2. Канал доставки.** F1-snippet с `chat_id` твоего чата:
      `execute(q, {'text':'в телеграм','when':'через 1 минуту','chat_id':<твой chat_id>})`
      → через минуту сообщение приходит **в Telegram**, а НЕ в открытый CLI.
- [ ] **J3. Изоляция каналов.** Параллельно: напоминание без `chat_id` (F1) приходит
      в CLI и **не** дублируется в TG.
- [ ] **J4. Общий контекст.** Напиши боту «заметка из телеграма» → затем в CLI `/history` →
      запись `[user] заметка из телеграма` присутствует (одна сессия, F9.2).
- [ ] **J5. Ошибка не молчит.** Останови шлюз (Ctrl+C в его терминале) → сообщение боту →
      приходит `⚠ …` (или `ошибка:`), бот продолжает работать. Подними шлюз — всё восстанавливается.
- [ ] **J6. Длинный ответ.** `[живой провайдер]` попроси длинный текст (>4096 символов) →
      приходят несколько сообщений, все ≤4096, конкатенация = полный текст.
- [ ] **J7. Перезапуск переживается.** Поставь напоминание «через 3 минуты», перезапусти
      бота → напоминание всё равно приходит (очередь в SQLite).

## K. Наблюдаемость (H5)

- [ ] **K1. Леджер после секций C+.** `python -m platform_core.observability.dashboard` →
      `вызовы: N` > 0, блок `по тирам: smart …`, `по скиллам: agent …`.
- [ ] **K2. Трасса последнего прогона.** Там же ниже: `трасса … trace.start:agent.run`,
      события `tool:…` со статусами и длительностями, `trace.end` с `токены: …`.
- [ ] **K3. Файлы.** `data/trace.jsonl` — построчно JSON (каждая строка парсится);
      `data/ledger.sqlite3` существует.

## L. Границы и отказы

- [ ] **L1. Шлюз не поднят + agent-режим.** Запусти CLI `--runner agent` без шлюза →
      баннер `шлюз: НЕДОСТУПЕН (…) — вызовы модели упадут.` + подсказка `run_gateway --mock`.
- [ ] **L2. Ложный health Docker.** Знай: `docker info` может вернуть 0 даже при мёртвом
      движке; надёжная проверка — `docker run --rm hello-world` (см. подготовку §4).
- [ ] **L3. Priv-гигиена.** `git status` не показывает `.env`/`data/`; в коде/конфигах
      нет ключей (креды только в env, PRD §6).
- [ ] **L4. python3-заглушка.** `python3 --version` на этой машине — Store-заглушка;
      во всех командах чеклиста используется `python`. Убедись, что не перепутал.

---

## Протокол прогона

| Секция | Пункт | Режим | PASS/FAIL | Комментарий |
|---|---|---|---|---|
| A | A1–A4 | мок | | |
| B | B1–B5 | echo | | |
| C | C1–C6 | мок+agent | | |
| D | D1–D4 | файлы | | |
| E | E1–E6 | shell/sandbox | | |
| F | F1–F5 | reminders | | |
| G | G1–G2 | extcal | | |
| H | H1–H4 | cal | | |
| I | I1–I2 | gh | | |
| J | J1–J7 | telegram | | |
| K | K1–K3 | observability | | |
| L | L1–L4 | границы | | |

Критерий готовности месяца 1 к защите: все обязательные пункты PASS; FAIL-ы либо
починены и перепройдены, либо занесены в Issues с воспроизводимым шагом.
