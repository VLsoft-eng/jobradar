"""Minimal MCP server framework (stdio, JSON-RPC 2.0) - shared by mcp/ servers.

Subclass :class:`MCPServerBase`, implement ``list_tools``/``call_tool``,
then call ``serve_stdio(server)`` as the module's ``__main__`` entry.
"""
from __future__ import annotations

import json
import sys
from typing import Any, Dict, List, Tuple


class MCPServerBase:
    name = "mcp-server"
    version = "0.1.0"

    def list_tools(self) -> List[Dict[str, Any]]:
        """Return [{"name", "description", "inputSchema"}]."""
        raise NotImplementedError

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Tuple[str, bool]:
        """Return ``(text, is_error)`` for a tool call."""
        raise NotImplementedError


def _response(message_id, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def _error(message_id, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": message_id, "error": {"code": code, "message": message}}


def _tool_result(text: str, is_error: bool = False) -> Dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def serve_stdio(server: MCPServerBase, stdin=None, stdout=None) -> None:
    """Serve JSON-RPC 2.0 over stdin/stdout lines until EOF."""
    stdin = stdin if stdin is not None else sys.stdin
    stdout = stdout if stdout is not None else sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue  # tolerate noise
        if not isinstance(message, dict) or "id" not in message:
            continue  # notification: nothing to answer
        message_id = message["id"]
        method = message.get("method", "")
        params = message.get("params") or {}
        try:
            if method == "initialize":
                result = _response(
                    message_id,
                    {
                        "protocolVersion": params.get("protocolVersion", "2024-11-05"),
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": server.name, "version": server.version},
                    },
                )
            elif method == "tools/list":
                result = _response(message_id, {"tools": server.list_tools()})
            elif method == "tools/call":
                text, is_error = server.call_tool(
                    str(params.get("name", "")), dict(params.get("arguments") or {})
                )
                result = _response(message_id, _tool_result(text, is_error))
            else:
                result = _error(message_id, -32601, f"method not found: {method}")
        except Exception as exc:  # noqa: BLE001 - tool failure is an MCP error, not a crash
            result = _error(message_id, -32000, f"server error: {exc}")
        stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
        stdout.flush()
