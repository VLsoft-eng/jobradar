"""Фабрика CommandExecutor — точка слияния C3×H4 (§11.0): local → docker = конфиг.

JOBRADAR_EXECUTOR_BACKEND=local|docker (default local). Lazy-импорт: platform_core
не зависит от agent_core статически, и наоборот.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def make_executor(workspace_root: str | Path, **kwargs: Any):
    backend = os.environ.get("JOBRADAR_EXECUTOR_BACKEND", "local").lower()
    if backend == "docker":
        from platform_core.executors.docker_executor import DockerCommandExecutor

        return DockerCommandExecutor(workspace_root, **kwargs)
    if backend == "local":
        from agent_core.executors.local import LocalCommandExecutor

        return LocalCommandExecutor(**kwargs)
    raise ValueError(f"неизвестный бэкенд исполнителя: {backend!r} (local|docker)")
