"""cal-mcp (B3): личный календарь по CalDAV — чтение и gated-запись.

Run: python mcp/cal_mcp.py [--url CAL_URL --user U --password P]  (stdio JSON-RPC 2.0)
Конфиг: args > env (CALDAV_URL, CALDAV_USER, CALDAV_PASSWORD). Яндекс: app-password
(PRD F7.4); тестовый стенд — Radicale (см. tests/test_cal_mcp.py).

Tools:
  cal_list_events({days=7, from_iso?})               — дела на неделю из календаря
  cal_create_event({summary, start_iso, end_iso?, description?, confirmed=false})
      — gating: без confirmed=true отдаёт NEEDS_CONFIRMATION (F7.1: запись после
        подтверждения пользователя; подтверждение агент запрашивает в TG/CLI).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_core.mcp_server import MCPServerBase, serve_stdio  # noqa: E402
from platform_core.caldav.client import CalDAVClient, CalDAVError  # noqa: E402

NEEDS_CONFIRMATION = "NEEDS_CONFIRMATION"


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class CalServer(MCPServerBase):
    name = "cal-mcp"
    version = "0.1.0"

    def __init__(self, url: str, username: str = "", password: str = "") -> None:
        self.url = url
        self.username = username
        self.password = password

    def _client(self) -> CalDAVClient:
        return CalDAVClient.connect(self.url, self.username, self.password)

    def list_tools(self):
        return [
            {
                "name": "cal_list_events",
                "description": "Личные дела в ближайшем окне (дни) из календаря по CalDAV.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "days": {"type": "number", "default": 7},
                        "from_iso": {"type": "string", "description": "начало окна (ISO, по умолчанию сейчас)"},
                    },
                },
            },
            {
                "name": "cal_create_event",
                "description": "Создать личное событие. ЗАПИСЬ ВО ВНЕШНИЙ МИР: сначала "
                               "покажи пользователю черновик и запроси подтверждение; "
                               "только при confirmed=true событие будет записано.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "summary": {"type": "string"},
                        "start_iso": {"type": "string"},
                        "end_iso": {"type": "string"},
                        "description": {"type": "string"},
                        "confirmed": {"type": "boolean", "default": False},
                    },
                    "required": ["summary", "start_iso"],
                },
            },
        ]

    def call_tool(self, name, arguments):
        args = arguments or {}
        try:
            if name == "cal_list_events":
                days = float(args.get("days", 7))
                start = parse_iso(args["from_iso"]) if args.get("from_iso") else datetime.now()
                client = self._client()
                events = client.query_events(self.url, start, start + timedelta(days=days))
                payload = {
                    "count": len(events),
                    "events": [
                        {**e.as_dict(), "href": e.href}
                        for e in events
                    ],
                }
                return json.dumps(payload, ensure_ascii=False), False

            if name == "cal_create_event":
                summary = str(args.get("summary", "")).strip()
                if not summary:
                    return "нужно summary", True
                start = parse_iso(args["start_iso"])
                end = parse_iso(args["end_iso"]) if args.get("end_iso") else None
                if end is not None and end <= start:
                    return "end_iso раньше start_iso", True
                if not bool(args.get("confirmed", False)):
                    # gated by design (PRD F7.1/F5-стиль): запись только по подтверждению
                    return (f"{NEEDS_CONFIRMATION}: «{summary}» "
                            f"{start.isoformat()}–{end.isoformat() if end else '?'} — "
                            "покажи пользователю и запроси подтверждение, затем вызови с confirmed=true"), False
                client = self._client()
                uid = uuid.uuid4().hex
                from platform_core.ics import build_ics
                ics = build_ics(uid, summary, start, end, str(args.get("description", "")))
                href = client.put_event(self.url, uid, ics)
                return json.dumps({"created": True, "uid": uid, "href": href},
                                  ensure_ascii=False), False

            return f"unknown tool: {name}", True
        except CalDAVError as exc:
            return f"CalDAVError: {exc}", True
        except Exception as exc:  # noqa: BLE001
            return f"{type(exc).__name__}: {exc}", True


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="cal-mcp (B3)")
    parser.add_argument("--url", default=os.environ.get("CALDAV_URL", ""))
    parser.add_argument("--user", default=os.environ.get("CALDAV_USER", ""))
    parser.add_argument("--password", default=os.environ.get("CALDAV_PASSWORD", ""))
    args = parser.parse_args(argv)
    if not args.url:
        print("не задан CALDAV_URL/--url — календарь не сконфигурирован", file=sys.stderr)
        raise SystemExit(2)
    serve_stdio(CalServer(args.url, args.user, args.password))


if __name__ == "__main__":
    main()
