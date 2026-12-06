"""Pretty-CLI: рендер событий (чистая функция), слэш-команды, автодополнение."""
from __future__ import annotations

import argparse
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from platform_core.interfaces.cli_pretty import Ansi, SlashCompleter, render_event


class FakeGatewayClient:
    """GatewayClient-подобный фейк: ход = tool_call echo + текстовый финал."""

    def __init__(self):
        self.calls = 0
        self.messages = []   # wire-сообщения каждого вызова — для ассертов контекста

    def chat(self, messages, *, tier="cheap", tools=None, temperature=None,
             max_tokens=None, skill=None):
        self.calls += 1
        self.messages.append(messages)
        from platform_core.gateway.client import ChatResult, ToolCall as GWToolCall, Usage as GWUsage
        if self.calls % 2 == 1:
            return ChatResult(
                content=None,
                tool_calls=[GWToolCall(id="c1", name="echo", arguments='{"text": "hi"}')],
                finish_reason="tool_calls", model="jobradar-mock",
                usage=GWUsage(1, 1, 2), cost_usd=0.0, latency_ms=1,
            )
        return ChatResult(
            content=f"ответ #{self.calls}", tool_calls=[], finish_reason="stop",
            model="jobradar-mock", usage=GWUsage(1, 1, 2), cost_usd=0.0, latency_ms=1,
        )

try:
    from prompt_toolkit.document import Document
    PT = True
except ImportError:
    PT = False


@unittest.skipUnless(PT, "prompt-toolkit не установлен")
class SlashCompleterTest(unittest.TestCase):
    def setUp(self):
        self.completer = SlashCompleter()

    def _texts(self, text):
        return [c.text for c in self.completer.get_completions(Document(text), None)]

    def test_slash_shows_all_commands(self):
        texts = self._texts("/")
        self.assertIn("/help", texts)
        self.assertIn("/exit", texts)
        self.assertIn("/model", texts)
        self.assertIn("/skills", texts)
        self.assertIn("/skill-new", texts)
        self.assertIn("/context", texts)
        self.assertEqual(len(texts), 12)

    def test_prefix_narrows(self):
        self.assertEqual(self._texts("/e"), ["/exit"])

    def test_model_shows_meta(self):
        completions = list(self.completer.get_completions(Document("/model"), None))
        self.assertEqual(completions, [])  # точное совпадение — не предлагаем себя же
        partial = list(self.completer.get_completions(Document("/mod"), None))
        self.assertEqual([c.text for c in partial], ["/model"])
        self.assertIn("тир", str(partial[0].display_meta or ""))

    def test_plain_text_no_completion(self):
        self.assertEqual(self._texts("привет, агент"), [])

    def test_skill_names_included_dynamically(self):
        completer = SlashCompleter(skill_names_fn=lambda: [("greet", "поприветствовать"),
                                                           ("penis", "тест")])
        texts = [c.text for c in completer.get_completions(Document("/g"), None)]
        self.assertEqual(texts, ["/greet"])
        texts = [c.text for c in completer.get_completions(Document("/p"), None)]
        self.assertEqual(texts, ["/penis"])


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

    def test_context_command_after_turn(self):
        from platform_core.interfaces import cli_pretty

        args = cli_pretty.build_parser().parse_args(["--no-color", "--no-trace",
                                                     "--mcp", "none", "--no-reminders"])
        fake_gw = FakeGatewayClient()
        buf = io.StringIO()
        import builtins
        inputs = iter(["раз", "/context", "/exit"])
        prompts = []
        real_input = builtins.input

        def fake_input(prompt=""):
            prompts.append(prompt)
            try:
                return next(inputs)
            except StopIteration:
                return "/exit"

        builtins.input = fake_input
        try:
            with redirect_stdout(buf):
                cli_pretty.run_pretty_repl(":memory:", args=args, gateway_client=fake_gw)
        finally:
            builtins.input = real_input

        out = buf.getvalue()
        self.assertIn("контекст:", out)
        self.assertIn("записей: 4", out)     # user + assistant(tc) + tool + assistant
        self.assertIn("норма", out)
        # шкала в приглашении после хода: промпт несёт заполненность
        self.assertIn("░", prompts[-1])

    def test_resume_between_sessions(self):
        """Две сессии: /resume показывает список, /resume 2 прыгает, история продолжается."""
        from platform_core.interfaces import cli_pretty

        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "resume.sqlite3")
            args = cli_pretty.build_parser().parse_args([
                "--db", db, "--no-color", "--no-trace", "--mcp", "none", "--no-reminders",
            ])
            fake_gw = FakeGatewayClient()
            buf = io.StringIO()
            import builtins
            inputs = iter(["первая запись", "/new", "вторая запись",
                           "/resume", "/resume 2", "говори кратко", "/exit"])
            real_input = builtins.input

            def fake_input(prompt=""):
                try:
                    return next(inputs)
                except StopIteration:
                    return "/exit"

            builtins.input = fake_input
            try:
                with redirect_stdout(buf):
                    cli_pretty.run_pretty_repl(db, args=args, gateway_client=fake_gw)
            finally:
                builtins.input = real_input

            out = buf.getvalue()
            self.assertIn("сессии (новые сверху)", out)
            self.assertIn("«первая запись»", out)          # превью старой сессии в списке
            self.assertIn("← текущая", out)                # помечена активная (вторая)
            self.assertIn("переключился на сессию", out)   # /resume 2 сработал

            # история продолжилась: последний ход получил ПЕРВУЮ запись как контекст
            first_message = fake_gw.messages[-1][0]["content"]
            self.assertEqual(first_message, "первая запись")

    def test_resume_completer_offers_ids(self):
        if not PT:
            self.skipTest("prompt-toolkit не установлен")
        from platform_core.interfaces import cli_pretty
        from prompt_toolkit.document import Document

        with tempfile.TemporaryDirectory() as tmp:
            from agent_core.memory.session_store import SQLiteSessionStore
            sessions = SQLiteSessionStore(str(Path(tmp) / "c.sqlite3"))
            ids = [sessions.create_session() for _ in range(2)]

            completer = cli_pretty.SlashCompleter(
                resume_ids_fn=lambda: [s["session_id"] for s in sessions.list_sessions()])
            texts = [c.text for c in completer.get_completions(Document("/resume "), None)]
            self.assertEqual(sorted(texts), sorted(ids))
            partial = [c.text for c in completer.get_completions(
                Document("/resume " + ids[0][:6]), None)]
            self.assertEqual(partial, [ids[0]])

    def test_resume_between_sessions(self):
        """Две сессии: /resume показывает список, /resume 2 прыгает, история продолжается."""
        from platform_core.interfaces import cli_pretty

        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "resume.sqlite3")
            args = cli_pretty.build_parser().parse_args([
                "--db", db, "--no-color", "--no-trace", "--mcp", "none", "--no-reminders",
            ])
            fake_gw = FakeGatewayClient()
            buf = io.StringIO()
            import builtins
            inputs = iter(["первая запись", "/new", "вторая запись",
                           "/resume", "/resume 2", "говори кратко", "/exit"])
            real_input = builtins.input

            def fake_input(prompt=""):
                try:
                    return next(inputs)
                except StopIteration:
                    return "/exit"

            builtins.input = fake_input
            try:
                with redirect_stdout(buf):
                    cli_pretty.run_pretty_repl(db, args=args, gateway_client=fake_gw)
            finally:
                builtins.input = real_input

            out = buf.getvalue()
            self.assertIn("сессии (новые сверху)", out)
            self.assertIn("«первая запись»", out)          # превью старой сессии в списке
            self.assertIn("← текущая", out)                # помечена активная (вторая)
            self.assertIn("переключился на сессию", out)   # /resume 2 сработал

            # история продолжилась: последний ход получил ПЕРВУЮ запись как контекст
            first_message = fake_gw.messages[-1][0]["content"]
            self.assertEqual(first_message, "первая запись")

    def test_resume_completer_offers_ids(self):
        if not PT:
            self.skipTest("prompt-toolkit не установлен")
        from platform_core.interfaces import cli_pretty

        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "c.sqlite3")
            sessions = __import__(
                "platform_core.memory.session_store",
                fromlist=["SQLiteSessionStore"]).SQLiteSessionStore(db)
            ids = [sessions.create_session() for _ in range(2)]

            pt = cli_pretty.build_prompt_session(
                Path(tmp) / "hist.txt",
                resume_ids_fn=lambda: [s["session_id"] for s in sessions.list_sessions()],
            )
            completer = pt.completer if hasattr(pt, "completer") else None
            # у PromptSession комплаер доступен через атрибут _completer
            completer = getattr(pt, "_completer", None) or completer
            self.assertIsNotNone(completer)
            from prompt_toolkit.document import Document
            texts = [c.text for c in completer.get_completions(
                Document("/resume "), None)]
            self.assertEqual(sorted(texts), sorted(ids))
            partial = [c.text for c in completer.get_completions(
                Document("/resume " + ids[0][:6]), None)]
            self.assertEqual(partial, [ids[0]])

    def test_skills_and_skill_new(self):
        from platform_core.interfaces import cli_pretty

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        skills_dir = Path(tmp.name) / "skills"

        args = cli_pretty.build_parser().parse_args([
            "--no-color", "--no-trace", "--mcp", "none", "--no-reminders",
            "--skills-dir", str(skills_dir),
        ])
        buf = io.StringIO()
        import builtins
        inputs = iter(["/skills", "/skill-new morning-plan", "/skills", "/exit"])
        real_input = builtins.input

        def fake_input(prompt=""):
            try:
                return next(inputs)
            except StopIteration:
                return "/exit"

        builtins.input = fake_input
        try:
            with redirect_stdout(buf):
                cli_pretty.run_pretty_repl(":memory:", args=args)
        finally:
            builtins.input = real_input

        out = buf.getvalue()
        self.assertIn("каркас создан", out)                    # /skill-new
        scaffold = skills_dir / "morning-plan" / "SKILL.md"
        self.assertTrue(scaffold.is_file())
        # /skills после создания: 5 встроенных (repo skills/) + 1 пользовательский
        self.assertIn("скиллы (6):", out)
        self.assertIn("morning-plan — TODO", out)
        self.assertIn("load_skill", out)


class SlashSkillInvocationTest(unittest.TestCase):
    """/<имя-скилла> args = явный вызов скилла, регистронезависимо."""

    class FakeGatewayClient:
        def __init__(self):
            self.messages = []

        def chat(self, messages, *, tier="cheap", tools=None, temperature=None,
                 max_tokens=None, skill=None):
            self.messages.append(messages)
            from platform_core.gateway.client import ChatResult, Usage as GWUsage
            return ChatResult(content="ок, скилл применён", tool_calls=[],
                              finish_reason="stop", model="jobradar-mock",
                              usage=GWUsage(1, 1, 2), cost_usd=0.0, latency_ms=1)

    def test_slash_name_invokes_skill_case_insensitive(self):
        from platform_core.interfaces import cli_pretty

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        skills_dir = Path(tmp.name) / "skills"
        cli_pretty.SkillStore  # noqa: F821 - проверка доступности через модуль
        from agent_core.skills.store import SkillStore
        store = SkillStore([skills_dir])
        store.save("greet", "поприветствовать пользователя",
                   "Ответь одной фразой: привет, {имя}")

        fake_gw = self.FakeGatewayClient()
        args = cli_pretty.build_parser().parse_args([
            "--no-color", "--no-trace", "--mcp", "none", "--no-reminders",
            "--skills-dir", str(skills_dir),
        ])
        buf = io.StringIO()
        import builtins
        inputs = iter(["/GREET мир", "/exit"])
        real_input = builtins.input

        def fake_input(prompt=""):
            try:
                return next(inputs)
            except StopIteration:
                return "/exit"

        builtins.input = fake_input
        try:
            with redirect_stdout(buf):
                cli_pretty.run_pretty_repl(":memory:", args=args, gateway_client=fake_gw)
        finally:
            builtins.input = real_input

        out = buf.getvalue()
        self.assertIn("ок, скилл применён", out)               # финал от фейк-модели
        # модели ушло трансформированное сообщение (скилл + аргументы), регистр смягчён
        sent = fake_gw.messages[0][-1]["content"]
        self.assertIn("Примени скилл greet", sent)
        self.assertIn("мир", sent)


if __name__ == "__main__":
    unittest.main()
