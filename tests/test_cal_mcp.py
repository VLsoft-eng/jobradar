"""B3: cal-mcp против живого Radicale-стенда (CalDAV-протокол на httpx, self-written).

Стенд: radicale (pip, тестовая инфраструктура) с htpasswd plain — как Яндекс
с app-password. Протокол проверяется реальным C4-клиентом (subprocess cal_mcp.py).
"""

from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent_core.mcp_client import MCPStdioClient
from platform_core.caldav.client import CalDAVClient, CalDAVError
from platform_core.caldav.radicale_stand import RadicaleStand
from platform_core.ics import build_ics

REPO = Path(__file__).resolve().parents[1]
CAL_MCP = REPO / "mcp" / "cal_mcp.py"

USER, PASSWORD = "jobradar", "secret"


class ClientTest(unittest.TestCase):
    """CalDAV-клиент напрямую против стенда: create → put → query round-trip."""

    def setUp(self):
        self.stand = RadicaleStand()
        self.client = CalDAVClient.connect(self.stand.calendar_url, USER, PASSWORD)
        self.assertEqual(self.client.create_calendar(self.stand.calendar_url, "Personal"), 201)
        # повторное создание — не ошибка (405/409 = уже есть)
        self.assertIn(self.client.create_calendar(self.stand.calendar_url, "Personal"), (405, 409))

    def tearDown(self):
        self.stand.stop()

    def test_put_and_query_round_trip(self):
        start = datetime.now(timezone.utc) + timedelta(days=2)
        end = start + timedelta(hours=1)
        ics = build_ics("test-uid-1", "Собес в Яндексе", start, end, "бриф в описании")
        self.client.put_event(self.stand.calendar_url, "test-uid-1", ics)

        events = self.client.query_events(self.stand.calendar_url,
                                          datetime.now(timezone.utc) - timedelta(days=1),
                                          datetime.now(timezone.utc) + timedelta(days=7))
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event.summary, "Собес в Яндексе")
        self.assertEqual(event.description, "бриф в описании")
        self.assertEqual(int(event.start_ts), int(start.timestamp()))  # ICS — целые секунды
        self.assertTrue(event.href.endswith("test-uid-1.ics"))

    def test_query_window_excludes_out_of_range(self):
        far = build_ics("far", "далёкое окно", datetime.now(timezone.utc) + timedelta(days=40))
        self.client.put_event(self.stand.calendar_url, "far", far)
        events = self.client.query_events(self.stand.calendar_url,
                                          datetime.now(timezone.utc),
                                          datetime.now(timezone.utc) + timedelta(days=7))
        self.assertEqual(events, [])

    def test_wrong_credentials_raise(self):
        bad = CalDAVClient.connect(f"http://127.0.0.1:{self.stand.port}/jobradar/personal/",
                                   USER, "wrong")
        with self.assertRaises(CalDAVError):
            bad.query_events(f"http://127.0.0.1:{self.stand.port}/jobradar/personal/",
                             datetime.now(timezone.utc), datetime.now(timezone.utc) + timedelta(days=1))


class ProtocolTest(unittest.TestCase):
    """DoD: агент показывает дела на неделю и создаёт событие — через C4-клиент."""

    def setUp(self):
        self.stand = RadicaleStand()
        self.client = MCPStdioClient([
            sys.executable, str(CAL_MCP),
            "--url", self.stand.calendar_url,
            "--user", USER, "--password", PASSWORD,
        ])
        self.client.initialize()
        # календарь создаём клиентом (stand без календаря; cal-mcp пишет PUT-ом)
        CalDAVClient.connect(self.stand.calendar_url, USER, PASSWORD
                             ).create_calendar(self.stand.calendar_url, "Personal")

    def tearDown(self):
        self.client.close()
        self.stand.stop()

    def _call(self, name, args=None):
        return json.loads(self.client.call_tool(name, args or {}))

    def test_week_view_empty_then_create_then_visible(self):
        week = self._call("cal_list_events", {"days": 7})
        self.assertEqual(week["count"], 0)

        start = datetime.now(timezone.utc) + timedelta(days=3)
        gated = self.client.call_tool("cal_create_event", {
            "summary": "Тестовое задание: слот работы", "start_iso": start.isoformat(),
        })
        self.assertIn("NEEDS_CONFIRMATION", gated)  # gated by design: запись требует подтверждения

        created = self._call("cal_create_event", {
            "summary": "Тестовое задание: слот работы", "start_iso": start.isoformat(),
            "confirmed": True,
        })
        self.assertTrue(created["created"])

        week = self._call("cal_list_events", {"days": 7})
        self.assertEqual(week["count"], 1)
        self.assertIn("Тестовое задание", week["events"][0]["summary"])
        # событие реально в хранилище сервера (стенд) — «видимое на телефоне» в реале
        href = week["events"][0]["href"]
        self.assertIn(".ics", href)


if __name__ == "__main__":
    unittest.main()
