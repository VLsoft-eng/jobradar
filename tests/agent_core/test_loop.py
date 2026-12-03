"""Agent loop tests on the scripted mock gateway (ticket C1).

DoD scenario: model calls a tool, gets the result, finishes the answer.
"""
from __future__ import annotations

import unittest

from agent_core.llm.mock import MockGateway
from agent_core.loop import AgentLoop, LoopConfig, LoopLimitExceeded
from agent_core.tools.registry import ToolRegistry
from contracts.llm import FunctionCall, ToolCall, Usage, assistant_json_reply, assistant_tool_calls_reply

CALC_SCHEMA = {
    "type": "object",
    "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
    "required": ["a", "b"],
}


def make_registry():
    registry = ToolRegistry()
    registry.register("calculator", "Adds two integers", lambda a: str(a["a"] + a["b"]), CALC_SCHEMA)
    return registry


class AgentLoopToolCallTest(unittest.TestCase):
    def test_tool_call_gets_result_then_final_answer(self):
        gateway = MockGateway(
            [
                assistant_tool_calls_reply(
                    [ToolCall(id="call_1", function=FunctionCall(name="calculator", arguments='{"a": 2, "b": 2}'))],
                    usage=Usage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                ),
                assistant_json_reply("2 + 2 = 4", usage=Usage(prompt_tokens=20, completion_tokens=8, total_tokens=28)),
            ]
        )
        loop = AgentLoop(gateway, make_registry(), LoopConfig(system_prompt="Be helpful.", max_iterations=5))

        result = loop.run(history=[], user_text="What is 2 + 2?")

        self.assertEqual(result.final_text, "2 + 2 = 4")
        self.assertEqual(result.iterations, 2)
        self.assertEqual(result.prompt_tokens, 30)
        self.assertEqual(result.completion_tokens, 13)

        roles = [m.role for m in result.messages]
        self.assertEqual(roles, ["system", "user", "assistant", "tool", "assistant"])
        tool_message = result.messages[3]
        self.assertEqual(tool_message.tool_call_id, "call_1")
        self.assertEqual(tool_message.content, "4")

        # First request: system prompt + user question + calculator schema.
        first = gateway.requests[0]
        self.assertEqual(first["messages"][0]["role"], "system")
        self.assertEqual(first["messages"][1]["content"], "What is 2 + 2?")
        self.assertEqual(first["tools"][0]["function"]["name"], "calculator")

        # Second request includes the tool result keyed by tool_call_id.
        second_messages = gateway.requests[1]["messages"]
        self.assertEqual(second_messages[3]["role"], "tool")
        self.assertEqual(second_messages[3]["tool_call_id"], "call_1")

    def test_text_only_answer_needs_one_iteration(self):
        gateway = MockGateway([assistant_json_reply("Hi!")])
        loop = AgentLoop(gateway, ToolRegistry(), LoopConfig(max_iterations=3))

        result = loop.run([], "hello")

        self.assertEqual(result.final_text, "Hi!")
        self.assertEqual(result.iterations, 1)
        self.assertIsNone(gateway.requests[0]["tools"])  # empty registry -> no tools sent

    def test_iteration_limit_stops_runaway_loop(self):
        tool_reply = assistant_tool_calls_reply(
            [ToolCall(id="x", function=FunctionCall(name="calculator", arguments='{"a": 1, "b": 1}'))]
        )
        gateway = MockGateway([tool_reply, tool_reply])
        loop = AgentLoop(gateway, make_registry(), LoopConfig(max_iterations=2))

        with self.assertRaises(LoopLimitExceeded):
            loop.run([], "loop forever")
        self.assertEqual(gateway.remaining, 0)

    def test_unknown_tool_returns_error_to_model(self):
        gateway = MockGateway(
            [
                assistant_tool_calls_reply(
                    [ToolCall(id="c1", function=FunctionCall(name="missing", arguments="{}"))]
                ),
                assistant_json_reply("recovered"),
            ]
        )
        loop = AgentLoop(gateway, make_registry(), LoopConfig(max_iterations=5))

        result = loop.run([], "call something")

        tool_message = result.messages[2]
        self.assertEqual(tool_message.role, "tool")
        self.assertIn("unknown tool 'missing'", tool_message.content)

    def test_malformed_arguments_do_not_crash_the_loop(self):
        gateway = MockGateway(
            [
                assistant_tool_calls_reply(
                    [ToolCall(id="c2", function=FunctionCall(name="calculator", arguments="{bad json"))]
                ),
                assistant_json_reply("recovered"),
            ]
        )
        loop = AgentLoop(gateway, make_registry(), LoopConfig(max_iterations=5))

        result = loop.run([], "bad args")
        self.assertIn("invalid JSON", result.messages[2].content)
        self.assertEqual(result.final_text, "recovered")


if __name__ == "__main__":
    unittest.main()
