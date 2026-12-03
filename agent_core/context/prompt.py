"""System prompt builder (ticket C2): base + AGENTS.md + skills catalog."""
from __future__ import annotations

from typing import List

from agent_core.skills.discovery import Skill


def build_skills_catalog(skills: List[Skill]) -> str:
    lines = [f"- {s.name}: {s.description}" for s in skills]
    return "\n".join(lines)


def build_system_prompt(
    base: str,
    *,
    agents_instructions: str = "",
    skills_catalog: str = "",
) -> str:
    """Compose the system prompt; empty sections are skipped."""
    sections = [base.strip()]
    if agents_instructions.strip():
        sections.append("## Инструкции проекта (AGENTS.md)\n" + agents_instructions.strip())
    if skills_catalog.strip():
        sections.append(
            "## Доступные скиллы\n"
            + skills_catalog.strip()
            + "\n\nЧтобы применить скилл, вызови тул load_skill с его именем - "
              "ты получишь подробную инструкцию и действуй по ней."
        )
    return "\n\n".join(sections)
