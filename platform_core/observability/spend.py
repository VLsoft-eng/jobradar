"""Дашборд расхода: SQLite-леджер (H1) → сводка по тирам/скиллам + трасса прогона."""

from __future__ import annotations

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
            lines.append(
                f"  {name:<20} вызовов {row['calls']:>4}  токены {row['total_tokens']:>8}"
                f"  ${row['cost_usd']:.4f}"
            )
    return "\n".join(lines)


def format_trace(events: list[dict[str, Any]]) -> str:
    """Сквозной вид одного прогона: события по порядку, с длительностью и usage."""
    if not events:
        return "трасс нет — запусков агента с трассировкой ещё не было"
    lines: list[str] = []
    for event in events:
        duration = event.get("duration_ms")
        when = f" {duration}ms" if duration is not None else ""
        usage = event.get("attrs", {}).get("usage")
        usage_text = (
            f"  токены: {usage.get('prompt_tokens')}+{usage.get('completion_tokens')}"
            f" = {usage.get('total_tokens')}" if usage else ""
        )
        error = event.get("attrs", {}).get("error")
        error_text = f"  ОШИБКА: {error}" if error else ""
        lines.append(f"  {event['name']} [{event['status']}]{when}{usage_text}{error_text}")
    trace_id = events[0].get("trace_id")
    return f"трасса {trace_id} ({len(events)} событий):\n" + "\n".join(lines)
