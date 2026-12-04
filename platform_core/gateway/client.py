"""GatewayClient — ЕДИНСТВЕННЫЙ разрешённый путь вызова LLM в проекте (H1).

Контракт: contracts/gateway.md. Прямые импорты openai/anthropic/litellm вне этого
пакета запрещены и ловятся tests/test_gateway_guard.py.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Iterator

import httpx

from .config import GatewayConfig
from .ledger import SpendLedger

#: логические маршруты шлюза (контракт, v1.2) — уровни «дороговизны» модели
TIER_TO_MODEL = {
    "cheap": "jobradar-cheap",
    "smart": "jobradar-smart",
    "mock": "jobradar-mock",
}

#: маршрут эмбеддингов (контракт v1.2): /v1/embeddings — не чат-модель
EMBED_MODEL = "jobradar-embed"


class GatewayError(RuntimeError):
    """Ошибка вызова шлюза (HTTP != 2xx илиTransport). status = HTTP-код или 0."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON-строка аргументов (формат OpenAI)


@dataclass(frozen=True)
class ChatResult:
    content: str | None
    tool_calls: list[ToolCall]
    finish_reason: str | None
    model: str
    usage: Usage
    cost_usd: float
    latency_ms: int
    raw: dict[str, Any] = field(repr=False, default_factory=dict)


class GatewayClient:
    """Синхронный клиент шлюза. Каждый вызов пишется в SpendLedger."""

    def __init__(
        self,
        config: GatewayConfig | None = None,
        ledger: SpendLedger | None = None,
        http: httpx.Client | None = None,
    ) -> None:
        self.config = config or GatewayConfig.from_env()
        self.ledger = ledger or SpendLedger()
        self._http = http  # для тестов (httpx.MockTransport); иначе ленивый общий

    def list_models(self) -> list[str]:
        """GET /v1/models — логические маршруты шлюза (готовность + режим)."""
        try:
            response = self._http_client().get("/v1/models")
        except httpx.HTTPError as exc:
            raise GatewayError(0, f"шлюз недоступен: {exc}") from exc
        if response.status_code >= 400:
            raise GatewayError(response.status_code, _error_text(response))
        return [str(m.get("id")) for m in (response.json().get("data") or []) if m.get("id")]

    # -- публичный API ------------------------------------------------------

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tier: str = "cheap",
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        skill: str | None = None,
    ) -> ChatResult:
        """Один вызов chat/completions через шлюз (не-стриминг)."""
        payload: dict[str, Any] = {
            "model": self._model_for(tier),
            "messages": messages,
        }
        if tools:
            payload["tools"] = tools
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        started = time.monotonic()
        try:
            data = self._post("/v1/chat/completions", json_body=payload)
        except GatewayError as exc:
            self._record_raw(tier=tier, skill=skill, model=payload["model"], status="error",
                             error=str(exc), latency_ms=_elapsed_ms(started))
            raise
        latency_ms = _elapsed_ms(started)

        result = _parse_chat_result(data, latency_ms)
        self._record_chat(tier=tier, skill=skill, result=result, status="ok", latency_ms=latency_ms)
        return result

    def stream(
        self,
        messages: list[dict[str, Any]],
        *,
        tier: str = "cheap",
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        skill: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Стриминг SSE: события {"type": "text_delta", "text"} и финальное
        {"type": "run_finished", "result": ChatResult}. usage берётся из
        последнего чанка (stream_options.include_usage)."""
        payload: dict[str, Any] = {
            "model": self._model_for(tier),
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            payload["tools"] = tools
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        started = time.monotonic()
        usage = Usage()
        model = TIER_TO_MODEL[tier]
        cost_usd = 0.0
        content_parts: list[str] = []
        try:
            request = self._build_request(payload)
            response = self._http_client().send(request, stream=True)
            if response.status_code >= 400:
                message = _error_text(response)
                response.close()
                raise GatewayError(response.status_code, message)
            try:
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    chunk = line[len("data:"):].strip()
                    if not chunk or chunk == "[DONE]":
                        continue
                    data = json.loads(chunk)
                    usage = _usage_from(data) or usage
                    cost_usd = _cost_from(data) or cost_usd
                    model = data.get("model") or model
                    delta = (data.get("choices") or [{}])[0].get("delta") or {}
                    text = delta.get("content")
                    if text:
                        content_parts.append(text)
                        yield {"type": "text_delta", "text": text}
            finally:
                response.close()
        except GatewayError as exc:
            self._record_raw(tier=tier, skill=skill, model=payload["model"], status="error",
                             error=str(exc), latency_ms=_elapsed_ms(started))
            raise

        result = ChatResult(
            content="".join(content_parts),
            tool_calls=[],
            finish_reason="stop",
            model=model,
            usage=usage,
            cost_usd=cost_usd,
            latency_ms=_elapsed_ms(started),
        )
        self._record_chat(tier=tier, skill=skill, result=result, status="ok", latency_ms=result.latency_ms)
        yield {"type": "run_finished", "result": result}

    def embed(self, texts: list[str], *, model: str = EMBED_MODEL, skill: str | None = None) -> list[list[float]]:
        """POST /v1/embeddings (используется H2 для векторной памяти)."""
        payload = {"model": model, "input": texts}
        started = time.monotonic()
        data = self._post("/v1/embeddings", json_body=payload)
        latency_ms = _elapsed_ms(started)
        usage = _usage_from(data) or Usage()
        embeddings = [item["embedding"] for item in sorted(data.get("data", []), key=lambda i: i.get("index", 0))]
        self._record_raw(
            tier="embed",
            skill=skill,
            model=data.get("model", model),
            usage=usage,
            cost_usd=_cost_from(data) or 0.0,
            status="ok",
            latency_ms=latency_ms,
        )
        return embeddings

    # -- внутреннее ---------------------------------------------------------

    def _model_for(self, tier: str) -> str:
        try:
            return TIER_TO_MODEL[tier]
        except KeyError:
            raise ValueError(f"неизвестный tier={tier!r}; допустимо: {sorted(TIER_TO_MODEL)}") from None

    def _http_client(self) -> httpx.Client:
        if self._http is None:
            self._http = httpx.Client(
                base_url=self.config.base_url,
                headers=self._headers(),
                timeout=httpx.Timeout(self.config.request_timeout_s, connect=10.0),
            )
        return self._http

    def _build_request(self, payload: dict[str, Any]) -> httpx.Request:
        return self._http_client().build_request(
            "POST", "/v1/chat/completions", json=payload,
            headers={"Accept": "text/event-stream"},
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    def _post(self, path: str, *, json_body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._http_client().post(path, json=json_body)
        except httpx.HTTPError as exc:
            raise GatewayError(0, f"шлюз недоступен: {exc}") from exc
        if response.status_code >= 400:
            raise GatewayError(response.status_code, _error_text(response))
        return response.json()

    def _record_chat(self, *, tier: str, skill: str | None, result: ChatResult, status: str, latency_ms: int) -> None:
        self._record_raw(
            tier=tier, skill=skill, model=result.model, usage=result.usage,
            cost_usd=result.cost_usd, status=status, latency_ms=latency_ms,
        )

    def _record_raw(
        self, *, tier: str, skill: str | None, model: str, usage: Usage | None = None,
        cost_usd: float = 0.0, status: str = "ok", error: str | None = None, latency_ms: int = 0,
    ) -> None:
        usage = usage or Usage()
        self.ledger.record(
            tier=tier,
            model=model,
            skill=skill,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            status=status,
            error=error[:500] if error else None,
        )


# -- парсинг ответа OpenAI-формата -----------------------------------------


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _parse_chat_result(data: dict[str, Any], latency_ms: int) -> ChatResult:
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    tool_calls = [
        ToolCall(
            id=tc.get("id", ""),
            name=(tc.get("function") or {}).get("name", ""),
            arguments=(tc.get("function") or {}).get("arguments", "{}"),
        )
        for tc in (message.get("tool_calls") or [])
    ]
    return ChatResult(
        content=message.get("content"),
        tool_calls=tool_calls,
        finish_reason=choice.get("finish_reason"),
        model=data.get("model", ""),
        usage=_usage_from(data) or Usage(),
        cost_usd=_cost_from(data) or 0.0,
        latency_ms=latency_ms,
        raw=data,
    )


def _usage_from(data: dict[str, Any]) -> Usage | None:
    usage = data.get("usage")
    if not usage:
        return None
    return Usage(
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
        total_tokens=int(usage.get("total_tokens") or (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0)),
    )


def _cost_from(data: dict[str, Any]) -> float | None:
    hidden = data.get("_hidden_params") or {}
    cost = data.get("cost", hidden.get("response_cost"))
    return float(cost) if cost is not None else None


def _error_text(response: httpx.Response) -> str:
    try:
        payload = response.json()
        return str((payload.get("error") or {}).get("message") or payload)
    except Exception:
        return response.text[:500] or f"HTTP {response.status_code}"
