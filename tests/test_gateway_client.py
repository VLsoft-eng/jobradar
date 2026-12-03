"""H1: unit-тесты GatewayClient — через httpx.MockTransport, без реального шлюза."""

from __future__ import annotations

import json

import httpx
import pytest

from platform_core.gateway.client import GatewayClient, GatewayError
from platform_core.gateway.config import GatewayConfig
from platform_core.gateway.ledger import SpendLedger


def make_client(handler, tmp_path) -> GatewayClient:
    """Клиент с мок-транспортом (URL обязателен, но никуда не ходит).

    Заголовки авторизации прокидываем явно: инъекция готового httpx.Client
    в обход _http_client() не применяет headers из конфига.
    """
    config = GatewayConfig(base_url="http://gateway.test", api_key="test-key")
    ledger = SpendLedger(tmp_path / "ledger.sqlite3")
    transport = httpx.MockTransport(handler)
    http = httpx.Client(base_url=config.base_url, transport=transport,
                        headers={"Authorization": f"Bearer {config.api_key}"})
    return GatewayClient(config=config, ledger=ledger, http=http)


# -- chat -------------------------------------------------------------------


def test_chat_ok_and_ledger_record(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-key"
        assert json.loads(request.content)["model"] == "jobradar-cheap"
        return httpx.Response(
            200,
            json={
                "model": "jobradar-fake",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "привет"},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )

    client = make_client(handler, tmp_path)
    result = client.chat([{"role": "user", "content": "привет"}], skill="unit")
    assert result.content == "привет"
    assert result.finish_reason == "stop"
    assert result.usage.total_tokens == 15

    summary = client.ledger.summary()
    assert summary["calls"] == 1
    assert summary["total_tokens"] == 15
    assert summary["by_skill"]["unit"]["calls"] == 1


def test_chat_tool_calls_parsing(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "model": "m",
            "choices": [{"index": 0, "message": {
                "role": "assistant", "content": None,
                "tool_calls": [{"id": "c1", "type": "function",
                                "function": {"name": "echo", "arguments": "{\"text\": \"x\"}"}}]},
                "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 4},
        })

    client = make_client(handler, tmp_path)
    result = client.chat([{"role": "user", "content": "x"}], tools=[{"type": "function", "function": {"name": "echo"}}])
    assert result.finish_reason == "tool_calls"
    assert result.tool_calls[0].name == "echo"
    assert json.loads(result.tool_calls[0].arguments)["text"] == "x"


def test_chat_unknown_tier_raises(tmp_path):
    client = make_client(lambda r: httpx.Response(200, json={}), tmp_path)
    with pytest.raises(ValueError):
        client.chat([], tier="mega")


def test_chat_http_error_and_error_recorded(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "slow down", "type": "rate_limit"}})

    client = make_client(handler, tmp_path)
    with pytest.raises(GatewayError) as excinfo:
        client.chat([{"role": "user", "content": "x"}])
    assert excinfo.value.status == 429
    assert "slow down" in str(excinfo.value)

    summary = client.ledger.summary()
    assert summary["calls"] == 1  # ошибки тоже пишутся в леджер


def test_chat_transport_error(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = make_client(handler, tmp_path)
    with pytest.raises(GatewayError) as excinfo:
        client.chat([])
    assert excinfo.value.status == 0


# -- stream -----------------------------------------------------------------


def test_stream_deltas_and_ledger(tmp_path):
    sse = (
        'data: {"model": "m", "choices": [{"delta": {"content": "при"}}]}\n\n'
        'data: {"model": "m", "choices": [{"delta": {"content": "вет"}}]}\n\n'
        'data: {"model": "m", "choices": [{"delta": {}}], "usage": {"prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10}}\n\n'
        "data: [DONE]\n\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["stream"] is True
        assert body["stream_options"] == {"include_usage": True}
        # content=итератор байт — чтобы ответ поддерживал stream=True (контекст-менеджер)
        return httpx.Response(200, content=iter([sse.encode("utf-8")]),
                              headers={"Content-Type": "text/event-stream"})

    client = make_client(handler, tmp_path)
    deltas = []
    final = None
    for event in client.stream([{"role": "user", "content": "hi"}], skill="s"):
        if event["type"] == "text_delta":
            deltas.append(event["text"])
        else:
            final = event["result"]
    assert deltas == ["при", "вет"]
    assert final is not None and final.content == "привет" and final.usage.total_tokens == 10
    assert client.ledger.summary()["total_tokens"] == 10


# -- embed ------------------------------------------------------------------


def test_embed_ordered_and_recorded(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content)["model"] == "jobradar-embed"
        return httpx.Response(200, json={
            "model": "m",
            "data": [{"index": 1, "embedding": [0.2] * 4}, {"index": 0, "embedding": [0.1] * 4}],
            "usage": {"prompt_tokens": 6, "total_tokens": 6},
        })

    client = make_client(handler, tmp_path)
    vectors = client.embed(["a", "b"], skill="emb")
    assert vectors[0] == [0.1] * 4 and vectors[1] == [0.2] * 4
    assert client.ledger.summary()["by_skill"]["emb"]["calls"] == 1
