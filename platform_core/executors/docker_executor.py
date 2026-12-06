"""Docker command executor (ticket H4) — the R2 sandbox backend of contracts.command_executor.

Runs every agent command inside a Linux container (bash): the only host surface
is an explicit volume mount of the workspace. Semantics per the frozen contract:
hard timeout kills the container (exit_code = -1, timed_out), UTF-8 decode with
replacement, 1 MB per-stream cap, ``\r`` stripped, non-zero exits never raise.

``cwd`` (the core shell tool passes an absolute host path, jailed to the
workspace) is mapped onto the mounted volume; anything outside the workspace is
an error result.

Extra sandbox knobs (config, not code): ``network_mode`` (default "none" —
scrapers opt in explicitly in P11), memory/cpu caps, image.
"""

from __future__ import annotations

import subprocess
import time
import uuid
from pathlib import Path, PurePosixPath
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
        started = time.monotonic()
        try:
            workdir = self._container_path(cwd)
        except ValueError as exc:  # usage error: back to the model, never raise
            return CommandResult(
                exit_code=-1, stdout="", stderr=f"Error: {exc}", duration_ms=0,
                backend=self.backend, timed_out=False,
            )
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

        try:
            completed = self._runner(argv, timeout + 10.0)  # overhead for container setup
            stdout = _decode(completed.stdout)
            stderr = _decode(completed.stderr)
            exit_code = completed.returncode
            timed_out = False
        except subprocess.TimeoutExpired:
            # жёсткий таймаут контракта: убить контейнер по имени. Если и kill висит
            # (движок wedged) — не роняем тул: возвращаем timed_out, движок чинится снаружи
            try:
                self._kill_runner(["docker", "kill", name], 10.0)
            except (subprocess.TimeoutExpired, OSError):
                pass
            stdout, stderr = "", (f"timeout after {timeout}s (container killed)"
                                  if not self._engine_suspect()
                                  else f"timeout after {timeout}s; docker-движок не отвечает — "
                                       "перезапустите Docker Desktop")
            exit_code, timed_out = -1, True
        except OSError:  # docker CLI не найден и т. п. — infra failure
            raise

        return CommandResult(
            exit_code=exit_code,
            stdout=self._cap(stdout.replace("\r", "")),
            stderr=self._cap(stderr.replace("\r", "")),
            duration_ms=int((time.monotonic() - started) * 1000),
            backend=self.backend,
            timed_out=timed_out,
        )

    # -- internals ----------------------------------------------------------

    def _container_path(self, cwd: Optional[str]) -> str:
        """cwd → путь внутри контейнера.

        Принимает: абсолютный путь хоста внутри воркспейса (так передаёт core
        shell-тул), путь внутри volume (``/workspace/...``) и относительный путь.
        Выход за пределы воркспейса — ValueError.
        """
        if not cwd:
            return CONTAINER_WORKSPACE
        if cwd.replace("\\", "/").startswith(CONTAINER_WORKSPACE):
            return cwd.replace("\\", "/")
        candidate = Path(cwd)
        if candidate.is_absolute():
            try:
                rel = candidate.resolve().relative_to(self.workspace_root)
            except ValueError as exc:
                raise ValueError(
                    f"cwd '{cwd}' вне воркспейса {self.workspace_root}"
                ) from exc
            rel_posix = rel.as_posix()
        else:
            rel_posix = PurePosixPath(candidate.as_posix())
            if rel_posix.is_absolute() or ".." in rel_posix.parts:
                raise ValueError(f"cwd '{cwd}' вне воркспейса")
        if str(rel_posix) in {".", ""}:
            return CONTAINER_WORKSPACE
        return f"{CONTAINER_WORKSPACE}/{rel_posix}"

    def _cap(self, text: str) -> str:
        return text[: self.max_output]

    @staticmethod
    def _subprocess_run(argv: list, timeout_s: float) -> subprocess.CompletedProcess:
        return subprocess.run(argv, capture_output=True, timeout=timeout_s)


def _decode(data: object) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    return bytes(data).decode("utf-8", errors="replace")


def daemon_available() -> bool:
    """Доступность движка: интеграционные тесты пропускаются без него."""
    try:
        completed = subprocess.run(["docker", "info"], capture_output=True, timeout=15)
        return completed.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _engine_suspect() -> bool:
    """Быстрая проверка «движок жив?»: docker version с таймаутом (не info —
    тот может вернуть 0 даже при wedged-движке)."""
    try:
        completed = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"],
                                   capture_output=True, timeout=8)
        return completed.returncode != 0
    except (OSError, subprocess.TimeoutExpired):
        return True
