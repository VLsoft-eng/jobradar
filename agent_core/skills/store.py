"""SkillStore: управление скиллами (создание/список/удаление) с hot-reload.

Дири с скиллами (первая имеет приоритет при совпадении имён; сохранение идёт
в последнюю — пользовательскую): repo ``skills/`` (встроенные) + ``workspace/skills/``
(пользовательские). Все операции перечитывают диск — новый скилл доступен
через ``load_skill`` сразу, без перезапуска агента.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import List, Optional, Tuple

from agent_core.skills.discovery import Skill, discover_skills

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


class SkillStore:
    def __init__(self, dirs: Tuple[Path, ...] | List[Path]) -> None:
        self.dirs = [Path(d) for d in dirs]

    @property
    def save_dir(self) -> Path:
        """Каталог для новых скиллов: последний в списке (пользовательский)."""
        return self.dirs[-1] if self.dirs else Path("skills")

    def list(self) -> List[Skill]:
        """Свежий список: все скиллы из всех каталогов; первое имя выигрывает."""
        skills: dict = {}
        for skills_dir in self.dirs:
            for skill in discover_skills(skills_dir):
                skills.setdefault(skill.name, skill)
        return sorted(skills.values(), key=lambda s: s.name)

    def names(self) -> List[str]:
        return [s.name for s in self.list()]

    def get(self, name: str) -> Optional[Skill]:
        """Поиск по имени без учёта регистра (пользователь пишет как угодно)."""
        want = name.strip().lower()
        for skill in self.list():
            if skill.name.lower() == want:
                return skill
        return None

    def save(self, name: str, description: str, body: str,
             *, source_dir: Optional[Path] = None) -> Path:
        """Создать/обновить ``<dir>/<name>/SKILL.md``. Возвращает путь файла."""
        name = name.strip()
        if not NAME_RE.match(name):
            raise ValueError(
                f"имя скилла '{name}' не kebab-case: только a-z, 0-9 и дефисы "
                "(напр. morning-plan)"
            )
        if not description.strip():
            raise ValueError("description обязателен — им агент решает, когда применять скилл")
        if not body.strip():
            raise ValueError("body обязателен: инструкция для агента")
        target_dir = Path(source_dir) if source_dir else self.save_dir
        skill_dir = target_dir / name
        skill_dir.mkdir(parents=True, exist_ok=True)
        path = skill_dir / "SKILL.md"
        content = (
            "---\n"
            f"name: {name}\n"
            f"description: {description.strip()}\n"
            "---\n\n"
            f"{body.strip()}\n"
        )
        path.write_text(content, encoding="utf-8")
        return path

    def delete(self, name: str) -> bool:
        """Удалить скилл (первое вхождение по приоритету). True если удалён."""
        for skills_dir in self.dirs:
            skill_dir = Path(skills_dir) / name
            if (skill_dir / "SKILL.md").is_file():
                shutil.rmtree(skill_dir)
                return True
        return False

    def make_load_handler(self):
        """Динамический handler для тулa load_skill: свежий discovery на каждый вызов."""
        from agent_core.skills.discovery import DEFAULT_BODY_MAX_CHARS

        def handler(arguments: dict) -> str:
            name = str(arguments.get("name", "")).strip()
            skill = self.get(name)
            if skill is None:
                available = ", ".join(self.names()) or "(none)"
                return f"Error: unknown skill '{name}'. Available skills: {available}"
            body = skill.body
            if len(body) > DEFAULT_BODY_MAX_CHARS:
                body = body[:DEFAULT_BODY_MAX_CHARS] + "\n... (skill body truncated)"
            return f"# Skill: {skill.name}\n\n{body}"

        return handler
