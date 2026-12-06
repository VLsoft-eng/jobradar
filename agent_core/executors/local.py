"""Local command executor (ticket C3) - the R1 backend of contracts.command_executor.

Semantics per the frozen contract: timeout kills the process (exit_code = -1,
``timed_out`` = True), output decoded as UTF-8 with replacement and capped,
``\\r`` stripped, non-zero exits never raise.
"""
from __future__ import annotations

import os
import subprocess
import time
from typing import Optional

from contracts.command_executor import CommandResult

DEFAULT_TIMEOUT_S = 60.0
DEFAULT_MAX_OUTPUT = 1_000_000  # 1 MB per stream (contract recommendation)

# SECURITY: дочерний shell получает НЕ весь os.environ, а только существенный минимум —
# иначе `echo $OPENAI_API_KEY` агентом вытаскивал креды в ответ (директория репо
# содержит .env, а переменные окружения несут ключи провайдеров/Telegram).
_ESSENTIAL_ENV = (
    "PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "WINDIR",
    "TEMP", "TMP", "HOME", "USERPROFILE", "LANG", "LC_ALL",
)


def _shell_argv(command: str) -> list:
    """pwsh 7+ on Windows (PRD C3), bash on Linux/macOS."""
    if os.name == "nt":
        return ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command]
    return ["/bin/bash", "-c", command]


class LocalCommandExecutor:
    backend = "local"

    def __init__(self, default_timeout_s: float = DEFAULT_TIMEOUT_S, max_output: int = DEFAULT_MAX_OUTPUT) -> None:
        self.default_timeout_s = default_timeout_s
        self.max_output = max_output

    def execute(
        self,
        command: str,
        *,
        cwd: Optional[str] = None,
        timeout_s: Optional[float] = None,
        env: Optional[dict] = None,
    ) -> CommandResult:
        timeout = float(timeout_s) if timeout_s else self.default_timeout_s
        env_base = {key: os.environ[key] for key in _ESSENTIAL_ENV if key in os.environ}
        merged_env = {**env_base, **env} if env else env_base
        started = time.monotonic()
        try:
            completed = subprocess.run(
                _shell_argv(command),
                cwd=cwd,
                env=merged_env,
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            duration_ms = (time.monotonic() - started) * 1000.0
            return CommandResult(
                exit_code=-1,
                stdout=_decode(exc.stdout, self.max_output),
                stderr=_decode(exc.stderr, self.max_output)
                + f"\n[executor] killed after {timeout:g}s timeout",
                duration_ms=duration_ms,
                backend=self.backend,
                timed_out=True,
            )
        except (FileNotFoundError, PermissionError) as exc:
            raise RuntimeError(f"executor infrastructure failure: {exc}") from exc
        duration_ms = (time.monotonic() - started) * 1000.0
        return CommandResult(
            exit_code=completed.returncode,
            stdout=_decode(completed.stdout, self.max_output),
            stderr=_decode(completed.stderr, self.max_output),
            duration_ms=duration_ms,
            backend=self.backend,
        )


def _decode(raw: Optional[bytes], max_output: int) -> str:
    if not raw:
        return ""
    text = raw.decode("utf-8", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "")
    if len(text) > max_output:
        text = text[:max_output] + "\n...[output truncated]"
    return text
