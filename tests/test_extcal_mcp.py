"""B4: extcal — парсер ICS, окна/дедлайны, refresh-кэш и протокол через C4-клиент.

Протокол проверяется реальным MCPStdioClient (Р1, C4), поднимающим
mcp/extcal_mcp.py как subprocess — как в тестах gh-mcp (B5).
"""

from __future__ import annotations

import json
import shutil
import sys
import unittest
from pathlib import Path

from agent_core.mcp_client import MCPStdioClient

REPO = Path(__file__).resolve().parents[1]
EXTCAL_MCP = REPO / "mcp" / "extcal_mcp.py"
FIXTURE_ICS = REPO / "fixtures" / "extcal" / "career.ics"

sys.path.insert(0, str(REPO / "mcp"))  # каталог скриптов; pip-пакет «mcp» — это SDK
import extcal_core  # noqa: E402


class ParserTest(unittest.TestCase):
    def test_parse_fixture_sorted_and_fields(self):
        events = extcal_core.parse_ics(FIXTURE_ICS.read_text(encoding="utf-8"))
        self.assertEqual([e.summary for e in events], [
            "День карьеры Яндекса",
            "Олимпиада по программированию — регистрация",
            "Окно набора стажировок Т-Банка закрывается",
        ])
        self.assertTrue(all(e.uid for e in events))
        career = events[0]
        self.assertIsNotNone(career.end_ts)
        self.assertIn("экспресс-интервью", career.description)  # \, разэкранирован

    def test_all_day_and_floating_forms(self):
        text = (
            "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:1\nSUMMARY:date only\n"
            "DTSTART;VALUE=DATE:20270301\nEND:VEVENT\nBEGIN:VEVENT\nUID:2\n"
            "SUMMARY:floating\nDTSTART:20270302T120000\nEND:VEVENT\nEND:VCALENDAR\n"
        )
        events = extcal_core.parse_ics(text)
        self.assertEqual(len(events), 2)


class WindowsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = _tmpdir()
        self.addCleanup(_safe_cleanup, self._tmp)
        self.dir = Path(self._tmp.name)
        shutil.copy(FIXTURE_ICS, self.dir / "career.ics")

    def test_schedule_window(self):
        events = extcal_core.parse_ics(FIXTURE_ICS.read_text(encoding="utf-8"))
        career_start = events[0].start_ts
        now = career_start - 4 * 86400  # за 4 дня до дня карьеры — не зависит от таймзоны

        week = extcal_core.schedule(self.dir, days=14, now=now)
        self.assertEqual([e["summary"] for e in week["events"]], ["День карьеры Яндекса"])
        self.assertEqual(week["events"][0]["days_left"], 4)

        month = extcal_core.schedule(self.dir, days=30, now=now)
        self.assertEqual(month["count"], 2)  # + олимпиада 25.12

    def test_deadlines_marked_and_sorted(self):
        now = __import__("time").mktime((2026, 12, 5, 12, 0, 0, 0, 0, -1))
        result = extcal_core.deadlines(self.dir, days=60, now=now)
        summaries = [d["summary"] for d in result["deadlines"]]
        self.assertIn("Окно набора стажировок Т-Банка закрывается", summaries)
        marked = [d for d in result["deadlines"] if d["is_deadline"]]
        self.assertTrue(marked and marked[0]["summary"] == summaries[0])  # дедлайны первыми

    def test_refresh_one_source_fails_others_survive(self):
        (self.dir / "sources.yaml").write_text(
            "sources:\n"
            "  - name: career-days\n"
            f"    path: {FIXTURE_ICS.as_posix()}\n"
            "  - name: broken\n"
            "    url: http://127.0.0.1:1/feed.ics\n",
            encoding="utf-8",
        )
        report = extcal_core.refresh(self.dir)
        by_name = {r["source"]: r for r in report["refreshed"]}
        self.assertTrue(by_name["career-days"]["ok"])
        self.assertFalse(by_name["broken"]["ok"])  # отказ источника не роняет refresh (PRD §6)
        self.assertTrue((self.dir / "career.ics").is_file())


def _tmpdir():
    import tempfile

    return tempfile.TemporaryDirectory()


def _safe_cleanup(tmp):
    # cleanup errors are ignored: файлы могут переживать тест на Windows
    import contextlib

    with contextlib.suppress(OSError):
        tmp.cleanup()


class ProtocolTest(unittest.TestCase):
    """Сквозь реальный C4-клиент: subprocess extcal_mcp.py + JSON-RPC."""

    def setUp(self):
        self._tmp = _tmpdir()
        self.addCleanup(_safe_cleanup, self._tmp)
        self.dir = Path(self._tmp.name)
        # кэш создаёт сам extcal_refresh из реестра (имя файла = имя источника);
        # ручная копия здесь дала бы дубли событий
        (self.dir / "sources.yaml").write_text(
            "sources:\n  - name: career-days\n"
            f"    path: {FIXTURE_ICS.as_posix()}\n",
            encoding="utf-8",
        )
        self.client = MCPStdioClient([sys.executable, str(EXTCAL_MCP), "--dir", str(self.dir)])
        self.client.initialize()

    def tearDown(self):
        self.client.close()

    def _call(self, name, args=None):
        return json.loads(self.client.call_tool(name, args or {}))

    def test_refresh_schedule_deadlines_over_mcp(self):
        refresh = self._call("extcal_refresh")
        self.assertTrue(refresh["refreshed"][0]["ok"])

        schedule = self._call("extcal_get_schedule", {"days": 14})
        self.assertEqual(schedule["count"], 1)
        self.assertIn("Яндекса", schedule["events"][0]["summary"])

        deadlines = self._call("extcal_get_deadlines", {"days": 60})
        self.assertGreaterEqual(deadlines["count"], 3)
        self.assertTrue(deadlines["deadlines"][0]["is_deadline"])

        # агентский сценарий: вопрос «что близко?» — JSON читается без знания парсера
        text = self.client.call_tool("extcal_get_schedule", {"days": 60})
        self.assertIn("days_left", text)

    def test_server_unit_unknown_tool(self):
        import extcal_mcp  # top-level скрипт каталога mcp/ (не pip-пакет «mcp» SDK)

        text, is_error = extcal_mcp.ExtcalServer(self.dir).call_tool("nope", {})
        self.assertTrue(is_error)


if __name__ == "__main__":
    unittest.main()
