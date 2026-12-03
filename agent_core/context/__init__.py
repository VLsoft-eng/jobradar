"""Context assembly (R1): AGENTS.md loading and system prompt building."""
from agent_core.context.agents_md import (
    find_agents_md_chain,
    load_agents_instructions,
)
from agent_core.context.prompt import build_skills_catalog, build_system_prompt

__all__ = [
    "build_skills_catalog",
    "build_system_prompt",
    "find_agents_md_chain",
    "load_agents_instructions",
]
