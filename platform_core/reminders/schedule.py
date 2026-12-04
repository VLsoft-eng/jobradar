"""Разбор времени напоминаний и мини-cron — самописные (ТЗ: без готовых решений).

Поддержка осознанно минимальная и тестами закрытая:
- `parse_when`: «через N минут/часов/дней», «HH:MM», ISO «YYYY-MM-DD[ T]HH:MM»;
- `next_run`: «каждое утро в H:MM», «каждый день в H:MM», «ежедневно в H:MM»,
  «каждые N минут/часов», 5-полевой cron (числа, `*`, `*/N` в минутах/часах;
  dom/month/dow — `*` или число).
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta

_RU_REL = re.compile(
    r"через\s+(?P<n>\d+)\s*(?P<unit>минут\w*|мин|час\w*|дн\w*|день)", re.IGNORECASE
)
_UNITS = {
    "мин": "minutes", "минут": "minutes", "минуту": "minutes", "минуты": "minutes",
    "час": "hours", "часа": "hours", "часов": "hours",
    "день": "days", "дня": "days", "дней": "days", "дн": "days",
}
_DAILY = re.compile(
    r"(?:кажд\w*\s+(?:утро|день)|ежедневно)\s+в\s+(?P<h>\d{1,2}):(?P<m>\d{2})", re.IGNORECASE
)
_EVERY_N = re.compile(r"каждые\s+(?P<n>\d+)\s*(?P<unit>минут\w*|час\w*)", re.IGNORECASE)
_TIME_HHMM = re.compile(r"^(?P<h>\d{1,2}):(?P<m>\d{2})$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}[ Tt]\d{2}:\d{2}")


def parse_when(value: str | datetime, *, now: float | None = None) -> float:
    """Строка/дата → unix-ts одного срабатывания."""
    if isinstance(value, datetime):
        return value.timestamp()
    moment = now if now is not None else time.time()
    text = value.strip().lower()

    match = _RU_REL.search(text)
    if match:
        unit = _UNITS[match.group("unit")[:4].rstrip("ыу")]
        return moment + int(match.group("n")) * timedelta(**{unit: 1}).total_seconds()

    match = _TIME_HHMM.match(text)
    if match:
        candidate = datetime.fromtimestamp(moment).replace(
            hour=int(match.group("h")), minute=int(match.group("m")), second=0, microsecond=0
        )
        ts = candidate.timestamp()
        if ts <= moment:
            ts += 86400  # время сегодня прошло → завтра
        return ts

    if _ISO.match(text):
        parsed = datetime.fromisoformat(text.replace("T", " "))
        return parsed.timestamp()

    raise ValueError(f"не понимаю время напоминания: {value!r} (формат: «через 2 минуты», «09:30», ISO)")


def _cron_fields(expr: str) -> tuple[str, str, str, str, str]:
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError(f"cron должен быть 5-полевым: {expr!r}")
    return tuple(parts)  # type: ignore[return-value]


def canonical_cron(expr: str) -> str:
    """Человеческие фразы → 5-полевой cron."""
    text = expr.strip().lower()
    match = _DAILY.search(text)
    if match:
        return f"{match.group('m')} {match.group('h')} * * *"
    match = _EVERY_N.search(text)
    if match:
        n = int(match.group("n"))
        if match.group("unit").startswith("мин"):
            return f"*/{n} * * * *"
        return f"0 */{n} * * *"
    if len(text.split()) == 5:
        return text
    raise ValueError(f"не понимаю расписание: {expr!r} (примеры: «каждое утро в 9:00», «каждые 15 минут», cron)")


def _field_matches(field: str, value: int) -> bool:
    if field == "*":
        return True
    if field.startswith("*/"):
        step = int(field[2:])
        return value % step == 0
    return int(field) == value


def next_run(expr: str, after: float) -> float:
    """Следующее срабатывание cron-выражения строго после `after` (unix-ts)."""
    fields = _cron_fields(canonical_cron(expr))
    candidate = datetime.fromtimestamp(after) + timedelta(minutes=1)
    candidate = candidate.replace(second=0, microsecond=0)
    limit = candidate + timedelta(days=400)
    while candidate < limit:
        minute, hour, dom, month, dow = fields
        if (_field_matches(minute, candidate.minute) and _field_matches(hour, candidate.hour)
                and _field_matches(dom, candidate.day) and _field_matches(month, candidate.month)
                and _field_matches(dow, candidate.isoweekday() % 7)):
            return candidate.timestamp()
        candidate += timedelta(minutes=1)
    raise ValueError(f"cron {expr!r}: не нашлось срабатывание за 400 дней")
