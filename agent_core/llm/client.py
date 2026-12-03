"""OpenAI-compatible HTTP client for the LLM gateway (ticket C1, contract day 0).

All model calls go through the gateway (H1): ``POST {base_url}/v1/chat/completions``
(contracts/llm.py + gateway.md v1.0; base URL from ``JOBRAWARD_GATEWAY_URL``).
Retries with exponential backoff on transport errors and retryable HTTP
statuses (429, 5xx). No external dependencies (stdlib urllib only).
"""
from __future__ import annotations

import json
import random
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Protocol

from contracts.llm import ChatMessage, ChatResponse, ToolDef, messages_to_wire, parse_chat_completion, tool_defs_to_wire

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_RETRYABLE_TRANSPORT = (urllib.error.URLError, TimeoutError, ConnectionError, OSError)


class LLMError(RuntimeError):
    """Non-retryable gateway error (bad request, malformed response, ...)."""


class LLMGateway(Protocol):
    """Anything the agent loop can talk to: real client or mock."""

    def chat(
        self, messages: List[ChatMessage], tools: Optional[List[ToolDef]] = None
    ) -> ChatResponse: ...


class OpenAICompatClient:
    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        model: str = "default",
        *,
        timeout_s: float = 120.0,
        max_retries: int = 3,
        backoff_base_s: float = 0.5,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.backoff_base_s = backoff_base_s

    def chat(
        self, messages: List[ChatMessage], tools: Optional[List[ToolDef]] = None
    ) -> ChatResponse:
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages_to_wire(messages),
        }
        if tools:
            payload["tools"] = tool_defs_to_wire(tools)
        body = json.dumps(payload).encode("utf-8")

        last_error: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            if attempt:
                time.sleep(self._backoff_delay(attempt - 1))
            try:
                return self._post(body)
            except _Retryable as exc:
                last_error = exc
        raise LLMError(
            f"gateway unavailable after {self.max_retries + 1} attempts: {last_error}"
        )

    def _backoff_delay(self, failed_attempt: int) -> float:
        return self.backoff_base_s * (2 ** failed_attempt) + random.uniform(0, 0.1)

    def _post(self, body: bytes) -> ChatResponse:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(
            f"{self.base_url}/v1/chat/completions", data=body, headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_s) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            if exc.code in RETRYABLE_STATUS:
                raise _Retryable(f"HTTP {exc.code}: {detail}") from exc
            raise LLMError(f"gateway rejected request (HTTP {exc.code}): {detail}") from exc
        except _RETRYABLE_TRANSPORT as exc:
            raise _Retryable(f"transport error: {exc}") from exc
        try:
            return parse_chat_completion(json.loads(raw.decode("utf-8")))
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise _Retryable(f"malformed gateway response: {exc}") from exc


class _Retryable(Exception):
    """Internal marker: error is worth another retry attempt."""
