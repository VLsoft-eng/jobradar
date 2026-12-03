"""ToolRegistry unit tests (ticket C1)."""
from __future__ import annotations

import unittest

from agent_core.tools.registry import ToolRegistry


def add(arguments):
    return str(arguments["a"] + arguments["b"])


class ToolRegistryTest(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        self.registry.register(
            "calculator",
            "Adds two integers",
            add,
            parameters={
                "type": "object",
                "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
                "required": ["a", "b"],
            },
        )

    def test_definitions_use_openai_shape(self):
        defs = self.registry.to_tool_defs()
        self.assertEqual(len(defs), 1)
        tool = defs[0]
        self.assertEqual(tool.name, "calculator")
        self.assertEqual(tool.parameters["required"], ["a", "b"])

    def test_execute_returns_handler_result(self):
        result, ok = self.registry.execute("calculator", '{"a": 2, "b": 2}')
        self.assertTrue(ok)
        self.assertEqual(result, "4")

    def test_execute_coerces_non_string_result(self):
        self.registry.register("forty_two", "Returns a number", lambda _args: 42)
        result, ok = self.registry.execute("forty_two", "{}")
        self.assertTrue(ok)
        self.assertEqual(result, "42")

    def test_unknown_tool_is_an_error_result(self):
        result, ok = self.registry.execute("nope", "{}")
        self.assertFalse(ok)
        self.assertIn("unknown tool", result)

    def test_invalid_json_arguments(self):
        result, ok = self.registry.execute("calculator", "{not json")
        self.assertFalse(ok)
        self.assertIn("invalid JSON", result)

    def test_non_object_arguments(self):
        result, ok = self.registry.execute("calculator", "[1, 2]")
        self.assertFalse(ok)
        self.assertIn("JSON object", result)

    def test_handler_exception_becomes_error_text(self):
        def broken(_arguments):
            raise RuntimeError("boom")

        self.registry.register("broken", "Always fails", broken)
        result, ok = self.registry.execute("broken", "{}")
        self.assertFalse(ok)
        self.assertIn("boom", result)

    def test_duplicate_registration_rejected(self):
        with self.assertRaises(ValueError):
            self.registry.register("calculator", "dup", add)

    def test_empty_arguments_default_to_empty_object(self):
        self.registry.register("ping", "Returns pong", lambda _args: "pong")
        result, ok = self.registry.execute("ping", "")
        self.assertTrue(ok)
        self.assertEqual(result, "pong")


if __name__ == "__main__":
    unittest.main()
