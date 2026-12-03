"""Tool handler contract (frozen, day 0).

A tool is a plain callable registered in the agent's tool registry.
The model calls it via native tool calling; the registry passes parsed
JSON arguments and returns the string that becomes the tool-result
message content.

Any change: separate ``[contract]`` commit + entry in ``contracts/CHANGELOG.md``.
"""
from __future__ import annotations

from typing import Any, Dict, Protocol, runtime_checkable


@runtime_checkable
class ToolHandler(Protocol):
    """Callable tool. Returns plain text (tool message content).

    Raise an exception to signal a tool error: the registry converts it
    into an error text so the model can react and recover.
    """

    def __call__(self, arguments: Dict[str, Any]) -> str: ...
