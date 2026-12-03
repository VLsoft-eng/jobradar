"""Command executor contract (frozen, day 0).

Executes shell commands for the agent (ticket C3). Two backends:
- ``local``  — subprocess on the host (R1, C3; pwsh 7+ on Windows)
- ``docker`` — inside an isolated container (R2, H4, sandbox)

The shell tool picks a backend from config, so C3 and H4 merge by
configuration, not by code changes.

Any change: separate ``[contract]`` commit + entry in ``contracts/CHANGELOG.md``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol


@dataclass
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: float
    backend: str  # "local" | "docker" | ...
    timed_out: bool = False


class CommandExecutor(Protocol):
    backend: str

    def execute(
        self,
        command: str,
        *,
        cwd: Optional[str] = None,
        timeout_s: float = 60.0,
        env: Optional[dict] = None,
    ) -> CommandResult:
        """Run ``command`` and never raise on non-zero exit; raise on infra failure."""
        ...
