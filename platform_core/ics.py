"""ICS: канонический самописный парсер и builder (общий для extcal B4 и cal B3).

Форматы DTSTART/DTEND: UTC (…Z), floating (локальные), all-day (VALUE=DATE).
Разэкранирование \\, \\n; unfold строк с продолжением.
"""

from __future__ import annotations

import calendar as _calendar
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

_DT_UTC = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z$")
_DT_FLOAT = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})$")
_DT_DATE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")


@dataclass(frozen=True)
class Event:
    uid: str
    summary: str
    start_ts: float
    end_ts: float | None = None
    description: str = ""

    def as_dict(self, now: float | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "uid": self.uid,
            "summary": self.summary,
            "start": time.strftime("%Y-%m-%d %H:%M", time.localtime(self.start_ts)),
            "start_ts": self.start_ts,
        }
        if now is not None:
            out["days_left"] = max(0, int((self.start_ts - now) // 86400))
        if self.end_ts:
            out["end_ts"] = self.end_ts
        if self.description:
            out["description"] = self.description
        return out


def _unfold(text: str) -> list[str]:
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    for line in lines:
        if line.startswith((" ", "\t")) and out:
            out[-1] += line[1:]
        else:
            out.append(line)
    return out


def _parse_dt(value: str) -> float:
    value = value.strip()
    match = _DT_UTC.match(value)
    if match:  # UTC → unix напрямую (timegm); вывод — localtime
        y, mo, d, h, mi, s = map(int, match.groups())
        return float(_calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0)))
    match = _DT_FLOAT.match(value)
    if match:
        y, mo, d, h, mi, s = map(int, match.groups())
        return time.mktime((y, mo, d, h, mi, s, 0, 0, -1))
    match = _DT_DATE.match(value)
    if match:
        y, mo, d = map(int, match.groups())
        return time.mktime((y, mo, d, 0, 0, 0, 0, 0, -1))
    raise ValueError(f"неизвестный формат DTSTART/DTEND: {value!r}")


def parse_ics(text: str) -> list[Event]:
    """Минимальный парсер: VEVENT с UID/SUMMARY/DTSTART/DTEND/DESCRIPTION."""
    events: list[Event] = []
    current: dict[str, str] | None = None
    for line in _unfold(text):
        stripped = line.strip()
        if stripped == "BEGIN:VEVENT":
            current = {}
            continue
        if stripped == "END:VEVENT":
            if current and "DTSTART" in current:
                try:
                    events.append(Event(
                        uid=current.get("UID", ""),
                        summary=current.get("SUMMARY", "(без названия)"),
                        start_ts=_parse_dt(current["DTSTART"]),
                        end_ts=_parse_dt(current["DTEND"]) if "DTEND" in current else None,
                        description=current.get("DESCRIPTION", ""),
                    ))
                except ValueError:
                    pass  # событие с нечитаемой датой не роняет фид
            current = None
            continue
        if current is None or ":" not in stripped:
            continue
        head, _, value = stripped.partition(":")
        name = head.split(";")[0].upper()
        if name in {"UID", "SUMMARY", "DTSTART", "DTEND", "DESCRIPTION"}:
            current[name] = (value.replace("\\n", " ").replace("\\,", ",").strip())
    return sorted(events, key=lambda e: e.start_ts)


def _esc(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\\;")
                .replace(",", "\\,").replace("\n", "\\n"))


def build_ics(uid: str, summary: str, start: datetime, end: datetime | None = None,
              description: str = "") -> str:
    """VCALENDAR/VEVENT текст для PUT (время — UTC)."""

    def fmt(dt: datetime) -> str:
        return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//JobRadar//cal-mcp//RU",
        "BEGIN:VEVENT",
        f"UID:{_esc(uid)}",
        f"DTSTAMP:{fmt(datetime.now(timezone.utc))}",
        f"SUMMARY:{_esc(summary)}",
        f"DTSTART:{fmt(start)}",
    ]
    if end is not None:
        lines.append(f"DTEND:{fmt(end)}")
    if description:
        lines.append(f"DESCRIPTION:{_esc(description)}")
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"
