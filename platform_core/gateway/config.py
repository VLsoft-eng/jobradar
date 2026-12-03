"""Конфигурация клиента шлюза — только из env (PRD §6: креды в env/secrets)."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_GATEWAY_URL = "http://127.0.0.1:4000"


@dataclass(frozen=True)
class GatewayConfig:
    """Адрес и креды шлюза. Никаких провайдерских ключей — шлюз один знает провайдера."""

    base_url: str = DEFAULT_GATEWAY_URL
    api_key: str | None = None
    request_timeout_s: float = 120.0

    @classmethod
    def from_env(cls) -> "GatewayConfig":
        return cls(
            base_url=os.environ.get("JOBRAWARD_GATEWAY_URL", DEFAULT_GATEWAY_URL).rstrip("/"),
            api_key=os.environ.get("JOBRAWARD_GATEWAY_KEY") or None,
            request_timeout_s=float(os.environ.get("JOBRAWARD_GATEWAY_TIMEOUT_S", "120")),
        )
