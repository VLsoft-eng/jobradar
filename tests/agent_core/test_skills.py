"""SKILL.md discovery + DoD test (ticket C2): agent finds a skill and applies it."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent_core.llm.mock import MockGateway
from agent_core.loop import AgentLoop, LoopConfig
from agent_core.skills.discovery import (
    discover_skills,
    parse_frontmatter,
    register_skill_tools,
)
from agent_core.tools.registry import ToolRegistry
from contracts.llm import FunctionCall, ToolCall, assistant_json_reply, assistant_tool_calls_reply

SKILL_MD = """---
name: job-radar
description: утренний скан вакансий и дайджест
---

Шаг 1: вызови search с запросом пользователя.
Шаг 2: отсортируй по дате.
Маркер-тело-JOB-RADAR-SKILL.
"""


class FrontmatterTest(unittest.TestCase):
    def test_parse_meta_and_body(self):
        meta, body = parse_frontmatter(SKILL_MD)
        self.assertEqual(meta["name"], "job-radar")
        self.assertIn("Маркер-тело", body)

    def test_no_frontmatter(self):
        meta, body = parse_frontmatter("just text")
        self.assertEqual(meta, {})
        self.assertEqual(body, "just text")


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.skills_dir = Path(self._tmp.name)
        (self.skills_dir / "job-radar").mkdir()
        (self.skills_dir / "job-radar" / "SKILL.md").write_text(SKILL_MD, encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_discover(self):
        skills = discover_skills(self.skills_dir)
        self.assertEqual([s.name for s in skills], ["job-radar"])
        self.assertIn("утренний скан", skills[0].description)

    def test_missing_dir_is_empty(self):
        self.assertEqual(discover_skills(self.skills_dir / "nope"), [])

    def test_dod_agent_finds_skill_and_applies_it(self):
        """DoD C2: агент находит скилл по задаче и применяет его."""
        registry = ToolRegistry()
        skills = register_skill_tools(registry, self.skills_dir)
        self.assertEqual(len(skills), 1)

        gateway = MockGateway(
            [
                assistant_tool_calls_reply(
                    [ToolCall(id="s1", function=FunctionCall(name="load_skill", arguments='{"name": "job-radar"}'))]
                ),
                assistant_json_reply("Применяю скилл job-radar: делаю скан по шагам из инструкции."),
            ]
        )
        loop = AgentLoop(gateway, registry, LoopConfig(max_iterations=4))
        result = loop.run([], "найди вакансии python")

        # The tool result fed back to the model contained the skill body.
        second_request_messages = gateway.requests[1]["messages"]
        tool_message = second_request_messages[2]  # [user, assistant(tool_calls), tool]
        self.assertEqual(tool_message["role"], "tool")
        self.assertIn("Маркер-тело-JOB-RADAR-SKILL", tool_message["content"])
        self.assertIn("Шаг 1", tool_message["content"])
        self.assertEqual(result.final_text, "Применяю скилл job-radar: делаю скан по шагам из инструкции.")

    def test_unknown_skill_lists_available(self):
        registry = ToolRegistry()
        register_skill_tools(registry, self.skills_dir)
        result, _ok = registry.execute("load_skill", '{"name": "nope"}')
        self.assertIn("Error: unknown skill", result)
        self.assertIn("job-radar", result)


if __name__ == "__main__":
    unittest.main()
