"""CoreAgentRunner + InMemorySessionStore tests (ticket C1, contract v1.2)."""
from __future__ import annotations

import unittest

from agent_core.llm.mock import MockGateway
from agent_core.loop import AgentLoop, LoopConfig
from agent_core.memory.in_memory import InMemorySessionStore
from agent_core.runner import CoreAgentRunner
from agent_core.tools.registry import ToolRegistry
from contracts.llm import FunctionCall, ToolCall, assistant_json_reply, assistant_tool_calls_reply


def make_runner(script, max_iterations=5):
    registry = ToolRegistry()
    registry.register("echo", "Echoes input", lambda a: a.get("text", ""))
    loop = AgentLoop(MockGateway(script), registry, LoopConfig(max_iterations=max_iterations))
    store = InMemorySessionStore()
    return CoreAgentRunner(loop, store), store


class CoreAgentRunnerTest(unittest.TestCase):
    def test_events_stream_and_transcript_is_persisted(self):
        script = [
            assistant_tool_calls_reply(
                [ToolCall(id="call_9", function=FunctionCall(name="echo", arguments='{"text": "hi"}'))]
            ),
            assistant_json_reply("done"),
        ]
        runner, store = make_runner(script)
        session_id = store.create_session()

        events = list(runner.run(session_id, "run echo"))
        self.assertEqual(
            [e["type"] for e in events],
            [
                "tool_call_started",
                "tool_call_finished",
                "text_delta",
                "run_finished",
            ],
        )
        self.assertEqual(events[-1]["usage"]["total_tokens"], 0)
        self.assertEqual(events[-2]["text"], "done")

        # Shared memory: interfaces (H3) reading the session see the whole turn.
        transcript = store.get_messages(session_id)
        self.assertEqual([m["role"] for m in transcript], ["user", "assistant", "tool", "assistant"])
        self.assertEqual(transcript[1]["meta"]["tool_calls"][0]["id"], "call_9")
        self.assertEqual(transcript[2]["content"], "hi")
        self.assertEqual(transcript[2]["meta"]["tool_call_id"], "call_9")
        self.assertEqual(transcript[2]["meta"]["tool_name"], "echo")
        self.assertEqual(transcript[3]["content"], "done")

    def test_history_is_included_in_next_turn(self):
        runner, store = make_runner([assistant_json_reply("first"), assistant_json_reply("second")])
        session_id = store.create_session()
        list(runner.run(session_id, "one"))

        # Second turn: loop must receive the first turn as history.
        events = list(runner.run(session_id, "two"))
        self.assertEqual(events[-1]["type"], "run_finished")
        messages = runner.loop.gateway.requests[1]["messages"]
        self.assertEqual([m["content"] for m in messages], ["one", "first", "two"])

    def test_error_event_on_broken_tool_flow(self):
        # Script exhausted mid-loop -> AssertionError inside gateway -> error event.
        tool_reply = assistant_tool_calls_reply(
            [ToolCall(id="c", function=FunctionCall(name="echo", arguments="{}"))]
        )
        runner, store = make_runner([tool_reply, tool_reply, tool_reply], max_iterations=2)
        session_id = store.create_session()
        events = list(runner.run(session_id, "go"))
        self.assertEqual(events[-1]["type"], "error")
        self.assertIn("message", events[-1])

    def test_unknown_session_raises_keyerror(self):
        runner, _store = make_runner([assistant_json_reply("x")])
        with self.assertRaises(KeyError):
            list(runner.run("ghost", "hi"))


if __name__ == "__main__":
    unittest.main()
