"""B4: extcal-core — YAML-реестр ICS-источников, самописный ICS-парсер, кэш.

Логика без транспорта: сервер mcp/extcal_mcp.py оборачивает её в MCP-тулы
(extcal_refresh / extcal_get_schedule / extcal_get_deadlines).
"""

from __future__ import annotations

import calendar
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.request import urlopen

import yaml

DEFAULT_DIR = Path(__file__).resolve().parents[1] / "data" / "extcal"
REFRESH_TIMEOUT_S = 15

_KEYWORDS = re.compile(r"(дедлайн|deadline|закрывается|окно набора|last day|closes)", re.IGNORECASE)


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


# -- ICS-парсер (самописный, минимум для внешних фидов) ----------------------

_DT_UTC = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z$")
_DT_FLOAT = re.compile(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})$")
_DT_DATE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")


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
    if match:  # UTC → unix напрямую (timegm), локальное время получит localtime при выводе
        y, mo, d, h, mi, s = map(int, match.groups())
        return float(calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0)))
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
                    pass  # событие с непарсable датой не роняет фид
            current = None
            continue
        if current is None or ":" not in stripped:
            continue
        head, _, value = stripped.partition(":")
        name = head.split(";")[0].upper()
        if name in {"UID", "SUMMARY", "DTSTART", "DTEND", "DESCRIPTION"}:
            current[name] = (value.replace("\\n", " ").replace("\\,", ",").strip())
    return sorted(events, key=lambda e: e.start_ts)


# -- реестр + кэш ------------------------------------------------------------


def registry_path(base_dir: Path) -> Path:
    return base_dir / "sources.yaml"


def load_registry(base_dir: Path) -> list[dict[str, Any]]:
    path = registry_path(base_dir)
    if not path.is_file():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return list(data.get("sources") or [])


def refresh(base_dir: Path, sources: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Тянет каждый источник в кэш <dir>/<name>.ics; отказ одного не роняет остальные."""
    base_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    for source in sources if sources is not None else load_registry(base_dir):
        name = str(source.get("name") or "").strip()
        if not name:
            continue
        try:
            text = _fetch_source(source)
            (base_dir / f"{name}.ics").write_text(text, encoding="utf-8")
            results.append({"source": name, "ok": True, "events": len(parse_ics(text))})
        except Exception as exc:  # noqa: BLE001 — отказ источника не роняет refresh (PRD §6)
            results.append({"source": name, "ok": False, "error": str(exc)[:200]})
    return {"refreshed": results}


def _fetch_source(source: dict[str, Any]) -> str:
    url = source.get("url")
    if url:
        with urlopen(str(url), timeout=REFRESH_TIMEOUT_S) as resp:
            return resp.read().decode("utf-8", errors="replace")
    path = source.get("path")
    if path:
        return Path(str(path)).read_text(encoding="utf-8")
    raise ValueError("источник без url/path")


def load_cached_events(base_dir: Path, source: str | None = None) -> list[tuple[str, Event]]:
    """Все события из кэша (или одного источника), отсортированные по времени."""
    pairs: list[tuple[str, Event]] = []
    pattern = f"{source}.ics" if source else "*.ics"
    for file in sorted(base_dir.glob(pattern)):
        for event in parse_ics(file.read_text(encoding="utf-8", errors="replace")):
            pairs.append((file.stem, event))
    pairs.sort(key=lambda pair: pair[1].start_ts)
    return pairs


def schedule(base_dir: Path, *, source: str | None = None, days: float = 14,
             now: float | None = None) -> dict[str, Any]:
    moment = now if now is not None else time.time()
    horizon = moment + days * 86400
    out = []
    for source_name, event in load_cached_events(base_dir, source):
        if moment <= event.start_ts <= horizon:
            item = event.as_dict(now=moment)
            item["source"] = source_name
            out.append(item)
    return {"count": len(out), "events": out[:20]}


def deadlines(base_dir: Path, *, days: float = 30, now: float | None = None) -> dict[str, Any]:
    """Ближайшие дедлайны: события в окне, сначала те, где маркер дедлайна в тексте."""
    moment = now if now is not None else time.time()
    horizon = moment + days * 86400
    marked, other = [], []
    for source_name, event in load_cached_events(base_dir):
        if not (moment <= event.start_ts <= horizon):
            continue
        item = event.as_dict(now=moment)
        item["source"] = source_name
        item["is_deadline"] = bool(_KEYWORDS.search(event.summary + " " + event.description))
        (marked if item["is_deadline"] else other).append(item)
    out = marked + other
    return {"count": len(out), "deadlines": out[:20]}


def to_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)
