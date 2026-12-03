"""MCP client tests against a real stdio server (ticket C4).

DoD: агент видит и вызывает инструменты внешнего MCP-сервера.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

from agent_core.llm.mock import MockGateway
from agent_core.loop import AgentLoop, LoopConfig
from agent_core.mcp_client import MCPError, MCPStdioClient, attach_mcp_tools
from agent_core.tools.registry import ToolRegistry
from contracts.llm import FunctionCall, ToolCall, assistant_json_reply, assistant_tool_calls_reply

ECHO_SERVER = Path(__file__).resolve().parents[2] / "mcp" / "echo_mcp.py"


class MCPStdioClientTest(unittest.TestCase):
    def setUp(self):
        self.client = MCPStdioClient([sys.executable, str(ECHO_SERVER)])
        self.client.initialize()

    def tearDown(self):
        self.client.close()

    def test_initialize_returns_server_info(self):
        info = self.client._request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}})
        self.assertEqual(info["serverInfo"]["name"], "echo-mcp")

    def test_list_tools_with_schemas(self):
        tools = self.client.list_tools()
        names = [t.name for t in tools]
        self.assertEqual(names, ["echo", "fail"])
        echo = tools[0]
        self.assertEqual(echo.input_schema["required"], ["text"])

    def test_call_tool_success(self):
        self.assertEqual(self.client.call_tool("echo", {"text": "hi"}), "echo: hi")

    def test_call_tool_error_result(self):
        result = self.client.call_tool("fail", {})
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("on purpose", result)

    def test_unknown_method_is_jsonrpc_error(self):
        with self.assertRaises(MCPError) as ctx:
            self.client._request("bogus/method", {})
        self.assertIn("-32601", str(ctx.exception))

    def test_attach_to_registry_and_agent_loop(self):
        """DoD C4: MCP-инструменты попадают в общий реестр и вызываются циклом."""
        registry = ToolRegistry()
        registered = attach_mcp_tools(registry, self.client, prefix="mcp_echo_")
        self.assertEqual(registered, ["mcp_echo_echo", "mcp_echo_fail"])

        # registry-level call
        result, ok = registry.execute("mcp_echo_echo", '{"text": "registry"}')
        self.assertTrue(ok)
        self.assertEqual(result, "echo: registry")

        # agent-loop level: the model calls the external MCP tool
        gateway = MockGateway(
            [
                assistant_tool_calls_reply(
                    [ToolCall(id="m1", function=FunctionCall(name="mcp_echo_echo", arguments='{"text": "loop"}'))]
                ),
                assistant_json_reply("готово: loop"),
            ]
        )
        loop = AgentLoop(gateway, registry, LoopConfig(max_iterations=4))
        result = loop.run([], "позови MCP echo")
        tool_message = gateway.requests[1]["messages"][2]
        self.assertEqual(tool_message["content"], "echo: loop")
        self.assertEqual(result.final_text, "готово: loop")


if __name__ == "__main__":
    unittest.main()
