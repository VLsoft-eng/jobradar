"""Дашборд расхода: SQLite-леджер (H1) → сводка по тирам/скиллам + хвост трейса."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from platform_core.gateway.ledger import SpendLedger, default_ledger_path


def spend_report(ledger: SpendLedger | None = None, *, days: float | None = None) -> dict[str, Any]:
    ledger = ledger or SpendLedger(default_ledger_path())
    return ledger.summary(days=days)


def format_report(report: dict[str, Any]) -> str:
    """Человекочитаемый вид для CLI/чата; таблицы ASCII без внешних зависимостей."""
    lines = [
        f"вызовы: {report['calls']}   токены: {report['total_tokens']}"
        f" (prompt {report['prompt_tokens']} / completion {report['completion_tokens']})"
        f"   расход: ${report['cost_usd']:.4f}",
    ]
    for label, key in (("по тирам", "by_tier"), ("по скиллам", "by_skill")):
        block = report.get(key) or {}
        if not block:
            continue
        lines.append(f"{label}:")
        for name, row in sorted(block.items()):
            lines.append(f"  {name:<20} вызовов {row['calls']:>4}  токены {row['total_tokens']:>8}  ${row['cost_usd']:.4f}")
    return "\n".join(lines)


def trace_tail(trace_path: Path | None = None, *, last: int = 1) -> list[dict[str, Any]]:
    """Последние события трейса (для «что происходило в прогоне»)."""
    path = trace_path or Path(__file__).resolve().parents[2] / "data" / "trace.jsonl"
    if not path.is_file():
        return []
    with open(path, encoding="utf-8") as fh:
        lines = fh.readlines()
    out = []
    for line in lines[-last:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out
