"""Echo MCP server - test/demo stand for the MCP client (ticket C4).

Run: python mcp/echo_mcp.py   (stdio JSON-RPC 2.0)
Tools: echo{text} -> "echo: <text>"; fail{text?} -> isError text.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent_core.mcp_server import MCPServerBase, serve_stdio  # noqa: E402


class EchoServer(MCPServerBase):
    name = "echo-mcp"
    version = "0.1.0"

    def list_tools(self):
        return [
            {
                "name": "echo",
                "description": "Echo the given text back",
                "inputSchema": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            },
            {
                "name": "fail",
                "description": "Always returns an error result",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]

    def call_tool(self, name, arguments):
        if name == "echo":
            return f"echo: {arguments.get('text', '')}", False
        if name == "fail":
            return f"failed on purpose: {arguments.get('text', '')}", True
        return f"unknown tool: {name}", True


if __name__ == "__main__":
    serve_stdio(EchoServer())
