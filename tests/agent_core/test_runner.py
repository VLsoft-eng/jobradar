"""CoreAgentRunner + InMemorySessionStore tests (ticket C1, contract day 0)."""
from __future__ import annotations

import unittest

from agent_core.llm.mock import MockGateway
from agent_core.loop import AgentLoop, LoopConfig
from agent_core.memory.in_memory import InMemorySessionStore
from agent_core.runner import CoreAgentRunner
from agent_core.tools.registry import ToolRegistry
from contracts.agent_runner import (
    EVENT_ASSISTANT_MESSAGE,
    EVENT_ERROR,
    EVENT_FINAL_ANSWER,
    EVENT_START,
    EVENT_TOOL_CALL_FINISHED,
    EVENT_TOOL_CALL_STARTED,
)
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
        store.create_session("s1")

        events = list(runner.run("s1", "run echo"))
        types = [event.type for event in events]

        self.assertEqual(
            types,
            [
                EVENT_START,
                EVENT_ASSISTANT_MESSAGE,
                EVENT_TOOL_CALL_STARTED,
                EVENT_TOOL_CALL_FINISHED,
                EVENT_ASSISTANT_MESSAGE,
                EVENT_FINAL_ANSWER,
            ],
        )
        final = events[-1].payload
        self.assertEqual(final["text"], "done")

        # Shared memory: interfaces (H3) reading the session see the whole turn.
        transcript = store.get_messages("s1")
        self.assertEqual([m.role for m in transcript], ["user", "assistant", "tool", "assistant"])
        self.assertEqual(transcript[2].content, "hi")
        self.assertEqual(transcript[2].tool_call_id, "call_9")

    def test_history_is_included_in_next_turn(self):
        runner, store = make_runner([assistant_json_reply("first"), assistant_json_reply("second")])
        store.create_session("s2")
        list(runner.run("s2", "one"))

        # Second turn: loop must receive the first turn as history.
        events = list(runner.run("s2", "two"))
        self.assertEqual(events[-1].payload["text"], "second")
        messages = runner.loop.gateway.requests[1]["messages"]
        self.assertEqual([m["content"] for m in messages], ["one", "first", "two"])

    def test_error_event_on_broken_tool_flow(self):
        # Script exhausted mid-loop -> AssertionError inside gateway -> error event.
        runner, _store = make_runner(
            [
                assistant_tool_calls_reply(
                    [ToolCall(id="c", function=FunctionCall(name="echo", arguments="{}"))]
                ),
                assistant_tool_calls_reply(
                    [ToolCall(id="c", function=FunctionCall(name="echo", arguments="{}"))]
                ),
                assistant_tool_calls_reply(
                    [ToolCall(id="c", function=FunctionCall(name="echo", arguments="{}"))]
                ),
            ],
            max_iterations=2,
        )
        runner.store.create_session("s3")
        events = list(runner.run("s3", "go"))
        self.assertEqual(events[-1].type, EVENT_ERROR)

    def test_unknown_session_raises_keyerror(self):
        runner, _store = make_runner([assistant_json_reply("x")])
        with self.assertRaises(KeyError):
            list(runner.run("ghost", "hi"))


if __name__ == "__main__":
    unittest.main()
