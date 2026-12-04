"""extcal-mcp (B4): внешний календарь только на чтение.

Run: python mcp/extcal_mcp.py [--dir DIR]   (stdio JSON-RPC 2.0)
Реестр источников: <dir>/sources.yaml (url: | path:), кэш: <dir>/<name>.ics.
Tools:
  extcal_refresh({source?})          — подтянуть фиды в кэш (отказ одного не роняет)
  extcal_get_schedule({source?, days?}) — события в окне из кэша
  extcal_get_deadlines({days?})      — ближайшие дедлайны (маркер в тексте помечен)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_core.mcp_server import MCPServerBase, serve_stdio  # noqa: E402
import extcal_core  # noqa: E402  (каталог mcp/ — соседний файл, НЕ pip-пакет «mcp» SDK)


class ExtcalServer(MCPServerBase):
    name = "extcal-mcp"
    version = "0.1.0"

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir

    def list_tools(self):
        return [
            {
                "name": "extcal_refresh",
                "description": "Обновить кэш внешних календарей из YAML-реестра "
                               "(источник можно один). Возвращает статус по каждому.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"source": {"type": "string"}},
                },
            },
            {
                "name": "extcal_get_schedule",
                "description": "События внешних календарей в ближайшем окне (дни): "
                               "дни карьеры, окна наборов, олимпиады.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string"},
                        "days": {"type": "number", "default": 14},
                    },
                },
            },
            {
                "name": "extcal_get_deadlines",
                "description": "Ближайшие дедлайны (окно наборов, закрытие заявок), "
                               "сортировка по времени, days_left в каждом.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"days": {"type": "number", "default": 30}},
                },
            },
        ]

    def call_tool(self, name, arguments):
        args = arguments or {}
        try:
            if name == "extcal_refresh":
                source = args.get("source")
                sources = extcal_core.load_registry(self.base_dir)
                if source:
                    sources = [s for s in sources if s.get("name") == source]
                return extcal_core.to_json(extcal_core.refresh(self.base_dir, sources)), False
            if name == "extcal_get_schedule":
                return extcal_core.to_json(extcal_core.schedule(
                    self.base_dir, source=args.get("source"),
                    days=float(args.get("days", 14)))), False
            if name == "extcal_get_deadlines":
                return extcal_core.to_json(extcal_core.deadlines(
                    self.base_dir, days=float(args.get("days", 30)))), False
            return f"unknown tool: {name}", True
        except Exception as exc:  # noqa: BLE001 — ошибки отдаём как isError
            return f"{type(exc).__name__}: {exc}", True


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="extcal-mcp (B4)")
    parser.add_argument("--dir", default=str(extcal_core.DEFAULT_DIR))
    args = parser.parse_args(argv)
    serve_stdio(ExtcalServer(Path(args.dir)))


if __name__ == "__main__":
    main()
