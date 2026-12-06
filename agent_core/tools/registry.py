"""Tool registry: native tool calling support (ticket C1).

Maps JSON-Schema tool definitions (OpenAI format, see contracts.llm.ToolDef)
to Python handlers. Execution never raises: errors are returned as error
text so the model can see them and recover.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Tuple

from contracts.llm import ToolDef
from contracts.tools import ToolHandler

DEFAULT_PARAMETERS = {"type": "object", "properties": {}}


@dataclass
class _Entry:
    definition: ToolDef
    handler: ToolHandler


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: Dict[str, _Entry] = {}

    def register(
        self,
        name: str,
        description: str,
        handler: Callable[[Dict[str, Any]], str],
        parameters: Dict[str, Any] = DEFAULT_PARAMETERS,
    ) -> None:
        """Register a tool; duplicate names are rejected."""
        if name in self._tools:
            raise ValueError(f"tool '{name}' is already registered")
        self._tools[name] = _Entry(
            definition=ToolDef(name=name, description=description, parameters=parameters),
            handler=handler,
        )

    def has(self, name: str) -> bool:
        return name in self._tools

    def replace(self, name: str, handler: Callable[[Dict[str, Any]], str],
                parameters: Optional[Dict[str, Any]] = None) -> None:
        """Заменить handler существующего тула (schema/описание сохраняются).

        Для гейтинга интерфейсами: оболочки оборачивают write/edit/shell
        подтверждениями без пересборки агента.
        """
        entry = self._tools.get(name)
        if entry is None:
            raise KeyError(f"tool '{name}' is not registered")
        if parameters is not None:
            entry.definition = ToolDef(name=name, description=entry.definition.description,
                                       parameters=parameters)
        entry.handler = handler

    def names(self) -> List[str]:
        return sorted(self._tools)

    def to_tool_defs(self) -> List[ToolDef]:
        return [entry.definition for entry in self._tools.values()]

    def execute(self, name: str, arguments_json: str) -> Tuple[str, bool]:
        """Run a tool, return ``(result_text, ok)``. Never raises.

        Invalid JSON, unknown tools and handler exceptions are converted
        into error text so the model can react.
        """
        entry = self._tools.get(name)
        if entry is None:
            return f"Error: unknown tool '{name}'", False
        try:
            arguments = json.loads(arguments_json or "{}")
        except json.JSONDecodeError as exc:
            return f"Error: invalid JSON arguments for '{name}': {exc}", False
        if not isinstance(arguments, dict):
            return f"Error: arguments for '{name}' must be a JSON object", False
        try:
            result = entry.handler(arguments)
        except Exception as exc:  # noqa: BLE001 - tool errors go back to the model
            return f"Error: tool '{name}' failed: {exc}", False
        return (result if isinstance(result, str) else str(result)), True
