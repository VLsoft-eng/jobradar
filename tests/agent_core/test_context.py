"""AGENTS.md loader + system prompt builder tests (ticket C2)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent_core.context.agents_md import find_agents_md_chain, load_agents_instructions
from agent_core.context.prompt import build_skills_catalog, build_system_prompt
from agent_core.skills.discovery import Skill


class AgentsMdChainTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "AGENTS.md").write_text("ROOT RULE", encoding="utf-8")
        (self.root / "proj").mkdir()
        (self.root / "proj" / "AGENTS.md").write_text("PROJECT RULE", encoding="utf-8")
        (self.root / "proj" / "src").mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def test_chain_is_nearest_first(self):
        (self.root / "proj" / "src" / "AGENTS.md").write_text("SRC RULE", encoding="utf-8")
        chain = find_agents_md_chain(self.root / "proj" / "src", stop=self.root)
        names = [p.parent.name for p in chain]
        self.assertEqual(names, ["src", "proj", self.root.name])

    def test_chain_stops_at_stop_dir(self):
        chain = find_agents_md_chain(self.root / "proj" / "src", stop=self.root / "proj")
        self.assertEqual([p.parent.name for p in chain], ["proj"])

    def test_instructions_order_outermost_first(self):
        text = load_agents_instructions(self.root / "proj" / "src", stop=self.root)
        self.assertLess(text.index("ROOT RULE"), text.index("PROJECT RULE"))
        self.assertIn("AGENTS.md", text)

    def test_start_without_file_inherits_parents(self):
        (self.root / "empty").mkdir()
        text = load_agents_instructions(self.root / "empty", stop=self.root)
        self.assertIn("ROOT RULE", text)

    def test_duplicate_contents_deduplicated(self):
        (self.root / "proj" / "src" / "AGENTS.md").write_text("PROJECT RULE", encoding="utf-8")
        text = load_agents_instructions(self.root / "proj" / "src", stop=self.root)
        self.assertEqual(text.count("PROJECT RULE"), 1)


class SystemPromptBuilderTest(unittest.TestCase):
    def test_all_sections(self):
        skills = [Skill("job-radar", "поиск вакансий", Path("skills/x/SKILL.md"), "body")]
        prompt = build_system_prompt(
            "Ты — JobRadar.",
            agents_instructions="BE POLITE",
            skills_catalog=build_skills_catalog(skills),
        )
        self.assertIn("Ты — JobRadar.", prompt)
        self.assertIn("AGENTS.md", prompt)
        self.assertIn("BE POLITE", prompt)
        self.assertIn("- job-radar: поиск вакансий", prompt)
        self.assertIn("load_skill", prompt)

    def test_empty_sections_skipped(self):
        prompt = build_system_prompt("BASE ONLY")
        self.assertEqual(prompt, "BASE ONLY")


if __name__ == "__main__":
    unittest.main()
