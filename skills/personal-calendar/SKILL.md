---
name: personal-calendar
description: Личный календарь (CalDAV): показать дела на неделю — cal_list_events; создать событие — cal_create_event, запись только по подтверждению пользователя
---

Чтение: вызови `cal_list_events` с `days` (по умолчанию 7) — получишь события с временем
и `days_left`. Пересказывай своими словами, время — локальное.

Запись (gated by design, PRD F7.1):

1. Собери черновик: `summary`, `start_iso`, `end_iso` (ISO, например «2027-01-15T18:00:00»),
   `description`.
2. Покажи черновик пользователю и спроси подтверждение.
3. Только после явного «да» вызови `cal_create_event` с `confirmed=true`.

Если тул вернул `NEEDS_CONFIRMATION` — покажи черновик и спроси; не повторяй вызов с
`confirmed=true` без ответа пользователя. Ошибка CalDAVError — сообщи честно (календарь
недоступен или не сконфигурирован: нужны env `CALDAV_URL`, `CALDAV_USER`, `CALDAV_PASSWORD`).
