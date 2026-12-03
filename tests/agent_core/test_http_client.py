"""OpenAICompatClient tests against a local fake gateway (ticket C1).

Covers: OpenAI wire parsing (incl. tool_calls), retry with backoff on
500, immediate failure on 4xx, malformed-response retry exhaustion.
"""
from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from agent_core.llm.client import LLMError, OpenAICompatClient
from contracts.llm import ChatMessage

TOOL_CALL_PAYLOAD = {
    "choices": [
        {
            "finish_reason": "tool_calls",
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "calculator", "arguments": '{"a": 2, "b": 2}'},
                    }
                ],
            },
        }
    ],
    "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
}

TEXT_PAYLOAD = {
    "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Hello!"}}],
    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
}


class _FakeGateway:
    """Sequential canned responses served over real HTTP."""

    def __init__(self, responses):
        self.queue = list(responses)
        self.requests = []
        self.lock = threading.Lock()

    def handler(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length) or b"{}")
                with outer.lock:
                    outer.requests.append(body)
                    step = outer.queue.pop(0)
                if step["status"] != 200:
                    self.send_response(step["status"])
                    self.end_headers()
                    self.wfile.write(step.get("body", b"error").encode())
                    return
                payload = json.dumps(step["payload"]).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_args):
                pass

        return Handler


class OpenAICompatClientTest(unittest.TestCase):
    def setUp(self):
        self._servers = []

    def tearDown(self):
        for server in self._servers:
            server.shutdown()
            server.server_close()

    def _start(self, responses):
        fake = _FakeGateway(responses)
        server = HTTPServer(("127.0.0.1", 0), fake.handler())
        self._servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_address[1]
        return fake, OpenAICompatClient(
            f"http://127.0.0.1:{port}",
            api_key="test-key",
            model="test-model",
            backoff_base_s=0.01,
        )

    def test_parses_openai_response_with_tool_calls(self):
        _fake, client = self._start([{"status": 200, "payload": TOOL_CALL_PAYLOAD}])

        response = client.chat([ChatMessage(role="user", content="2+2?")])

        self.assertEqual(response.finish_reason, "tool_calls")
        self.assertEqual(response.usage.prompt_tokens, 10)
        call = response.message.tool_calls[0]
        self.assertEqual(call.id, "call_1")
        self.assertEqual(call.function.name, "calculator")

    def test_retries_on_500_then_succeeds(self):
        fake, client = self._start(
            [
                {"status": 500, "body": "boom"},
                {"status": 200, "payload": TEXT_PAYLOAD},
            ]
        )

        response = client.chat([ChatMessage(role="user", content="hi")])

        self.assertEqual(response.message.content, "Hello!")
        self.assertEqual(len(fake.requests), 2)
        self.assertEqual(fake.requests[0]["model"], "test-model")
        self.assertEqual(fake.requests[0]["messages"][0]["content"], "hi")

    def test_client_error_is_not_retried(self):
        fake, client = self._start([{"status": 400, "body": "bad request"}])

        with self.assertRaises(LLMError) as ctx:
            client.chat([ChatMessage(role="user", content="hi")])
        self.assertIn("HTTP 400", str(ctx.exception))
        self.assertEqual(len(fake.requests), 1)

    def test_malformed_response_exhausts_retries(self):
        fake, client = self._start(
            [{"status": 200, "payload": "nonsense"} for _ in range(3)]
        )
        client.max_retries = 2

        with self.assertRaises(LLMError) as ctx:
            client.chat([ChatMessage(role="user", content="hi")])
        self.assertIn("gateway unavailable", str(ctx.exception))
        self.assertEqual(len(fake.requests), 3)  # 1 + 2 retries

    def test_retries_exhaustion_on_persistent_500(self):
        fake, client = self._start(
            [{"status": 503, "body": "down"} for _ in range(3)]
        )
        client.max_retries = 2

        with self.assertRaises(LLMError) as ctx:
            client.chat([ChatMessage(role="user", content="hi")])
        self.assertIn("gateway unavailable", str(ctx.exception))
        self.assertEqual(len(fake.requests), 3)


if __name__ == "__main__":
    unittest.main()
