"""SKILL.md standard (ticket C2): discovery, frontmatter parsing, loading.

Format: ``<skills_dir>/<name>/SKILL.md`` with optional YAML-ish frontmatter:

    ---
    name: job-radar
    description: когда и зачем применять скилл
    ---
    <тело-инструкция>

The model sees only name+description (catalog in the system prompt) and
loads the full body on demand via the ``load_skill`` tool
(progressive disclosure).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Tuple

SKILL_FILENAME = "SKILL.md"
DEFAULT_BODY_MAX_CHARS = 8_000


@dataclass
class Skill:
    name: str
    description: str
    path: Path
    body: str


def parse_frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    """Split ``---\\nkey: value\\n---\\n<body>``; returns (meta, body)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    meta: Dict[str, str] = {}
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            body = "\n".join(lines[index + 1:]).strip()
            return meta, body
        raw = lines[index]
        if ":" in raw and not raw.startswith((" ", "\t")):
            key, _, value = raw.partition(":")
            meta[key.strip()] = value.strip()
    return meta, text  # no closing "---": treat whole text as body


def _load_skill_file(path: Path, fallback_name: str) -> Skill:
    text = path.read_text(encoding="utf-8", errors="replace")
    meta, body = parse_frontmatter(text)
    return Skill(
        name=meta.get("name") or fallback_name,
        description=meta.get("description", ""),
        path=path,
        body=body,
    )


def discover_skills(skills_dir: str | Path) -> List[Skill]:
    """Scan ``skills_dir/*/[SKILL.md]`` (one level); missing dir -> empty list."""
    base = Path(skills_dir)
    if not base.is_dir():
        return []
    skills: List[Skill] = []
    for child in sorted(base.iterdir(), key=lambda p: p.name.lower()):
        if child.is_dir():
            skill_path = child / SKILL_FILENAME
            if skill_path.is_file():
                skills.append(_load_skill_file(skill_path, child.name))
        elif child.is_file() and child.name == SKILL_FILENAME:
            skills.append(_load_skill_file(child, child.parent.name))
    return skills


def make_load_skill_handler(
    skills: List[Skill],
    *,
    body_max_chars: int = DEFAULT_BODY_MAX_CHARS,
) -> Callable[[Dict], str]:
    by_name = {s.name: s for s in skills}

    def handler(arguments: Dict) -> str:
        name = str(arguments.get("name", "")).strip()
        skill = by_name.get(name)
        if skill is None:
            available = ", ".join(sorted(by_name)) or "(none)"
            return f"Error: unknown skill '{name}'. Available skills: {available}"
        body = skill.body
        if len(body) > body_max_chars:
            body = body[:body_max_chars] + "\n... (skill body truncated)"
        return f"# Skill: {skill.name}\n\n{body}"

    return handler


def register_skill_tools(registry, skills_dir: str | Path) -> List[Skill]:
    """Register the ``load_skill`` tool; returns discovered skills (for the catalog)."""
    skills = discover_skills(skills_dir)
    registry.register(
        "load_skill",
        "Load the full instructions of a skill by name (see the skill catalog "
        "in the system prompt). Call before doing task types the catalog covers.",
        make_load_skill_handler(skills),
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "skill name"}},
            "required": ["name"],
        },
    )
    return skills
