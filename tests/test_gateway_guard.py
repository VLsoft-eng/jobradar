"""Guard-тест: прямые вызовы LLM-провайдеров запрещены (контракт gateway.md).

Единственный разрешённый путь — GatewayClient в platform_core/gateway/.
Импорты openai/anthropic/litellm и жёстко зашитые ключи вне gateway — падение.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# код, которому разрешено касаться провайдеров/лителлма (пакет шлюза + тесты шлюза)
ALLOWED_PARTS = (
    ("platform_core", "gateway"),
    ("tests",),
    ("contracts",),
)

FORBIDDEN_PATTERNS = [
    re.compile(r"^\s*(import|from)\s+(openai|anthropic)\b", re.MULTILINE),
    re.compile(r"^\s*(import|from)\s+litellm\b", re.MULTILINE),
    re.compile(r"\blitellm\.(completion|acompletion|embedding|router)\b"),
    # жёстко зашитые ключи провайдеров (sk-…, gsk_…, hf_…) — креды только в env
    re.compile(r"[\"\'](sk-[A-Za-z0-9]{16,}|gsk_[A-Za-z0-9]{16,}|hf_[A-Za-z0-9]{16,})[\"\']"),
]


def py_files() -> list[Path]:
    files = []
    for pattern in ("*.py",):
        files.extend(p for p in ROOT.rglob(pattern)
                     if ".venv" not in p.parts and "__pycache__" not in p.parts)
    return sorted(files)


def is_allowed(path: Path) -> bool:
    parts = path.relative_to(ROOT).parts
    return any(parts[:len(a)] == a for a in ALLOWED_PARTS)


def test_no_direct_provider_calls_outside_gateway():
    violations = []
    for path in py_files():
        if is_allowed(path):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern in FORBIDDEN_PATTERNS:
            for match in pattern.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                violations.append(f"{path.relative_to(ROOT)}:{line}: {match.group(0)!r}")
    assert not violations, (
        "Прямые вызовы LLM-провайдеров запрещены (contracts/gateway.md).\n"
        "Используйте platform_core.gateway.client.GatewayClient.\nНарушения:\n"
        + "\n".join(violations)
    )


def test_gateway_package_exists_and_is_the_only_authorized_place():
    client = ROOT / "platform_core" / "gateway" / "client.py"
    assert client.is_file(), "GatewayClient должен существовать (contracts/gateway.md)"
