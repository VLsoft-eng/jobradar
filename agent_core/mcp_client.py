"""MCP client (ticket C4): JSON-RPC 2.0 over stdio.

Connects to an MCP server as a subprocess, performs the initialize
handshake, lists tools (name/description/inputSchema) and calls them.
Tools are bridged into the agent's ToolRegistry (prefix per server), so
external tools participate in native tool calling like built-in ones.
"""
from __future__ import annotations

import itertools
import json
import queue
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

PROTOCOL_VERSION = "2024-11-05"
DEFAULT_REQUEST_TIMEOUT_S = 10.0


class MCPError(RuntimeError):
    """MCP transport or tool error."""


@dataclass
class MCPTool:
    name: str
    description: str = ""
    input_schema: Dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})


class MCPStdioClient:
    def __init__(
        self,
        command: List[str],
        *,
        request_timeout_s: float = DEFAULT_REQUEST_TIMEOUT_S,
        protocol_version: str = PROTOCOL_VERSION,
        client_name: str = "jobradar-agent",
        env: Optional[Dict[str, str]] = None,
    ) -> None:
        # WINDOWS: дочерний процесс без PYTHONUTF8 пишет в пайп в кодировке локали
        # (cp1251 на RU-системах) — русский текст в JSON-ответах ломает декодер и убивает
        # reader-поток. Форсируем UTF-8 детям; decoder — с errors="replace", чтобы
        # случайный битый байт не ронял транспорт (строку пропустит ValueError-фильтр).
        child_env = {**dict(__import__("os").environ), "PYTHONUTF8": "1", **(env or {})}
        self._proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=child_env,
        )
        self._request_timeout_s = request_timeout_s
        self._protocol_version = protocol_version
        self._client_name = client_name
        self._ids = itertools.count(1)
        self._write_lock = threading.Lock()
        self._messages: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()
        self._closed = False

    # -- transport -----------------------------------------------------------

    def _read_loop(self) -> None:
        assert self._proc.stdout is not None
        for line in self._proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                self._messages.put(json.loads(line))
            except ValueError:
                continue  # not JSON - ignore (server log noise)
        self._messages.put(None)  # EOF sentinel

    def _send(self, message: Dict[str, Any]) -> None:
        if self._closed or self._proc.stdin is None:
            raise MCPError("client is closed")
        with self._write_lock:
            try:
                self._proc.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
                self._proc.stdin.flush()
            except (BrokenPipeError, ValueError) as exc:
                raise MCPError(f"failed to write to server: {exc}") from exc

    def _request(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        request_id = next(self._ids)
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}})
        deadline = time.monotonic() + self._request_timeout_s
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MCPError(f"timeout waiting for '{method}' response")
            try:
                message = self._messages.get(timeout=remaining)
            except queue.Empty:
                raise MCPError(f"timeout waiting for '{method}' response") from None
            if message is None:
                raise MCPError(f"server closed the stream during '{method}'")
            if message.get("id") != request_id:
                continue  # a notification or a response to another request
            if "error" in message:
                error = message["error"]
                raise MCPError(f"{method} failed: {error.get('code')} {error.get('message')}")
            return message.get("result") or {}

    # -- MCP protocol --------------------------------------------------------

    def initialize(self) -> Dict[str, Any]:
        result = self._request(
            "initialize",
            {
                "protocolVersion": self._protocol_version,
                "capabilities": {},
                "clientInfo": {"name": self._client_name, "version": "0.1.0"},
            },
        )
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return result

    def list_tools(self) -> List[MCPTool]:
        result = self._request("tools/list", {})
        return [
            MCPTool(
                name=tool["name"],
                description=tool.get("description", ""),
                input_schema=tool.get("inputSchema") or {"type": "object", "properties": {}},
            )
            for tool in result.get("tools", [])
        ]

    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> str:
        result = self._request("tools/call", {"name": name, "arguments": arguments or {}})
        text = "\n".join(
            str(block.get("text", ""))
            for block in result.get("content", [])
            if block.get("type") == "text"
        )
        if result.get("isError"):
            return f"Error: {text}" if text else "Error: tool failed"
        return text

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._proc.stdin is not None:
                self._proc.stdin.close()
        except OSError:
            pass
        try:
            self._proc.terminate()
            self._proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self._proc.kill()

    def __enter__(self) -> "MCPStdioClient":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


def attach_mcp_tools(registry, client: MCPStdioClient, prefix: str) -> List[str]:
    """Bridge the server's tools into ``registry`` as ``prefix<name>``; returns names."""
    registered: List[str] = []
    for tool in client.list_tools():
        tool_name = tool.name
        registry.register(
            f"{prefix}{tool_name}",
            f"[MCP] {tool.description or tool_name}",
            lambda arguments, _tool=tool_name, _client=client: _client.call_tool(_tool, arguments),
            parameters=tool.input_schema,
        )
        registered.append(f"{prefix}{tool_name}")
    return registered
