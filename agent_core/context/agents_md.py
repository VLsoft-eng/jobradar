"""AGENTS.md standard loader (ticket C2).

Finds the chain of AGENTS.md instruction files from ``start`` up to
``stop`` (nearest-first), and concatenates them outermost -> innermost,
so the nearest file comes last and takes precedence. Deduplicates
identical contents; caps total size.
"""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional

AGENTS_FILENAME = "AGENTS.md"
DEFAULT_MAX_CHARS = 16_000


def find_agents_md_chain(start: str | Path, stop: Optional[str | Path] = None) -> List[Path]:
    """AGENTS.md files from ``start`` upwards to ``stop`` (default: fs root), nearest first."""
    chain: List[Path] = []
    current = Path(start).resolve()
    stop_resolved = Path(stop).resolve() if stop is not None else None
    while True:
        candidate = current / AGENTS_FILENAME
        if candidate.is_file():
            chain.append(candidate)
        if stop_resolved is not None and (current == stop_resolved or stop_resolved not in current.parents):
            break
        parent = current.parent
        if parent == current:
            break
        current = parent
    return chain


def load_agents_instructions(
    start: str | Path,
    stop: Optional[str | Path] = None,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> str:
    """Concatenated instructions (outermost -> innermost), capped at ``max_chars``."""
    chain = find_agents_md_chain(start, stop)
    parts: List[str] = []
    seen: set = set()
    for path in reversed(chain):  # outermost first, nearest last (precedence)
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if not text or text in seen:
            continue
        seen.add(text)
        parts.append(f"--- {AGENTS_FILENAME}: {path} ---\n{text}")
    joined = "\n\n".join(parts)
    if len(joined) > max_chars:
        joined = joined[:max_chars] + "\n... (AGENTS.md instructions truncated)"
    return joined
