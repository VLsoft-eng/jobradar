"""Fake OpenAI-сервер — детерминированный бэкенд маршрутов мок-режима.

Семантика мока зафиксирована в contracts/gateway.md («Семантика мока»):
1) без tools — content = текст последнего сообщения пользователя (или "mock-ok");
2) с tools — ровно один tool_call {"name": "echo", "arguments": {"text": ...}};
3) если последнее сообщение — результат тула (role=tool), мок отвечает текстом
   MOCK_AFTER_TOOL с finish_reason="stop" (v1.3: цикл агента завершается);
4) usage: prompt = max(1, ceil(байт_запроса/4)), completion = 7, стоимость 0.

Эмбеддинги детерминированы содержимым текста (нормированный вектор из md5) —
векторы разных текстов различимы и пригодны для cosine-поиска в тестах H2.

Чистый stdlib (http.server) — без внешних зависимостей, годится и для e2e-тестов
шлюза, и для мок-режима `run_gateway --mock`.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

FAKE_MODEL = "jobradar-fake"
FAKE_EMBED_MODEL = "jobradar-fake-embed"
COMPLETION_TOKENS = 7
EMBED_DIM = 8
#: ответ мока на результат тула (контракт v1.3) — финальный текст хода
MOCK_AFTER_TOOL = "mock-ok: результат тула получен"


def embed_text(text: str) -> list[float]:
    """Детерминированный нормированный вектор текста (без внешних зависимостей)."""
    digest = hashlib.md5(text.encode("utf-8")).digest()
    raw = [b / 255.0 for b in digest[:EMBED_DIM]]
    norm = math.sqrt(sum(v * v for v in raw)) or 1.0
    return [round(v / norm, 6) for v in raw]


def build_chat_completion(body: bytes, parsed: dict[str, Any]) -> dict[str, Any]:
    messages = parsed.get("messages") or []
    last = messages[-1] if messages else {}
    last_user = next(
        (m.get("content") for m in reversed(messages) if m.get("role") == "user"),
        None,
    )
    if not isinstance(last_user, str) or not last_user:
        last_user = "mock-ok"

    tools = parsed.get("tools") or []
    prompt_tokens = max(1, math.ceil(len(body) / 4))

    if last.get("role") == "tool":
        # контракт v1.3: после результата тула мок отвечает текстом — цикл агента
        # завершается за два вызова (иначе «вечный» tool_call упирается в лимит итераций)
        message = {"role": "assistant", "content": MOCK_AFTER_TOOL}
        finish_reason = "stop"
    elif tools:
        message = {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_mock_1",
                    "type": "function",
                    "function": {"name": "echo", "arguments": json.dumps({"text": last_user})},
                }
            ],
        }
        finish_reason = "tool_calls"
    else:
        message = {"role": "assistant", "content": last_user}
        finish_reason = "stop"

    return {
        "id": "chatcmpl-mock-0001",
        "object": "chat.completion",
        "created": 0,
        "model": FAKE_MODEL,
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": COMPLETION_TOKENS,
            "total_tokens": prompt_tokens + COMPLETION_TOKENS,
        },
    }


class _Handler(BaseHTTPRequestHandler):
    server: "FakeOpenAIServer"  # type: ignore[assignment]

    def log_message(self, *args: Any) -> None:  # тишина в тестовом выводе
        pass

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802 (требование http.server)
        if self.path.startswith("/v1/models"):
            self._send_json({"object": "list", "data": [{"id": FAKE_MODEL, "object": "model"}]})
        elif self.path.startswith("/health"):
            self._send_json({"status": "ok"})
        else:
            self._send_json({"error": {"message": f"not found: {self.path}"}}, status=404)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        try:
            parsed = json.loads(body or b"{}")
        except json.JSONDecodeError:
            self._send_json({"error": {"message": "bad json"}}, status=400)
            return

        if self.path.startswith("/v1/chat/completions"):
            if parsed.get("stream"):
                self._send_stream(body, parsed)
            else:
                self._send_json(build_chat_completion(body, parsed))
        elif self.path.startswith("/v1/embeddings"):
            inputs = parsed.get("input") or []
            inputs = inputs if isinstance(inputs, list) else [inputs]
            self._send_json(
                {
                    "object": "list",
                    "model": FAKE_EMBED_MODEL,
                    "data": [
                        {"object": "embedding", "index": i, "embedding": embed_text(str(text))}
                        for i, text in enumerate(inputs)
                    ],
                    "usage": {"prompt_tokens": len(inputs), "total_tokens": len(inputs)},
                }
            )
        else:
            self._send_json({"error": {"message": f"not found: {self.path}"}}, status=404)

    def _send_stream(self, body: bytes, parsed: dict[str, Any]) -> None:
        """SSE-стрим по контракту: дельта контента/тула, финал с usage, [DONE]."""
        completion = build_chat_completion(body, parsed)
        message = completion["choices"][0]["message"]
        finish_reason = completion["choices"][0]["finish_reason"]
        usage = completion["usage"]

        if message.get("tool_calls"):
            delta = {"role": "assistant", "tool_calls": [
                {"index": 0, **tc} for tc in message["tool_calls"]
            ]}
        else:
            delta = {"role": "assistant", "content": message.get("content") or ""}

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        def emit(chunk: dict[str, Any]) -> None:
            self.wfile.write(b"data: " + json.dumps(chunk).encode("utf-8") + b"\n\n")

        emit({"id": completion["id"], "object": "chat.completion.chunk",
              "model": FAKE_MODEL, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]})
        emit({"id": completion["id"], "object": "chat.completion.chunk",
              "model": FAKE_MODEL, "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}]})
        emit({"id": completion["id"], "object": "chat.completion.chunk",
              "model": FAKE_MODEL, "choices": [], "usage": usage})
        self.wfile.write(b"data: [DONE]\n\n")


class FakeOpenAIServer:
    """ThreadingHTTPServer на эфемерном порту; start()/stop(), свойство base_url."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self._server = ThreadingHTTPServer((host, port), _Handler)
        self._server.fake_mode = True  # type: ignore[attr-defined]
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def start(self) -> None:
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread:
            self._thread.join(timeout=5)
