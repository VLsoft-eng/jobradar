"""Фабрика CommandExecutor — точка слияния C3×H4 (§11.0): local → docker = конфиг.

Аргумент ``backend`` имеет приоритет; иначе env JOBRADAR_EXECUTOR_BACKEND, иначе
``local``. Lazy-импорт: platform_core и agent_core не зависят друг от друга статически.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

BACKENDS = ("local", "docker")


def make_executor(workspace_root: str | Path, *, backend: str | None = None, **kwargs: Any):
    chosen = (backend or os.environ.get("JOBRADAR_EXECUTOR_BACKEND", "local")).lower()
    if chosen == "docker":
        from platform_core.executors.docker_executor import DockerCommandExecutor

        return DockerCommandExecutor(workspace_root, **kwargs)
    if chosen == "local":
        from agent_core.executors.local import LocalCommandExecutor

        return LocalCommandExecutor(**kwargs)
    raise ValueError(f"неизвестный бэкенд исполнителя: {chosen!r} ({'|'.join(BACKENDS)})")
