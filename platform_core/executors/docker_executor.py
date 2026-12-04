"""Docker command executor (ticket H4) — the R2 sandbox backend of contracts.command_executor.

Runs every agent command inside a Linux container (bash): the only host surface
is an explicit volume mount of the workspace. Semantics per the frozen contract:
hard timeout kills the container (exit_code = -1, timed_out), UTF-8 decode with
replacement, 1 MB per-stream cap, ``\r`` stripped, non-zero exits never raise.

Extra sandbox knobs (config, not code): ``network_mode`` (default "none" —
scrapers opt in explicitly in P11), memory/cpu caps, image.
"""

from __future__ import annotations

import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

from contracts.command_executor import CommandResult

DEFAULT_TIMEOUT_S = 60.0
DEFAULT_MAX_OUTPUT = 1_000_000  # 1 MB per stream (contract recommendation)
DEFAULT_IMAGE = "python:3.12-slim"
CONTAINER_WORKSPACE = "/workspace"

Runner = Callable[[list, float], "subprocess.CompletedProcess"]


class DockerCommandExecutor:
    backend = "docker"

    def __init__(
        self,
        workspace_root: str | Path,
        *,
        image: str = DEFAULT_IMAGE,
        network_mode: str = "none",
        memory: str = "512m",
        cpus: str = "1.5",
        default_timeout_s: float = DEFAULT_TIMEOUT_S,
        max_output: int = DEFAULT_MAX_OUTPUT,
        runner: Optional[Runner] = None,
        kill_runner: Optional[Runner] = None,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.image = image
        self.network_mode = network_mode
        self.memory = memory
        self.cpus = cpus
        self.default_timeout_s = default_timeout_s
        self.max_output = max_output
        self._runner = runner or self._subprocess_run
        self._kill_runner = kill_runner or self._subprocess_run

    # -- contract -----------------------------------------------------------

    def execute(
        self,
        command: str,
        *,
        cwd: Optional[str] = None,
        timeout_s: Optional[float] = None,
        env: Optional[dict] = None,
    ) -> CommandResult:
        timeout = float(timeout_s) if timeout_s else self.default_timeout_s
        workdir = CONTAINER_WORKSPACE if not cwd else self._container_path(cwd)
        name = f"jobradar-sbx-{uuid.uuid4().hex[:10]}"

        argv = ["docker", "run", "--rm", "--name", name,
                "-v", f"{self.workspace_root.as_posix()}:{CONTAINER_WORKSPACE}",
                "-w", workdir,
                "--memory", self.memory, "--cpus", self.cpus,
                "--network", self.network_mode,
                "--security-opt", "no-new-privileges"]
        for key, value in (env or {}).items():
            argv += ["-e", f"{key}={value}"]
        argv += [self.image, "bash", "-c", command]

        started = time.monotonic()
        try:
            completed = self._runner(argv, timeout + 10.0)  # overhead for container setup
            stdout = completed.stdout if isinstance(completed.stdout, str) else (completed.stdout or b"").decode("utf-8", errors="replace")
            stderr = completed.stderr if isinstance(completed.stderr, str) else (completed.stderr or b"").decode("utf-8", errors="replace")
            exit_code = completed.returncode
            timed_out = False
        except subprocess.TimeoutExpired:
            # жёсткий таймаут контракта: убить контейнер по имени
            self._kill_runner(["docker", "kill", name], 10.0)
            stdout, stderr = "", f"timeout after {timeout}s (container killed)"
            exit_code, timed_out = -1, True

        return CommandResult(
            exit_code=exit_code,
            stdout=self._cap(stdout.replace("\r", "")),
            stderr=self._cap(stderr.replace("\r", "")),
            duration_ms=int((time.monotonic() - started) * 1000),
            backend=self.backend,
            timed_out=timed_out,
        )

    # -- internals ----------------------------------------------------------

    def _container_path(self, cwd: str) -> str:
        """cwd — путь внутри примонтированного volume; вылазки за /workspace — в объём."""
        candidate = (CONTAINER_WORKSPACE + "/" + cwd.lstrip("/\\")) if not cwd.startswith(CONTAINER_WORKSPACE) else cwd
        return candidate.replace("\\", "/")

    def _cap(self, text: str) -> str:
        return text[: self.max_output]

    @staticmethod
    def _subprocess_run(argv: list, timeout_s: float) -> "subprocess.CompletedProcess":
        return subprocess.run(argv, capture_output=True, timeout=timeout_s)


def daemon_available() -> bool:
    """Доступность движка: интеграционные тесты пропускаются без него."""
    try:
        completed = subprocess.run(["docker", "info"], capture_output=True, timeout=15)
        return completed.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
