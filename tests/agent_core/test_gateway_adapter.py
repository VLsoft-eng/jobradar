"""GatewayClient -> LLMGateway adapter test (W2 integration point, C1×H1)."""
from __future__ import annotations

import unittest

from agent_core.llm.gateway_adapter import GatewayLLMGateway
from agent_core.llm.client import LLMGateway  # protocol for isinstance-like checks (structural)
from contracts.llm import ChatMessage, ToolDef
from platform_core.gateway.client import ChatResult, ToolCall as GWToolCall, Usage as GWUsage


class FakeGatewayClient:
    """Duck-typed stand-in with GatewayClient's chat() signature and result."""

    def __init__(self):
        self.calls = []

    def chat(self, messages, *, tier="cheap", tools=None, temperature=None, max_tokens=None, skill=None):
        self.calls.append({"messages": messages, "tier": tier, "tools": tools, "skill": skill})
        return ChatResult(
            content=None,
            tool_calls=[GWToolCall(id="call_7", name="calculator", arguments='{"a": 1, "b": 2}')],
            finish_reason="tool_calls",
            model="jobradar-smart",
            usage=GWUsage(prompt_tokens=11, completion_tokens=7, total_tokens=18),
            cost_usd=0.0,
            latency_ms=5,
        )


class GatewayAdapterTest(unittest.TestCase):
    def test_maps_result_to_contract_response(self):
        fake = FakeGatewayClient()
        gateway = GatewayLLMGateway(fake, tier="smart", skill="core-demo")

        response = gateway.chat(
            [ChatMessage(role="user", content="1+2?")],
            tools=[ToolDef(name="calculator", description="sum", parameters={"type": "object"})],
        )

        self.assertEqual(response.finish_reason, "tool_calls")
        self.assertIsNone(response.message.content)
        call = response.message.tool_calls[0]
        self.assertEqual(call.id, "call_7")
        self.assertEqual(call.function.name, "calculator")
        self.assertEqual(response.usage.prompt_tokens, 11)
        self.assertEqual(response.usage.total_tokens, 18)

        # wire formats handed to the real client
        sent = fake.calls[0]
        self.assertEqual(sent["tier"], "smart")
        self.assertEqual(sent["skill"], "core-demo")
        self.assertEqual(sent["messages"][0]["role"], "user")
        self.assertEqual(sent["tools"][0]["function"]["name"], "calculator")

    def test_no_tools_means_none(self):
        fake = FakeGatewayClient()
        gateway = GatewayLLMGateway(fake)
        gateway.chat([ChatMessage(role="user", content="hi")])
        self.assertIsNone(fake.calls[0]["tools"])
        self.assertEqual(fake.calls[0]["tier"], "smart")

    def test_satisfies_llm_gateway_protocol_shape(self):
        # structural check: GatewayLLMGateway.chat matches the loop's expectation
        gateway = GatewayLLMGateway(FakeGatewayClient())
        response = gateway.chat([ChatMessage(role="user", content="x")])
        self.assertEqual(response.message.role, "assistant")


if __name__ == "__main__":
    unittest.main()
