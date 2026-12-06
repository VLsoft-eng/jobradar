"""Pretty-CLI: рендер событий (чистая функция) и слэш-команды."""
from __future__ import annotations

import argparse
import io
import unittest
from contextlib import redirect_stdout

from platform_core.interfaces.cli_pretty import Ansi, render_event


def render(event: dict, ansi: Ansi | None = None) -> str:
    return render_event(event, ansi or Ansi(enabled=False))


class RenderEventTest(unittest.TestCase):
    def setUp(self):
        self.a = Ansi(enabled=False)

    def test_tool_call_started(self):
        out = render({"type": "tool_call_started", "name": "read_file",
                      "arguments": '{"path": "note.txt"}'})
        self.assertIn("● ", out)
        self.assertIn("read_file", out)
        self.assertIn("note.txt", out)

    def test_tool_started_long_args_truncated(self):
        out = render({"type": "tool_call_started", "name": "shell", "arguments": "x" * 300})
        self.assertIn("…", out)
        self.assertNotIn("x" * 91, out)

    def test_tool_finished_ok_and_fail(self):
        ok = render({"type": "tool_call_finished", "name": "echo",
                     "result_preview": "готово", "ok": True})
        self.assertIn("✔", ok)
        self.assertIn("готово", ok)
        fail = render({"type": "tool_call_finished", "name": "shell",
                       "result_preview": "denied", "ok": False})
        self.assertIn("✖", fail)
        self.assertIn("denied", fail)

    def test_run_finished_usage(self):
        out = render({"type": "run_finished", "iterations": 3,
                      "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
        self.assertIn("3", out)
        self.assertIn("10+5", out)

    def test_error(self):
        out = render({"type": "error", "message": "gateway down"})
        self.assertIn("gateway down", out)

    def test_text_delta_is_streamed_not_rendered(self):
        self.assertEqual(render({"type": "text_delta", "text": "hi"}), "")

    def test_ansi_enabled_wraps_codes(self):
        colored = render({"type": "error", "message": "boom"}, Ansi(enabled=True))
        self.assertIn("\033[31m", colored)


class ReplSmokeTest(unittest.TestCase):
    """run_pretty_repl при пайпе: /help печатает команды, /exit завершает 0."""

    def test_help_and_exit(self):
        from platform_core.interfaces import cli_pretty

        args = cli_pretty.build_parser().parse_args(["--no-color", "--no-trace",
                                                     "--mcp", "none", "--no-reminders"])
        buf = io.StringIO()
        import builtins
        inputs = iter(["/help", "/exit"])
        real_input = builtins.input

        def fake_input(prompt=""):
            try:
                return next(inputs)
            except StopIteration:
                return "/exit"

        builtins.input = fake_input
        try:
            with redirect_stdout(buf):
                code = cli_pretty.run_pretty_repl(":memory:", args=args)
        finally:
            builtins.input = real_input
        self.assertEqual(code, 0)
        self.assertIn("/tools", buf.getvalue())
        self.assertIn("/history", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
