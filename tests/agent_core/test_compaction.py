"""Compaction tests (ticket C5).

DoD: длинная сессия переживает compaction и продолжает сценарий.
"""
from __future__ import annotations

import unittest

from agent_core.compaction import (
    SUMMARY_MARKER,
    compact_session,
    context_report,
    entry_tokens,
    estimate_tokens,
    make_compactor,
    total_tokens,
)
from agent_core.llm.mock import MockGateway
from agent_core.loop import AgentLoop, LoopConfig
from agent_core.memory.in_memory import InMemorySessionStore
from agent_core.runner import CoreAgentRunner
from agent_core.tools.registry import ToolRegistry
from contracts.llm import assistant_json_reply

BIG = "x" * 4000  # ~1000 tokens per entry


class HelpersTest(unittest.TestCase):
    def test_estimate_and_totals(self):
        self.assertEqual(estimate_tokens(""), 1)
        self.assertEqual(estimate_tokens("abcd" * 10), 10)
        entries = [{"content": "abcd" * 10, "meta": {}}, {"content": "abcd" * 20, "meta": {}}]
        self.assertEqual(total_tokens(entries), 30)
        self.assertGreaterEqual(entry_tokens({"content": "", "meta": {"k": "v"}}), 2)


class CompactSessionTest(unittest.TestCase):
    def setUp(self):
        self.store = InMemorySessionStore()
        self.session_id = self.store.create_session()
        for i in range(10):
            self.store.append(self.session_id, "user", f"{BIG}-{i}")

    def test_under_budget_is_noop(self):
        gateway = MockGateway([assistant_json_reply("не должно вызываться")])
        stats = compact_session(self.store, self.session_id, gateway, max_tokens=999_999)
        self.assertIsNone(stats)
        self.assertEqual(len(self.store.get_messages(self.session_id)), 10)

    def test_over_budget_compacts_to_summary_plus_recent(self):
        gateway = MockGateway([assistant_json_reply("СЖАТО: обсуждали десять больших блоков")])
        stats = compact_session(self.store, self.session_id, gateway, max_tokens=5000, keep_recent=3)

        self.assertEqual(stats["summarized_entries"], 7)
        self.assertEqual(stats["kept_entries"], 3)
        entries = self.store.get_messages(self.session_id)
        self.assertEqual(len(entries), 4)
        self.assertIn(SUMMARY_MARKER, entries[0]["content"])
        self.assertIn("СЖАТО", entries[0]["content"])
        self.assertTrue(entries[0]["meta"]["summary"])
        self.assertEqual([e["content"][-2:] for e in entries[1:]], ["-7", "-8", "-9"])
        # token accounting actually shrank the transcript
        self.assertLess(stats["after_tokens"], stats["before_tokens"])

    def test_too_few_entries_is_noop(self):
        store2 = InMemorySessionStore()
        sid = store2.create_session()
        store2.append(sid, "user", BIG)  # 1 entry, huge
        gateway = MockGateway([])
        self.assertIsNone(compact_session(store2, sid, gateway, max_tokens=10, keep_recent=6))


class RunnerCompactionTest(unittest.TestCase):
    def test_dod_long_session_survives_compaction_and_continues(self):
        store = InMemorySessionStore()
        session_id = store.create_session()
        # A long multi-turn transcript: 6 entries, ~1000 tokens each.
        store.append(session_id, "user", BIG + " вопрос-1")
        store.append(session_id, "assistant", BIG + " ответ с финал первой сессии")
        store.append(session_id, "user", BIG + " вопрос-2")
        store.append(session_id, "assistant", BIG + " ответ-2")
        store.append(session_id, "user", BIG + " вопрос-3")
        store.append(session_id, "assistant", BIG + " ответ-3")

        # The same gateway serves the summarizer call and the agent loop.
        gateway = MockGateway(
            [
                assistant_json_reply("СЖАТО: обсуждали проект, финал первой сессии - согласовали план"),
                assistant_json_reply("продолжаю сценарий после compaction"),
            ]
        )
        runner = CoreAgentRunner(
            AgentLoop(gateway, ToolRegistry(), LoopConfig(max_iterations=3)),
            store,
            compactor=make_compactor(gateway, max_tokens=200, keep_recent=2),
        )

        events = list(runner.run(session_id, "что дальше?"))
        self.assertEqual(events[-1]["type"], "run_finished")
        self.assertEqual(events[-2]["text"], "продолжаю сценарий после compaction")

        # requests[0] = summarizer call through the same gateway contract.
        summarizer_messages = gateway.requests[0]["messages"]
        self.assertIn("сжимаешь", summarizer_messages[0]["content"])
        self.assertIn("финал первой сессии", summarizer_messages[1]["content"])

        # requests[1] = the loop call: summary replaces the old bulk, tail kept.
        loop_messages = gateway.requests[1]["messages"]
        contents = [m["content"] or "" for m in loop_messages]
        self.assertTrue(any(SUMMARY_MARKER in c and "СЖАТО" in c for c in contents))
        self.assertTrue(any("ответ-3" in c for c in contents))
        self.assertIn("что дальше?", contents)
        # The summarized bulk is gone: no raw old entries remain (kept tail may stay verbatim).
        self.assertFalse(any(c.startswith("x" * 100) and "финал первой сессии" in c for c in contents))
        self.assertEqual(sum(1 for c in contents if c.startswith("x" * 100)), 2)  # keep_recent tail

        # Store now holds: summary + kept tail (2) + new user turn + new assistant answer.
        entries = store.get_messages(session_id)
        self.assertEqual(len(entries), 5)
        self.assertTrue(entries[0]["meta"]["summary"])
        self.assertTrue(entries[1]["content"].endswith("вопрос-3"))
        self.assertTrue(entries[2]["content"].endswith("ответ-3"))
        self.assertEqual(entries[3]["content"], "что дальше?")
        self.assertEqual(entries[4]["content"], "продолжаю сценарий после compaction")


if __name__ == "__main__":
    unittest.main()


class ContextReportTest(unittest.TestCase):
    def test_report_math_and_flags(self):
        entries = [
            {"role": "user", "content": "abcd" * 10, "meta": {}},                     # 10 токенов
            {"role": "assistant", "content": "abcd" * 5, "meta": {"summary": True}},  # 5 + meta
        ]
        rep = context_report(entries, max_tokens=100, keep_recent=1)
        self.assertEqual(rep["total_tokens"], 20)   # 10 + 5 контента + 5 за meta-JSON
        self.assertEqual(rep["percent"], 20.0)
        self.assertTrue(rep["has_summary"])
        self.assertFalse(rep["would_compact"])   # ниже порога
        self.assertEqual(rep["by_role"]["user"], 10)

    def test_over_threshold_and_short_transcript(self):
        big = [{"role": "user", "content": "x" * 200, "meta": {}},
               {"role": "assistant", "content": "x" * 200, "meta": {}}]
        self.assertTrue(context_report(big, max_tokens=99, keep_recent=1)["would_compact"])
        # транскрипт короче keep_recent — компакция невозможна
        self.assertFalse(context_report(big[:1], max_tokens=10, keep_recent=6)["would_compact"])
