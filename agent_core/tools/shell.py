"""Shell tool (ticket C3): run commands via a CommandExecutor with danger gating.

Dangerous commands require user confirmation: ``confirm(command, matches)``
callback (CLI/TG wire real approval later); with no callback set, dangerous
commands are blocked with an explanatory text (headless default = deny).
``cwd`` is jailed to the workspace root when one is given.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Optional

DANGEROUS_PATTERNS = [
    ("rm -rf", re.compile(r"\brm\s+(-[a-zA-Z]*[rf][a-zA-Z]*\s+)+|\brm\s+-rf\b")),
    ("sudo", re.compile(r"\bsudo\b")),
    ("fs damage", re.compile(r"\bmkfs\b|\bdd\s+if=|>\s*/dev/[sh]d")),
    ("force push", re.compile(r"\bgit\s+push\b[^|;&]*--force\b|\bgit\s+push\s+-f\b")),
    ("power", re.compile(r"\bshutdown\b|\breboot\b|\bhalt\b")),
    ("remote code exec", re.compile(r"(curl|wget)[^|;&]*\|\s*(ba)?sh\b")),
    ("chmod 777 /", re.compile(r"\bchmod\s+(-R\s+)?777\s+/\s*$")),
    # SECURITY: чтение/выдача секретов (.env, ключи, креды) — через подтверждение;
    # в headless-интерфейсах (TG) такие команды всегда BLOCKED
    ("secrets access", re.compile(
        r"\.env\b|\bid_rsa\b|\bid_ed25519\b|\.ssh\b|\.aws\b|\bcredentials\.json\b"
        r"|\$env:[A-Z_]*(KEY|TOKEN|SECRET|PASSWORD)"
    )),
    # SECURITY: охота за секретами через переменные окружения (bash/ps/proc)
    # — printenv, дамп env:, /proc/*/environ, $OPENAI_API_KEY и прочие *KEY/*TOKEN/*SECRET
    ("env dump / secrets vars", re.compile(
        r"\bprintenv\b"
        r"|(^|[\s;&|(])env\s*(\||;|$)"
        r"|Get-ChildItem\s+env:|gci\s+env:|Get-Content\s+env:"
        r"|/proc/(self|\d+)/environ"
        r"|\$\{?[A-Za-z_]*(API_?KEY|API_?TOKEN|TOKEN|SECRET|PASSWORD|CRED[A-Z_]*)\b"
        r"|\b(OPENAI|ANTHROPIC|GLM|ZHIPU|TAVILY|GITHUB)[A-Z_]*\b\s*[|;]?\s*(echo|print|cat)"
    )),
]

ConfirmFn = Callable[[str, list], bool]


def find_dangerous_patterns(command: str) -> list:
    return [name for name, pattern in DANGEROUS_PATTERNS if pattern.search(command)]


class ShellTool:
    def __init__(
        self,
        executor,
        *,
        workspace_root: Optional[str | Path] = None,
        confirm: Optional[ConfirmFn] = None,
    ) -> None:
        self.executor = executor
        self.workspace_root = Path(workspace_root).resolve() if workspace_root else None
        self.confirm = confirm

    def _resolve_cwd(self, cwd: Optional[str]) -> Optional[str]:
        if cwd is None or self.workspace_root is None:
            return cwd
        candidate = Path(cwd)
        if not candidate.is_absolute():
            candidate = self.workspace_root / candidate
        resolved = candidate.resolve()
        if resolved != self.workspace_root and self.workspace_root not in resolved.parents:
            raise ValueError(f"cwd '{cwd}' escapes workspace root {self.workspace_root}")
        return str(resolved)

    def run(self, command: str, cwd: Optional[str] = None, timeout_s: float = 60.0) -> str:
        matches = find_dangerous_patterns(command)
        if matches and not (self.confirm and self.confirm(command, matches)):
            return (
                f"BLOCKED: команда выглядит опасной ({', '.join(matches)}). "
                "Требуется подтверждение пользователя."
            )
        try:
            resolved_cwd = self._resolve_cwd(cwd)
        except ValueError as exc:
            return f"Error: {exc}"
        result = self.executor.execute(command, cwd=resolved_cwd, timeout_s=timeout_s)
        parts = [f"exit={result.exit_code} backend={result.backend} duration={result.duration_ms:.0f}ms"]
        if result.timed_out:
            parts.append("TIMED_OUT=yes")
        parts.append("--- stdout ---")
        parts.append(result.stdout if result.stdout.strip() else "(empty)")
        parts.append("--- stderr ---")
        parts.append(result.stderr if result.stderr.strip() else "(empty)")
        return "\n".join(parts)


def register_shell_tool(
    registry,
    executor,
    *,
    workspace_root: Optional[str | Path] = None,
    confirm: Optional[ConfirmFn] = None,
) -> ShellTool:
    tool = ShellTool(executor, workspace_root=workspace_root, confirm=confirm)
    registry.register(
        "shell",
        "Execute a shell command (bash on Linux/macOS, PowerShell 7+ on Windows). "
        "Dangerous commands (rm -rf, sudo, force push, ...) require user confirmation "
        "and are blocked otherwise.",
        lambda arguments: tool.run(
            str(arguments.get("command", "")),
            cwd=arguments.get("cwd"),
            timeout_s=float(arguments.get("timeout_s", 60.0)),
        ),
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "shell command to execute"},
                "cwd": {"type": "string", "description": "working directory (inside workspace)"},
                "timeout_s": {"type": "number", "description": "hard timeout in seconds"},
            },
            "required": ["command"],
        },
    )
    return tool
