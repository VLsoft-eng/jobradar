"""H1 e2e: реальный LiteLLM-прокси + fake OpenAI — «весь трафик через шлюз».

Поднимает FakeOpenAIServer (эфемерный порт) и LiteLLM-прокси (эфемерный порт)
с мок-конфигом, прогоняет клиент сквозь шлюз: chat / tool_calls / stream / embed,
проверяет леджер. Медленный тест — маркер `e2e`.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time

import httpx
import pytest

from platform_core.gateway.client import GatewayClient, GatewayError
from platform_core.gateway.config import GatewayConfig
from platform_core.gateway.fake_openai import FakeOpenAIServer
from platform_core.gateway.ledger import SpendLedger
from platform_core.gateway.run_gateway import litellm_cmd

pytestmark = pytest.mark.e2e

MASTER_KEY = "sk-jobradar-e2e-test-key"


@pytest.fixture(scope="module")
def monkeymodule():
    """MonkeyPatch с модульной областью (стандартный рецепт pytest)."""
    from _pytest.monkeypatch import MonkeyPatch

    with MonkeyPatch.context() as mp:
        yield mp


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def fake_server():
    server = FakeOpenAIServer()
    server.start()
    yield server
    server.stop()


@pytest.fixture(scope="module")
def gateway_url(fake_server, tmp_path_factory, monkeymodule):
    cmd = litellm_cmd()
    if cmd is None:
        pytest.skip("litellm CLI недоступен")
    port = _free_port()
    work_dir = tmp_path_factory.mktemp("gw")
    config_path = work_dir / "litellm.e2e.yaml"
    config_path.write_text(
        "model_list:\n"
        "  - model_name: jobradar-cheap\n"
        "    litellm_params:\n"
        f"      model: openai/jobradar-fake\n"
        f"      api_base: {fake_server.base_url}/v1\n"
        "      api_key: fake\n"
        "  - model_name: jobradar-smart\n"
        "    litellm_params:\n"
        f"      model: openai/jobradar-fake\n"
        f"      api_base: {fake_server.base_url}/v1\n"
        "      api_key: fake\n"
        "  - model_name: jobradar-mock\n"
        "    litellm_params:\n"
        f"      model: openai/jobradar-fake\n"
        f"      api_base: {fake_server.base_url}/v1\n"
        "      api_key: fake\n"
        "  - model_name: jobradar-embed\n"
        "    litellm_params:\n"
        f"      model: openai/jobradar-fake\n"
        f"      api_base: {fake_server.base_url}/v1\n"
        "      api_key: fake\n"
        "litellm_settings:\n"
        "  drop_params: true\n"
        "general_settings:\n"
        "  master_key: os.environ/JOBRAWARD_GATEWAY_KEY\n",
        encoding="utf-8",
    )
    # v1.1 контракта: мастер-ключ обязателен на процессе шлюза
    monkeymodule.setenv("JOBRAWARD_GATEWAY_KEY", MASTER_KEY)
    base_url = f"http://127.0.0.1:{port}"
    # Вывод прокси — в файл: PIPE при непчитываемом буфере блокирует ребёнок.
    log_path = work_dir / "litellm.log"
    with open(log_path, "w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(cmd + ["--config", str(config_path), "--port", str(port)],
                                stdout=log_file, stderr=subprocess.STDOUT,
                                env={**os.environ, "JOBRAWARD_GATEWAY_KEY": MASTER_KEY})
        deadline = time.monotonic() + 90
        ready = False
        while time.monotonic() < deadline:
            try:
                if httpx.get(base_url + "/health/liveliness", timeout=2).status_code == 200:
                    ready = True
                    break
            except httpx.HTTPError:
                if proc.poll() is not None:  # прокси умер — вернём лог
                    pytest.fail(f"litellm упал при старте:\n{log_path.read_text(encoding='utf-8', errors='replace')[-2000:]}")
            time.sleep(0.5)
    if not ready:
        proc.terminate()
        pytest.fail(f"litellm не поднялся за 90 с. Лог:\n{log_path.read_text(encoding='utf-8', errors='replace')[-2000:]}")
    yield base_url
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


@pytest.fixture()
def client(gateway_url, tmp_path):
    ledger = SpendLedger(tmp_path / "ledger.sqlite3")
    config = GatewayConfig(base_url=gateway_url, api_key=MASTER_KEY)
    return GatewayClient(config=config, ledger=ledger)


def _drain(client: GatewayClient, messages, **kwargs):
    events = list(client.stream(messages, **kwargs))
    return events[:-1], events[-1]["result"]


def test_models_route_lists_contract_names(gateway_url):
    resp = httpx.get(gateway_url + "/v1/models", timeout=10,
                     headers={"Authorization": f"Bearer {MASTER_KEY}"})
    ids = [m["id"] for m in resp.json()["data"]]
    assert {"jobradar-cheap", "jobradar-smart", "jobradar-mock"} <= set(ids)


def test_chat_through_gateway(client):
    result = client.chat([{"role": "user", "content": "привет"}], tier="cheap", skill="e2e")
    assert result.content == "привет"
    assert result.usage.prompt_tokens >= 1
    assert result.finish_reason == "stop"

    summary = client.ledger.summary()
    assert summary["calls"] == 1
    assert summary["total_tokens"] == result.usage.total_tokens
    assert summary["by_skill"]["e2e"]["calls"] == 1


def test_tool_calls_through_gateway(client):
    tools = [{"type": "function", "function": {
        "name": "echo",
        "description": "эхо",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    }}]
    result = client.chat([{"role": "user", "content": "позови тул"}], tier="mock", tools=tools)
    assert result.finish_reason == "tool_calls"
    assert result.tool_calls[0].name == "echo"
    assert json.loads(result.tool_calls[0].arguments) == {"text": "позови тул"}


def test_stream_through_gateway(client):
    events, result = _drain(client, [{"role": "user", "content": "стрим"}], tier="smart")
    assert "".join(e["text"] for e in events) == "стрим"
    assert result.usage.total_tokens > 0
    assert client.ledger.summary()["calls"] == 1


def test_embeddings_through_gateway(client):
    vectors = client.embed(["вакансия", "резюме"], skill="h2-probe")
    assert len(vectors) == 2 and len(vectors[0]) > 0
    assert client.ledger.summary()["by_skill"]["h2-probe"]["calls"] == 1


def test_memory_flow_through_gateway(client, tmp_path):
    """H2: remember/recall поверх эмбеддингов реального шлюза (детерминированный мок)."""
    from platform_core.memory.memory_service import MemoryService
    from platform_core.memory.vector_store import VectorStore

    service = MemoryService(VectorStore(tmp_path / "v.sqlite3"), client.embed)
    service.remember_many(["вакансия python", "резюме junior", "собеседование завтра"])

    hits = service.recall("вакансия python", k=2)
    assert len(hits) == 2
    assert hits[0].text == "вакансия python"  # идентичный текст → cosine 1.0
    assert client.ledger.summary()["by_tier"]["embed"]["calls"] >= 2


def test_error_recorded_when_gateway_down(tmp_path):
    config = GatewayConfig(base_url="http://127.0.0.1:1")  # порт 1 — соединение отвергнется
    ledger = SpendLedger(tmp_path / "ledger.sqlite3")
    client = GatewayClient(config=config, ledger=ledger)
    from platform_core.gateway.client import GatewayError
    with pytest.raises(GatewayError):
        client.chat([{"role": "user", "content": "x"}])
    assert ledger.summary()["calls"] == 1  # ошибка зафиксирована
