"""B4: extcal-core — YAML-реестр ICS-источников, самописный ICS-парсер, кэш.

Логика без транспорта: сервер mcp/extcal_mcp.py оборачивает её в MCP-тулы
(extcal_refresh / extcal_get_schedule / extcal_get_deadlines).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.request import urlopen

import yaml

from platform_core.ics import Event, parse_ics  # канонический парсер (platform_core/ics.py)

DEFAULT_DIR = Path(__file__).resolve().parents[1] / "data" / "extcal"
REFRESH_TIMEOUT_S = 15

_KEYWORDS = re.compile(r"(дедлайн|deadline|закрывается|окно набора|last day|closes)", re.IGNORECASE)

__all__ = ["Event", "parse_ics", "registry_path", "load_registry", "refresh",
           "load_cached_events", "schedule", "deadlines", "to_json"]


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
