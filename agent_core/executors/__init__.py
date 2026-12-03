"""Command executor backends (R1): local shell (pwsh 7+ on Windows / bash elsewhere)."""
from agent_core.executors.local import LocalCommandExecutor

__all__ = ["LocalCommandExecutor"]
